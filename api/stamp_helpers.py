import os
import boto3
import mysql.connector
from botocore.client import Config
from stamp_crop import decode_mobile_image, compute_phash, detect_and_crop_items, get_or_create_id
from stamp_ocr import analyze_stamp_ocr, analyze_stamp_batch, detect_and_analyze_page_ai, apply_page_context

def get_db():
    return mysql.connector.connect(
        host=os.getenv("DB_HOST", "mariadb"),
        user=os.getenv("DB_USER", "poc_user"),
        password=os.getenv("DB_PASS", "PocPass123!"),
        database=os.getenv("DB_NAME", "stamp_collection_db"),
    )

def get_s3():
    return boto3.client(
        "s3",
        endpoint_url=os.getenv("MINIO_ENDPOINT", "http://minio:9000"),
        aws_access_key_id=os.getenv("MINIO_ACCESS_KEY", "admin"),
        aws_secret_access_key=os.getenv("MINIO_SECRET_KEY", "password123"),
        config=Config(signature_version="s3v4"),
    )
