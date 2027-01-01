import hashlib
import threading
import time
import uuid
import cv2
from flask import Blueprint, jsonify, request

_JOB_LOCK = threading.Lock()
_ACTIVE_JOB = {
    "running": False,
    "job_id": None,
    "current_page": 0,
    "total_pages": 0,
    "current_file": "",
    "saved_total": 0,
    "skipped_total": 0,
    "message": "Idle",
}
from stamp_helpers import (
    get_db,
    get_s3,
    decode_mobile_image,
    compute_phash,
    analyze_stamp_ocr,
    analyze_stamp_batch,
    detect_and_analyze_page_ai,
    apply_page_context,
    detect_and_crop_items,
    get_or_create_id,
)

upload_bp = Blueprint("upload_bp", __name__)
BUCKET = "stamps"

def _process_single_page_bytes(raw_bytes, params):
    bgr_img = decode_mobile_image(raw_bytes)
    if bgr_img is None:
        raise ValueError("Unsupported image format")

    album_name = params["album_name"]
    page_number = params["page_number"]
    fallback_country = params["fallback_country"]
    manual_title = params["manual_title"]
    form_item_type = params["form_item_type"]
    gum_condition = params["gum_condition"]
    form_cancel = params["form_cancel"]
    fallback_val = params["fallback_val"]
    themes_raw = params["themes_raw"]
    scan_mode = params["scan_mode"]
    skip_duplicates = params["skip_duplicates"]

    s3 = get_s3()
    if BUCKET not in [b["Name"] for b in s3.list_buckets().get("Buckets", [])]:
        s3.create_bucket(Bucket=BUCKET)

    page_filename = f"page_{uuid.uuid4().hex[:10]}.jpg"
    ok_p, p_buf = cv2.imencode(".jpg", bgr_img, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
    s3.put_object(Bucket=BUCKET, Key=f"bronze/pages/{page_filename}", Body=p_buf.tobytes(), ContentType="image/jpeg")
    orig_name = (params.get("source_filename") or "").strip()
    page_web_path = f"/stamp_media/pages/{page_filename}" + (f"|{orig_name}" if orig_name else "")

    prepared = []
    ai_page_items = detect_and_analyze_page_ai(bgr_img, fallback_country, fallback_val, scan_mode=scan_mode)
    if ai_page_items:
        cropped_items = [(c_img, coords) for c_img, coords, _ in ai_page_items]
        batch_ocr_results = [meta for _, _, meta in ai_page_items]
    else:
        cropped_items = detect_and_crop_items(bgr_img, scan_mode=scan_mode)
        batch_ocr_results = analyze_stamp_batch(
            [c_img for c_img, _ in cropped_items],
            fallback_country,
            fallback_val,
            scan_mode=scan_mode,
        )

    for idx, (crop_img, coords) in enumerate(cropped_items, start=1):
        ok_c, c_buf = cv2.imencode(".jpg", crop_img, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
        if not ok_c:
            continue
        crop_bytes = c_buf.tobytes()
        sha256_val = hashlib.sha256(crop_bytes).hexdigest()
        phash_val = compute_phash(crop_img)

        ocr = batch_ocr_results[idx - 1]
        if False:
            continue

        final_type = ocr["item_type"] if ocr["item_type"] else form_item_type
        final_cancel = ocr["cancel_status"] if ocr["cancel_status"] else form_cancel
        final_gum = "Not Applicable" if final_type == "First Day Cover (FDC)" else gum_condition
        crop_filename = f"crop_{sha256_val[:10]}.jpg"

        prepared.append({
            "idx": idx,
            "crop_bytes": crop_bytes,
            "s3_key": f"silver/crops/{crop_filename}",
            "web_path": f"/stamp_media/crops/{crop_filename}",
            "coords": coords,
            "sha256": sha256_val,
            "phash": phash_val,
            "country": ocr["country"],
            "value": ocr["value"],
            "denom": ocr["denom"],
            "year": ocr["year"],
            "title": manual_title if manual_title else ocr["title"],
            "item_type": final_type,
            "cancel_status": final_cancel,
            "gum": final_gum,
            "postmark_date": ocr["postmark_date"],
            "postmark_office": ocr["postmark_office"],
        })

    prepared = apply_page_context(prepared)

    conn = get_db()
    cursor = conn.cursor()
    album_id = get_or_create_id(cursor, "albums", "album_name", "album_id", album_name)
    cursor.execute(
        "INSERT INTO album_pages (album_id, page_number, full_page_image_path) VALUES (%s, %s, %s) "
        "ON DUPLICATE KEY UPDATE full_page_image_path = VALUES(full_page_image_path)",
        (album_id, page_number, page_web_path),
    )
    cursor.execute("SELECT page_id FROM album_pages WHERE album_id=%s AND page_number=%s", (album_id, page_number))
    page_id = cursor.fetchone()[0]

    results, skipped_count = [], 0
    for item in prepared:
        cursor.execute(
            """SELECT COUNT(*) FROM stamp_images sim
               JOIN stamp_copies sc ON sim.copy_id = sc.copy_id
               JOIN stamp_issues si ON sc.issue_id = si.issue_id
               WHERE BIT_COUNT(CONV(sim.perceptual_hash, 16, 10) ^ CONV(%s, 16, 10)) <= 3
                  OR (BIT_COUNT(CONV(sim.perceptual_hash, 16, 10) ^ CONV(%s, 16, 10)) <= 7
                      AND LOWER(si.title) = LOWER(%s)
                      AND ABS(COALESCE(si.base_value_inr, 0) - %s) < 0.01)""",
            (item["phash"], item["phash"], item["title"], item["value"]),
        )
        existing_matches = cursor.fetchone()[0]
        if skip_duplicates and existing_matches > 0:
            skipped_count += 1
            results.append({
                "copy_id": None,
                "crop_image": item["web_path"],
                "phash": item["phash"],
                "country": item["country"],
                "title": item["title"],
                "value_inr": item["value"],
                "is_duplicate": True,
                "skipped": True,
                "previous_copies_found": existing_matches,
            })
            continue

        s3.put_object(Bucket=BUCKET, Key=item["s3_key"], Body=item["crop_bytes"], ContentType="image/jpeg")

        country_id = get_or_create_id(cursor, "countries", "country_name", "country_id", item["country"])
        cursor.execute(
            "SELECT issue_id FROM stamp_issues WHERE country_id=%s AND title=%s AND item_type=%s LIMIT 1",
            (country_id, item["title"], item["item_type"]),
        )
        row = cursor.fetchone()
        if row:
            issue_id = row[0]
            if item["year"]:
                cursor.execute("UPDATE stamp_issues SET issue_year = COALESCE(issue_year, %s) WHERE issue_id = %s", (item["year"], issue_id))
        else:
            cursor.execute(
                "INSERT INTO stamp_issues (country_id, title, issue_year, denomination, item_type, base_value_inr) VALUES (%s,%s,%s,%s,%s,%s)",
                (country_id, item["title"], item["year"], item["denom"], item["item_type"], item["value"]),
            )
            issue_id = cursor.lastrowid

        for th in [t.strip() for t in themes_raw.split(",") if t.strip()]:
            tid = get_or_create_id(cursor, "themes", "theme_name", "theme_id", th)
            cursor.execute("INSERT IGNORE INTO issue_themes (issue_id, theme_id) VALUES (%s, %s)", (issue_id, tid))

        cursor.execute(
            "INSERT INTO stamp_copies (issue_id, album_id, page_number, row_slot, gum_condition, cancellation_status, postmark_date, postmark_office, valuation_override_inr) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (issue_id, album_id, page_number, f"Item {item['idx']}", item["gum"], item["cancel_status"], item["postmark_date"], item["postmark_office"], item["value"]),
        )
        copy_id = cursor.lastrowid
        cursor.execute(
            "INSERT INTO stamp_images (copy_id, page_id, image_path, crop_coords, sha256_hash, perceptual_hash) VALUES (%s,%s,%s,%s,%s,%s)",
            (copy_id, page_id, item["web_path"], item["coords"], item["sha256"], item["phash"]),
        )
        results.append({
            "copy_id": copy_id,
            "crop_image": item["web_path"],
            "phash": item["phash"],
            "country": item["country"],
            "title": item["title"],
            "value_inr": item["value"],
            "is_duplicate": existing_matches > 0,
            "skipped": False,
            "previous_copies_found": existing_matches,
        })

    conn.commit()
    cursor.close()
    conn.close()
    return {
        "status": "success",
        "page_image": page_web_path,
        "total_detected": len(prepared),
        "saved_count": len(prepared) - skipped_count,
        "skipped_duplicates": skipped_count,
        "items": results,
    }


def _extract_form_params(form, source_filename=""):
    return {
        "album_name": form.get("album_name", "General Album").strip() or "General Album",
        "page_number": int(form.get("page_number") or 1),
        "fallback_country": form.get("country_name", "").strip(),
        "manual_title": form.get("title", "").strip(),
        "form_item_type": form.get("item_type", "Single Stamp"),
        "gum_condition": form.get("gum_condition", "MNH (Mint Never Hinged)"),
        "form_cancel": form.get("cancellation_status", "Uncancelled / Mint"),
        "fallback_val": float(form.get("value_inr") or 0),
        "themes_raw": form.get("themes", ""),
        "scan_mode": form.get("scan_mode", "stamp_page"),
        "skip_duplicates": form.get("skip_duplicates", "false") == "true",
        "source_filename": source_filename,
    }


@upload_bp.route("/upload", methods=["POST"])
def upload_page():
    if "photo" not in request.files:
        return jsonify({"error": "No photo uploaded"}), 400
    try:
        res = _process_single_page_bytes(request.files["photo"].read(), _extract_form_params(request.form, request.files["photo"].filename or ""))
        return jsonify(res)
    except ValueError as ve:
        return jsonify({"error": str(ve)}), 400


def _run_batch_worker(job_id, file_items, base_params):
    global _ACTIVE_JOB
    saved_total = 0
    skipped_total = 0
    total_pages = len(file_items)
    try:
        for idx, (fname, raw_bytes) in enumerate(file_items, start=1):
            page_num = base_params["page_number"] + (idx - 1)
            _ACTIVE_JOB.update({
                "current_page": idx,
                "current_file": fname,
                "message": f"Processing Page {idx} of {total_pages} ({fname}) — Pg {page_num}...",
            })
            page_params = dict(base_params, page_number=page_num, source_filename=fname)
            try:
                res = _process_single_page_bytes(raw_bytes, page_params)
                saved_total += res["saved_count"]
                skipped_total += res["skipped_duplicates"]
                _ACTIVE_JOB.update({
                    "saved_total": saved_total,
                    "skipped_total": skipped_total,
                })
            except Exception as exc:
                print(f"[Background Batch Error] {fname}: {exc}", flush=True)
                _ACTIVE_JOB["message"] = f"Page {idx} ({fname}) warning: {exc}"
    finally:
        _ACTIVE_JOB.update({
            "running": False,
            "current_page": total_pages,
            "saved_total": saved_total,
            "skipped_total": skipped_total,
            "message": f"Completed {total_pages} page(s): {saved_total} stamps saved ({skipped_total} duplicates skipped).",
        })
        _JOB_LOCK.release()


@upload_bp.route("/upload-batch", methods=["POST"])
def upload_batch():
    files = request.files.getlist("photos")
    if not files:
        return jsonify({"error": "No photos uploaded"}), 400

    if not _JOB_LOCK.acquire(blocking=False):
        return jsonify({"error": "A background upload job is already running. Please wait until it finishes.", "job": _ACTIVE_JOB}), 409

    file_items = [(f.filename or f"page_{i+1}.jpg", f.read()) for i, f in enumerate(files)]
    base_params = _extract_form_params(request.form)
    job_id = uuid.uuid4().hex[:8]
    _ACTIVE_JOB.update({
        "running": True,
        "job_id": job_id,
        "current_page": 1,
        "total_pages": len(file_items),
        "current_file": file_items[0][0],
        "saved_total": 0,
        "skipped_total": 0,
        "message": f"Starting background job for {len(file_items)} page(s)...",
    })
    t = threading.Thread(target=_run_batch_worker, args=(job_id, file_items, base_params), daemon=True)
    t.start()
    return jsonify({"status": "started", "job": _ACTIVE_JOB}), 202


@upload_bp.route("/job-status", methods=["GET"])
def get_job_status():
    return jsonify(_ACTIVE_JOB)
