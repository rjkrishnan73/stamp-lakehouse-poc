import io
import json
import boto3
import mysql.connector
import pyarrow.parquet as pq
from botocore.client import Config

# 1. Set MinIO 'stamps' bucket to public-read so Nginx serves images cleanly
s3 = boto3.client(
    "s3",
    endpoint_url="http://minio:9000",
    aws_access_key_id="admin",
    aws_secret_access_key="password123",
    config=Config(signature_version="s3v4"),
)

policy = {
    "Version": "2012-10-17",
    "Statement": [
        {
            "Effect": "Allow",
            "Principal": {"AWS": ["*"]},
            "Action": ["s3:GetObject"],
            "Resource": ["arn:aws:s3:::stamps/*"],
        }
    ],
}
s3.put_bucket_policy(Bucket="stamps", Policy=json.dumps(policy))
print("Set MinIO 'stamps' bucket policy to public-read!")

# 2. Read Gold Parquet catalog from MinIO and load into MariaDB
objs = s3.list_objects_v2(Bucket="stamps", Prefix="gold/stamp_catalog/").get("Contents", [])
parquet_keys = [o["Key"] for o in objs if o["Key"].endswith(".parquet")]

rows = []
for key in parquet_keys:
    body = s3.get_object(Bucket="stamps", Key=key)["Body"].read()
    table = pq.read_table(io.BytesIO(body))
    rows.extend(table.to_pylist())

conn = mysql.connector.connect(
    host="mariadb",
    user="poc_user",
    password="PocPass123!",
    database="stamp_collection_db",
)
cursor = conn.cursor()

def get_or_create(table, name_col, id_col, val):
    cursor.execute(f"SELECT {id_col} FROM {table} WHERE {name_col}=%s", (val,))
    r = cursor.fetchone()
    if r:
        return r[0]
    cursor.execute(f"INSERT INTO {table} ({name_col}) VALUES (%s)", (val,))
    return cursor.lastrowid

album_id = get_or_create("albums", "album_name", "album_id", "Lakehouse Imported Album")
pages_sorted = sorted({r["source_page"] for r in rows})
page_map = {}
for idx, p_name in enumerate(pages_sorted, start=1):
    web_p = f"/stamp_media/pages/{p_name}"
    cursor.execute(
        "INSERT INTO album_pages (album_id, page_number, full_page_image_path) VALUES (%s,%s,%s) "
        "ON DUPLICATE KEY UPDATE full_page_image_path=VALUES(full_page_image_path)",
        (album_id, idx, web_p),
    )
    cursor.execute("SELECT page_id FROM album_pages WHERE album_id=%s AND page_number=%s", (album_id, idx))
    page_map[p_name] = (idx, cursor.fetchone()[0])

inserted = 0
for idx, r in enumerate(rows, start=1):
    crop_web = "/" + r["crop_s3_key"].replace("silver/crops/", "stamp_media/crops/")
    cursor.execute("SELECT COUNT(*) FROM stamp_images WHERE image_path=%s", (crop_web,))
    if cursor.fetchone()[0] > 0:
        continue

    cid = get_or_create("countries", "country_name", "country_id", r["country"] or "India")
    denom = r.get("denomination") or ""
    val = float(denom.replace("₹", "")) if denom.startswith("₹") else 0.0
    title = r.get("title") or "Commemorative Stamp"
    year = r.get("issue_year")

    cursor.execute(
        "SELECT issue_id FROM stamp_issues WHERE country_id=%s AND title=%s LIMIT 1",
        (cid, title),
    )
    ir = cursor.fetchone()
    if ir:
        issue_id = ir[0]
    else:
        cursor.execute(
            "INSERT INTO stamp_issues (country_id, title, issue_year, denomination, item_type, base_value_inr) VALUES (%s,%s,%s,%s,%s,%s)",
            (cid, title, year, denom, "Single Stamp", val),
        )
        issue_id = cursor.lastrowid

    p_num, p_id = page_map[r["source_page"]]
    cursor.execute(
        "INSERT INTO stamp_copies (issue_id, album_id, page_number, row_slot, gum_condition, cancellation_status, valuation_override_inr) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s)",
        (issue_id, album_id, p_num, f"Item {idx}", "MNH (Mint Never Hinged)", "Uncancelled / Mint", val),
    )
    copy_id = cursor.lastrowid
    cursor.execute(
        "INSERT INTO stamp_images (copy_id, page_id, image_path, perceptual_hash) VALUES (%s,%s,%s,%s)",
        (copy_id, p_id, crop_web, r["perceptual_hash"]),
    )
    inserted += 1

conn.commit()
cursor.close()
conn.close()
print(f"Synced {inserted} Gold catalog stamps into MariaDB!")
