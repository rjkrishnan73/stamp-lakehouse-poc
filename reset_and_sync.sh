#!/usr/bin/env bash
set -e

PROJECT_DIR="$HOME/stamp-lakehouse-poc"
cd "$PROJECT_DIR"

echo "=== [1/4] Syncing latest CV & OCR code to api/ and stamp-web ==="
cp "$PROJECT_DIR/src/stamp_crop.py" "$PROJECT_DIR/api/stamp_crop.py"
cp "$PROJECT_DIR/src/stamp_ocr.py" "$PROJECT_DIR/api/stamp_ocr.py"
docker cp "$PROJECT_DIR/src/stamp_crop.py" stamp-web:/app/stamp_crop.py
docker cp "$PROJECT_DIR/src/stamp_ocr.py" stamp-web:/app/stamp_ocr.py
docker cp "$PROJECT_DIR/api/stamp_helpers.py" stamp-web:/app/stamp_helpers.py
docker cp "$PROJECT_DIR/api/stamp_upload.py" stamp-web:/app/stamp_upload.py
docker cp "$PROJECT_DIR/api/stamp_catalog.py" stamp-web:/app/stamp_catalog.py
docker cp "$PROJECT_DIR/api/stamp_queries.py" stamp-web:/app/stamp_queries.py
docker cp "$PROJECT_DIR/api/stamp_service.py" stamp-web:/app/stamp_service.py
docker cp "$PROJECT_DIR/web/styles.css" stamp-web:/usr/share/nginx/html/styles.css
docker cp "$PROJECT_DIR/web/auth_users.js" stamp-web:/usr/share/nginx/html/auth_users.js
docker cp "$PROJECT_DIR/web/index.html" stamp-web:/usr/share/nginx/html/index.html
docker cp "$PROJECT_DIR/web/stamps.html" stamp-web:/usr/share/nginx/html/stamps.html
docker cp "$PROJECT_DIR/web/stamps.js" stamp-web:/usr/share/nginx/html/stamps.js

echo "=== [2/4] Clearing all objects from MinIO 'stamps' bucket ==="
docker exec stamp-web python3 -c "
import boto3
from botocore.client import Config
s3 = boto3.client(
    's3',
    endpoint_url='http://minio:9000',
    aws_access_key_id='admin',
    aws_secret_access_key='password123',
    config=Config(signature_version='s3v4'),
)
objs = s3.list_objects_v2(Bucket='stamps').get('Contents', [])
if objs:
    s3.delete_objects(Bucket='stamps', Delete={'Objects': [{'Key': o['Key']} for o in objs]})
print(f'Cleared {len(objs)} objects from MinIO.')
"

echo "=== [3/4] Truncating all MariaDB catalog tables ==="
docker exec -i stamp-mariadb mariadb -upoc_user -pPocPass123! stamp_collection_db -e "
SET FOREIGN_KEY_CHECKS=0;
TRUNCATE TABLE stamp_images;
TRUNCATE TABLE stamp_copies;
TRUNCATE TABLE issue_themes;
TRUNCATE TABLE stamp_issues;
TRUNCATE TABLE album_pages;
TRUNCATE TABLE albums;
SET FOREIGN_KEY_CHECKS=1;
SELECT 'MariaDB tables truncated!' AS status;
"

echo "=== [4/4] Restarting stamp-web to activate updated code ==="
docker restart stamp-web
sleep 3

IP_ADDR=$(hostname -I | awk '{print $1}')
echo "=========================================================="
echo "Ready! Hard-refresh (Ctrl + F5) http://${IP_ADDR}:8085"
echo "=========================================================="
