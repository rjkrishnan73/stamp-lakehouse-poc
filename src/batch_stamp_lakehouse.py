import glob
import hashlib
import os
import boto3
import cv2
from botocore.client import Config
from pyspark.sql import SparkSession
from pyspark.sql import functions as F
from pyspark.sql.types import FloatType, IntegerType, StringType, StructField, StructType

from stamp_crop import compute_phash, decode_mobile_image, detect_and_crop_items
from stamp_ocr import analyze_stamp_ocr, apply_page_context

def get_minio_client():
    return boto3.client(
        "s3",
        endpoint_url="http://minio:9000",
        aws_access_key_id="admin",
        aws_secret_access_key="password123",
        config=Config(signature_version="s3v4"),
    )

def upload_fixtures_to_bronze(fixtures_dir: str) -> list:
    s3 = get_minio_client()
    bucket = "stamps"
    if bucket not in [b["Name"] for b in s3.list_buckets().get("Buckets", [])]:
        s3.create_bucket(Bucket=bucket)

    bronze_keys = []
    for path in sorted(glob.glob(os.path.join(fixtures_dir, "*.jpg"))):
        fname = os.path.basename(path)
        key = f"bronze/pages/{fname}"
        s3.upload_file(path, bucket, key)
        bronze_keys.append(key)
        print(f"[Bronze] Uploaded s3://{bucket}/{key}")
    return bronze_keys

def process_album_page(page_key: str):
    client = get_minio_client()
    raw_bytes = client.get_object(Bucket="stamps", Key=page_key)["Body"].read()
    bgr_img = decode_mobile_image(raw_bytes)
    crops = detect_and_crop_items(bgr_img, scan_mode="stamp_page")

    raw_records = []
    for crop_img, coords in crops:
        ok, buf = cv2.imencode(".jpg", crop_img, [int(cv2.IMWRITE_JPEG_QUALITY), 92])
        if not ok:
            continue
        crop_bytes = buf.tobytes()
        sha256_hex = hashlib.sha256(crop_bytes).hexdigest()
        phash_hex = compute_phash(crop_img)
        ocr = analyze_stamp_ocr(crop_img)

        if ocr["country"] == "Unknown" and ocr["value"] == 0.0 and ocr["title"] == "Commemorative Stamp":
            continue

        crop_key = f"silver/crops/crop_{sha256_hex[:10]}.jpg"
        client.put_object(Bucket="stamps", Key=crop_key, Body=crop_bytes, ContentType="image/jpeg")

        raw_records.append({
            "source_page": os.path.basename(page_key),
            "crop_s3_key": crop_key,
            "crop_coords": coords,
            "perceptual_hash": phash_hex,
            "sha256_hash": sha256_hex,
            "country": ocr["country"],
            "value_inr": float(ocr["value"]),
            "denomination": ocr["denom"],
            "issue_year": ocr["year"],
            "title": ocr["title"],
        })

    enriched = apply_page_context(raw_records)
    return [
        (
            r["source_page"], r["crop_s3_key"], r["crop_coords"],
            r["perceptual_hash"], r["sha256_hash"], r["country"],
            r["value_inr"], r["denomination"], r["issue_year"], r["title"],
        )
        for r in enriched
    ]

def main():
    bronze_keys = upload_fixtures_to_bronze("/home/jovyan/tests/fixtures")

    spark = (
        SparkSession.builder
        .appName("MultiPageStampLakehouse")
        .config("spark.jars.packages", "org.apache.hadoop:hadoop-aws:3.4.1,software.amazon.awssdk:bundle:2.29.52")
        .config("spark.hadoop.fs.s3a.endpoint", "http://minio:9000")
        .config("spark.hadoop.fs.s3a.access.key", "admin")
        .config("spark.hadoop.fs.s3a.secret.key", "password123")
        .config("spark.hadoop.fs.s3a.path.style.access", "true")
        .config("spark.hadoop.fs.s3a.impl", "org.apache.hadoop.fs.s3a.S3AFileSystem")
        .config("spark.hadoop.fs.s3a.connection.ssl.enabled", "false")
        .config("spark.sql.parquet.enableVectorizedReader", "false")
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("WARN")

    # Parallelize across all 5 album pages
    crops_rdd = spark.sparkContext.parallelize(bronze_keys, numSlices=1).flatMap(process_album_page)

    schema = StructType([
        StructField("source_page", StringType(), True),
        StructField("crop_s3_key", StringType(), True),
        StructField("crop_coords", StringType(), True),
        StructField("perceptual_hash", StringType(), True),
        StructField("sha256_hash", StringType(), True),
        StructField("country", StringType(), True),
        StructField("value_inr", FloatType(), True),
        StructField("denomination", StringType(), True),
        StructField("issue_year", IntegerType(), True),
        StructField("title", StringType(), True),
    ])

    silver_df = spark.createDataFrame(crops_rdd, schema=schema).withColumn("processed_ts", F.current_timestamp())
    silver_path = "s3a://stamps/silver/stamp_metadata/"
    silver_df.write.mode("overwrite").parquet(silver_path)

    # Gold Layer: Cross-Page Hamming Distance Duplicate Clustering (<= 10 bits)
    hamming_udf = F.udf(lambda h1, h2: bin(int(h1, 16) ^ int(h2, 16)).count("1"), IntegerType())

    s1 = spark.read.parquet(silver_path).alias("a")
    s2 = spark.read.parquet(silver_path).select("crop_s3_key", "perceptual_hash").alias("b")

    gold_df = (
        s1.join(s2, hamming_udf(F.col("a.perceptual_hash"), F.col("b.perceptual_hash")) <= 10)
        .groupBy("a.source_page", "a.crop_s3_key", "a.country", "a.denomination", "a.issue_year", "a.title", "a.perceptual_hash")
        .agg(
            F.min("b.crop_s3_key").alias("duplicate_group_id"),
            F.count("b.crop_s3_key").alias("copy_count"),
        )
        .orderBy(F.desc("copy_count"), "duplicate_group_id", "source_page")
    )

    gold_path = "s3a://stamps/gold/stamp_catalog/"
    gold_df.write.mode("overwrite").parquet(gold_path)

    catalog = spark.read.parquet(gold_path)
    print(f"\n=== Total Stamps Cataloged Across All Pages: {catalog.count()} ===")
    print("=== Duplicate Clusters Detected (copy_count > 1) ===")
    catalog.filter(F.col("copy_count") > 1).show(50, truncate=False)

    print("=== Sample Full Catalog ===")
    catalog.show(30, truncate=False)
    spark.stop()

if __name__ == "__main__":
    main()
