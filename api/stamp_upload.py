import hashlib
import uuid
import cv2
from flask import Blueprint, jsonify, request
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

@upload_bp.route("/upload", methods=["POST"])
def upload_page():
    if "photo" not in request.files:
        return jsonify({"error": "No photo uploaded"}), 400
    raw_bytes = request.files["photo"].read()
    bgr_img = decode_mobile_image(raw_bytes)
    if bgr_img is None:
        return jsonify({"error": "Unsupported image format"}), 400

    album_name = request.form.get("album_name", "General Album").strip()
    page_number = int(request.form.get("page_number", 1))
    fallback_country = request.form.get("country_name", "").strip()
    manual_title = request.form.get("title", "").strip()
    form_item_type = request.form.get("item_type", "Single Stamp")
    gum_condition = request.form.get("gum_condition", "MNH (Mint Never Hinged)")
    form_cancel = request.form.get("cancellation_status", "Uncancelled / Mint")
    fallback_val = float(request.form.get("value_inr") or 0)
    themes_raw = request.form.get("themes", "")
    scan_mode = request.form.get("scan_mode", "stamp_page")
    skip_duplicates = request.form.get("skip_duplicates", "false") == "true"

    s3 = get_s3()
    if BUCKET not in [b["Name"] for b in s3.list_buckets().get("Buckets", [])]:
        s3.create_bucket(Bucket=BUCKET)

    page_filename = f"page_{uuid.uuid4().hex[:10]}.jpg"
    ok_p, p_buf = cv2.imencode(".jpg", bgr_img, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
    s3.put_object(Bucket=BUCKET, Key=f"bronze/pages/{page_filename}", Body=p_buf.tobytes(), ContentType="image/jpeg")
    page_web_path = f"/stamp_media/pages/{page_filename}"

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
    return jsonify({
        "status": "success",
        "page_image": page_web_path,
        "total_detected": len(prepared),
        "saved_count": len(prepared) - skipped_count,
        "skipped_duplicates": skipped_count,
        "items": results,
    })
