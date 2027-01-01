import io
import os
import subprocess
import tempfile
import cv2
import numpy as np
from PIL import Image
import mysql.connector
from ultralytics import FastSAM
from sentence_transformers import SentenceTransformer

_SAM_MODEL = None
_CLIP_MODEL = None

def _get_sam():
    global _SAM_MODEL
    if _SAM_MODEL is None:
        weights = os.path.join(os.getenv("YOLO_CONFIG_DIR", "/model_cache"), "FastSAM-s.pt")
        _SAM_MODEL = FastSAM(weights)
    return _SAM_MODEL

def _get_clip():
    global _CLIP_MODEL
    if _CLIP_MODEL is None:
        _CLIP_MODEL = SentenceTransformer("clip-ViT-B-32", device="cpu")
    return _CLIP_MODEL

def get_db():
    return mysql.connector.connect(
        host=os.getenv("DB_HOST", "mariadb"),
        user=os.getenv("DB_USER", "poc_user"),
        password=os.getenv("DB_PASS", "PocPass123!"),
        database=os.getenv("DB_NAME", "stamp_collection_db"),
    )

def decode_mobile_image(raw_bytes):
    arr = np.frombuffer(raw_bytes, np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is not None:
        return img
    try:
        pil_img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
        return cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR)
    except Exception:
        with tempfile.NamedTemporaryFile(suffix=".heic") as src, tempfile.NamedTemporaryFile(suffix=".jpg") as dst:
            src.write(raw_bytes)
            src.flush()
            subprocess.run(["heif-convert", "-q", "90", src.name, dst.name], check=True)
            return cv2.imread(dst.name)

def compute_visual_embedding(bgr_img) -> np.ndarray:
    rgb = cv2.cvtColor(bgr_img, cv2.COLOR_BGR2RGB)
    pil_img = Image.fromarray(rgb)
    emb = _get_clip().encode(pil_img, normalize_embeddings=True)
    return np.asarray(emb, dtype=np.float32)

def compute_phash(bgr_img) -> str:
    emb = compute_visual_embedding(bgr_img)
    bands = emb.reshape(64, 8).mean(axis=1)
    med = float(np.median(bands))
    bits = (bands > med).tolist()
    return f"{int(''.join(['1' if b else '0' for b in bits]), 2):016x}"

def _nms_and_containment_filter(boxes, iou_thresh=0.30):
    """Suppresses overlapping boxes AND sub-part boxes nested inside a full stamp."""
    if not boxes:
        return []
    boxes = sorted(boxes, key=lambda b: b[2] * b[3], reverse=True)
    kept = []
    for b in boxes:
        x1, y1, w1, h1 = b
        area1 = float(w1 * h1)
        suppress = False
        for k in kept:
            x2, y2, w2, h2 = k
            ix1, iy1 = max(x1, x2), max(y1, y2)
            ix2, iy2 = min(x1 + w1, x2 + w2), min(y1 + h1, y2 + h2)
            inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
            # Suppress if >30% of smaller box is inside a larger detected stamp (prevents half-stamp duplicates)
            if area1 > 0 and (inter / area1) > iou_thresh:
                suppress = True
                break
        if not suppress:
            kept.append(b)
    return kept

def detect_and_crop_items(bgr_img, scan_mode="stamp_page"):
    h_img, w_img = bgr_img.shape[:2]
    if scan_mode == "single":
        return [(bgr_img, f"x:0,y:0,w:{w_img},h:{h_img}")]

    sam = _get_sam()
    results = sam(
        bgr_img,
        device="cpu",
        retina_masks=False,
        imgsz=1024,
        conf=0.25,
        iou=0.75,
        verbose=False,
    )

    page_area = float(w_img * h_img)
    min_area_ratio = 0.06 if scan_mode == "fdc_page" else 0.008
    max_area_ratio = 0.48 if scan_mode == "fdc_page" else 0.22

    raw_boxes = []
    if results and results[0].boxes is not None:
        for xyxy in results[0].boxes.xyxy.cpu().numpy():
            x1, y1, x2, y2 = [int(v) for v in xyxy]
            bw, bh = x2 - x1, y2 - y1
            area = bw * bh
            aspect = bw / float(bh) if bh > 0 else 0
            touches_edge = (x1 <= 3 or y1 <= 3 or x2 >= w_img - 3 or y2 >= h_img - 3)
            if not touches_edge and (page_area * min_area_ratio <= area <= page_area * max_area_ratio):
                if 0.35 <= aspect <= 2.85 and bw >= w_img * 0.06 and bh >= h_img * 0.06:
                    raw_boxes.append((x1, y1, bw, bh))

    clean_boxes = _nms_and_containment_filter(raw_boxes, iou_thresh=0.30)
    row_band = max(1, int(h_img * 0.09))
    clean_boxes.sort(key=lambda b: (b[1] // row_band, b[0]))

    crops = []
    for (bx, by, bw, bh) in clean_boxes:
        pad_x = max(14, int(bw * 0.09))
        pad_y = max(14, int(bh * 0.09))
        px1 = max(0, bx - pad_x)
        py1 = max(0, by - pad_y)
        px2 = min(w_img, bx + bw + pad_x)
        py2 = min(h_img, by + bh + pad_y)
        crops.append((bgr_img[py1:py2, px1:px2], f"x:{px1},y:{py1},w:{px2-px1},h:{py2-py1}"))

    return crops

def get_or_create_id(cursor, table, name_col, id_col, val):
    cursor.execute(f"SELECT {id_col} FROM {table} WHERE {name_col} = %s", (val,))
    row = cursor.fetchone()
    if row:
        return row[0]
    cursor.execute(f"INSERT INTO {table} ({name_col}) VALUES (%s)", (val,))
    return cursor.lastrowid
