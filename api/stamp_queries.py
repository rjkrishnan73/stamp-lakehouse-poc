from flask import Blueprint, jsonify, request
from stamp_helpers import get_db, decode_mobile_image, compute_phash, get_or_create_id

query_bp = Blueprint("query_bp", __name__)


@query_bp.route("/update/<int:copy_id>", methods=["POST"])
def update_copy(copy_id):
    data = request.get_json(silent=True) or {}
    conn = get_db()
    cursor = conn.cursor()
    if "value_inr" in data:
        cursor.execute(
            "UPDATE stamp_copies SET valuation_override_inr = %s WHERE copy_id = %s",
            (float(data["value_inr"]), copy_id),
        )
    if "country_name" in data and data["country_name"].strip():
        cid = get_or_create_id(
            cursor,
            "countries",
            "country_name",
            "country_id",
            data["country_name"].strip(),
        )
        cursor.execute(
            "UPDATE stamp_issues si JOIN stamp_copies sc ON si.issue_id = sc.issue_id SET si.country_id = %s WHERE sc.copy_id = %s",
            (cid, copy_id),
        )
    if "issue_year" in data:
        yr_val = int(data["issue_year"]) if str(data["issue_year"]).strip() else None
        cursor.execute(
            "UPDATE stamp_issues si JOIN stamp_copies sc ON si.issue_id = sc.issue_id SET si.issue_year = %s WHERE sc.copy_id = %s",
            (yr_val, copy_id),
        )
    if "title" in data and data["title"].strip():
        cursor.execute(
            "UPDATE stamp_issues si JOIN stamp_copies sc ON si.issue_id = sc.issue_id SET si.title = %s WHERE sc.copy_id = %s",
            (data["title"].strip(), copy_id),
        )
    conn.commit()
    cursor.close()
    conn.close()
    return jsonify({"status": "updated"})


@query_bp.route("/bulk-update", methods=["POST"])
def bulk_update():
    data = request.get_json(silent=True) or {}
    conn = get_db()
    cursor = conn.cursor()
    if data.get("country_name", "").strip():
        cid = get_or_create_id(
            cursor,
            "countries",
            "country_name",
            "country_id",
            data["country_name"].strip(),
        )
        cursor.execute("UPDATE stamp_issues SET country_id = %s", (cid,))
    if data.get("value_inr") not in (None, ""):
        cursor.execute(
            "UPDATE stamp_copies SET valuation_override_inr = %s",
            (float(data["value_inr"]),),
        )
    conn.commit()
    cursor.close()
    conn.close()
    return jsonify({"status": "bulk_updated"})


@query_bp.route("/delete/<int:copy_id>", methods=["DELETE"])
def delete_copy(copy_id):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM stamp_copies WHERE copy_id = %s", (copy_id,))
    cursor.execute("SELECT COUNT(*) FROM stamp_copies")
    if cursor.fetchone()[0] == 0:
        cursor.execute("ALTER TABLE stamp_copies AUTO_INCREMENT = 1")
        cursor.execute("ALTER TABLE stamp_images AUTO_INCREMENT = 1")
    conn.commit()
    cursor.close()
    conn.close()
    return jsonify({"status": "deleted"})


@query_bp.route("/search", methods=["GET"])
def search_stamps():
    theme = request.args.get("theme", "").strip()
    conn = get_db()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT c.country_name AS country, COUNT(sc.copy_id) AS count
        FROM stamp_copies sc JOIN stamp_issues si ON sc.issue_id = si.issue_id JOIN countries c ON si.country_id = c.country_id
        LEFT JOIN issue_themes it ON si.issue_id = it.issue_id LEFT JOIN themes t ON it.theme_id = t.theme_id
        WHERE LOWER(COALESCE(t.theme_name, '')) LIKE LOWER(%s)
           OR LOWER(si.title) LIKE LOWER(%s)
           OR CAST(COALESCE(si.issue_year, '') AS CHAR) LIKE %s
           OR LOWER(c.country_name) LIKE LOWER(%s)
        GROUP BY c.country_name
    """,
        (f"%{theme}%", f"%{theme}%", f"%{theme}%", f"%{theme}%"),
    )
    country_breakdown = cursor.fetchall()
    cursor.execute(
        """
        SELECT DISTINCT sc.copy_id, c.country_name, si.title, si.issue_year, si.item_type, sc.cancellation_status, a.album_name, sc.page_number, sc.row_slot,
               (SELECT image_path FROM stamp_images WHERE copy_id = sc.copy_id LIMIT 1) AS image_path
        FROM stamp_copies sc JOIN stamp_issues si ON sc.issue_id = si.issue_id JOIN countries c ON si.country_id = c.country_id JOIN albums a ON sc.album_id = a.album_id
        LEFT JOIN issue_themes it ON si.issue_id = it.issue_id LEFT JOIN themes t ON it.theme_id = t.theme_id
        WHERE LOWER(COALESCE(t.theme_name, '')) LIKE LOWER(%s)
           OR LOWER(si.title) LIKE LOWER(%s)
           OR CAST(COALESCE(si.issue_year, '') AS CHAR) LIKE %s
           OR LOWER(c.country_name) LIKE LOWER(%s)
           OR LOWER(a.album_name) LIKE LOWER(%s)
        ORDER BY c.country_name, a.album_name, sc.page_number
    """,
        (f"%{theme}%", f"%{theme}%", f"%{theme}%", f"%{theme}%", f"%{theme}%"),
    )
    items = cursor.fetchall()
    cursor.close()
    conn.close()
    return jsonify(
        {
            "query_theme": theme,
            "total_matched": sum(r["count"] for r in country_breakdown),
            "country_breakdown": country_breakdown,
            "items": items,
        }
    )


@query_bp.route("/image-search", methods=["POST"])
def reverse_image_search():
    if "photo" not in request.files:
        return jsonify({"error": "No query image uploaded"}), 400
    bgr_img = decode_mobile_image(request.files["photo"].read())
    if bgr_img is None:
        return jsonify({"error": "Invalid image"}), 400
    query_phash = compute_phash(bgr_img)
    conn = get_db()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        """
        SELECT sc.copy_id, c.country_name, si.title, si.issue_year, si.item_type, sc.cancellation_status, a.album_name, sc.page_number, sc.row_slot, img.image_path,
               BIT_COUNT(CONV(img.perceptual_hash, 16, 10) ^ CONV(%s, 16, 10)) AS visual_distance
        FROM stamp_images img JOIN stamp_copies sc ON img.copy_id = sc.copy_id JOIN stamp_issues si ON sc.issue_id = si.issue_id
        JOIN countries c ON si.country_id = c.country_id JOIN albums a ON sc.album_id = a.album_id
        WHERE BIT_COUNT(CONV(img.perceptual_hash, 16, 10) ^ CONV(%s, 16, 10)) <= 8 ORDER BY visual_distance ASC
    """,
        (query_phash, query_phash),
    )
    matches = cursor.fetchall()
    breakdown = {}
    for m in matches:
        breakdown[m["country_name"]] = breakdown.get(m["country_name"], 0) + 1
    cursor.close()
    conn.close()
    return jsonify(
        {
            "query_phash": query_phash,
            "total_matched": len(matches),
            "country_breakdown": [
                {"country": k, "count": v} for k, v in breakdown.items()
            ],
            "matches": matches,
        }
    )


@query_bp.route("/all", methods=["GET"])
def list_all_stamps():
    conn = get_db()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("""
        SELECT sc.copy_id, c.country_name, si.title, si.issue_year, si.item_type, sc.cancellation_status, a.album_name, sc.page_number, sc.row_slot,
               COALESCE(sc.valuation_override_inr, si.base_value_inr) AS value_inr, img.image_path, img.perceptual_hash,
               CASE WHEN LOCATE('|', COALESCE(ap.full_page_image_path, '')) > 0
                    THEN SUBSTRING_INDEX(ap.full_page_image_path, '|', -1)
                    ELSE '' END AS source_filename
        FROM stamp_copies sc JOIN stamp_issues si ON sc.issue_id = si.issue_id JOIN countries c ON si.country_id = c.country_id
        JOIN albums a ON sc.album_id = a.album_id
        LEFT JOIN stamp_images img ON sc.copy_id = img.copy_id
        LEFT JOIN album_pages ap ON img.page_id = ap.page_id
        ORDER BY sc.copy_id DESC
    """)
    rows = cursor.fetchall()
    cursor.close()
    conn.close()
    return jsonify(rows)


@query_bp.route("/stats", methods=["GET"])
def get_stats():
    conn = get_db()
    cursor = conn.cursor(dictionary=True)
    cursor.execute(
        "SELECT COUNT(sc.copy_id) AS total_items, COALESCE(SUM(COALESCE(sc.valuation_override_inr, si.base_value_inr)), 0) AS total_value_inr FROM stamp_copies sc JOIN stamp_issues si ON sc.issue_id = si.issue_id"
    )
    valuation = cursor.fetchone()
    cursor.execute("""
        SELECT img.perceptual_hash, MIN(si.title) AS title, MIN(c.country_name) AS country, COUNT(img.image_id) AS total_fed, COUNT(img.image_id) - 1 AS duplicates,
               GROUP_CONCAT(CONCAT(a.album_name, ' Pg ', sc.page_number) SEPARATOR ', ') AS locations, MIN(img.image_path) AS sample_image
        FROM stamp_images img JOIN stamp_copies sc ON img.copy_id = sc.copy_id JOIN stamp_issues si ON sc.issue_id = si.issue_id
        JOIN countries c ON si.country_id = c.country_id JOIN albums a ON sc.album_id = a.album_id
        GROUP BY img.perceptual_hash HAVING COUNT(img.image_id) > 1
    """)
    duplicates = cursor.fetchall()
    cursor.close()
    conn.close()
    return jsonify({"valuation": valuation, "duplicate_groups": duplicates})


@query_bp.route("/rotate/<int:copy_id>", methods=["POST"])
def rotate_stamp_image(copy_id):
    import os, cv2, hashlib, boto3
    from botocore.client import Config
    from stamp_helpers import get_db, decode_mobile_image, compute_phash

    conn = get_db()
    cursor = conn.cursor(dictionary=True)
    cursor.execute("SELECT image_id, image_path FROM stamp_images WHERE copy_id = %s LIMIT 1", (copy_id,))
    row = cursor.fetchone()
    if not row:
        cursor.close()
        conn.close()
        return jsonify({"error": "Image not found"}), 404

    s3 = boto3.client(
        "s3",
        endpoint_url=os.getenv("MINIO_ENDPOINT", "http://minio:9000"),
        aws_access_key_id=os.getenv("MINIO_ACCESS_KEY", "admin"),
        aws_secret_access_key=os.getenv("MINIO_SECRET_KEY", "password123"),
        config=Config(signature_version="s3v4"),
    )
    old_key = row["image_path"].replace("/stamp_media/", "silver/")
    raw_bytes = s3.get_object(Bucket="stamps", Key=old_key)["Body"].read()
    bgr = decode_mobile_image(raw_bytes)
    rot_bgr = cv2.rotate(bgr, cv2.ROTATE_90_CLOCKWISE)

    ok, buf = cv2.imencode(".jpg", rot_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
    new_bytes = buf.tobytes()
    sha256_val = hashlib.sha256(new_bytes).hexdigest()
    phash_val = compute_phash(rot_bgr)
    new_filename = f"crop_{sha256_val[:10]}.jpg"
    new_key = f"silver/crops/{new_filename}"
    new_web_path = f"/stamp_media/crops/{new_filename}"

    s3.put_object(Bucket="stamps", Key=new_key, Body=new_bytes, ContentType="image/jpeg")
    cursor.execute(
        "UPDATE stamp_images SET image_path=%s, sha256_hash=%s, perceptual_hash=%s WHERE image_id=%s",
        (new_web_path, sha256_val, phash_val, row["image_id"]),
    )
    conn.commit()
    cursor.close()
    conn.close()
    return jsonify({"status": "rotated", "image_path": new_web_path})
