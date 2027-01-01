# Stamp Collection Lakehouse & AI Vision Platform

End-to-end philatelic cataloging platform combining a **Medallion Data Lakehouse (Bronze -> Silver -> Gold)** with an interactive **OLTP Web UI**.

## Architecture Stack
* **Object Storage:** MinIO S3 (`bronze/pages/`, `silver/crops/`, `silver/stamp_metadata/`, `gold/stamp_catalog/`)
* **AI Vision Pipeline:** Ultralytics `FastSAM-s` (segmentation), OpenAI `CLIP-ViT-B-32` (512-dim visual embeddings & 64-bit SimHash), and `RapidOCR` (4-rotation & border-zoom OCR)
* **Batch Analytics:** Apache Spark (`PySpark`) with Hamming-distance duplicate clustering
* **Web & OLTP Layer:** MariaDB 11, Flask + Gunicorn REST API, and Nginx reverse proxy

## Quick Start
```bash
docker compose up -d --build
```
* **Web UI:** `http://<VM_IP>:8085`
* **JupyterLab:** `http://<VM_IP>:8888/lab?token=bigdata`
* **MinIO Console:** `http://<VM_IP>:9001` (`admin` / `password123`)
