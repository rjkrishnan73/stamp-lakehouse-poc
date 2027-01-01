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
        host=os.getenv("DB_HOST", "127.0.0.1"),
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
    """Computes a normalized 512-dim CLIP visual embedding for duplicate & similarity search."""
    rgb = cv2.cvtColor(bgr_img, cv2.COLOR_BGR2RGB)
    pil_img = Image.fromarray(rgb)
    emb = _get_clip().encode(pil_img, normalize_embeddings=True)
    return np.asarray(emb, dtype=np.float32)

def compute_phash(bgr_img) -> str:
    """Projects the 512-dim CLIP embedding into a 64-bit SimHash hex for MariaDB BIT_COUNT compatibility."""
    emb = compute_visual_embedding(bgr_img)
    # Reshape 512 dims -> 64 bands of 8 dims and compare each band mean against global median
    bands = emb.reshape(64, 8).mean(axis=1)
    med = float(np.median(bands))
    bits = (bands > med).tolist()
    return f"{int(''.join(['1' if b else '0' for b in bits]), 2):016x}"

def _nms_boxes(boxes, iou_thresh=0.35):
    if not boxes:
        return []
    boxes = sorted(boxes, key=lambda b: b[2] * b[3], reverse=True)
    kept = []
    for b in boxes:
        x1, y1, w1, h1 = b
        suppress = False
        for k in kept:
            x2, y2, w2, h2 = k
            ix1, iy1 = max(x1, x2), max(y1, y2)
            ix2, iy2 = min(x1 + w1, x2 + w2), min(y1 + h1, y2 + h2)
            inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
            smaller = min(w1 * h1, w2 * h2)
            if smaller > 0 and (inter / smaller) > iou_thresh:
                suppress = True
                break
        if not suppress:
            kept.append(b)
    return kept

def _split_wide_pair(box, bgr_img):
    x1, y1, bw, bh = box
    if (bw / float(bh)) <= 1.52 or bw < 180:
        return [box]
    roi = cv2.cvtColor(bgr_img[y1:y1 + bh, x1:x1 + bw], cv2.COLOR_BGR2GRAY)
    grad_x = np.abs(cv2.Sobel(roi, cv2.CV_32F, 1, 0, ksize=3))
    col_energy = grad_x.mean(axis=0)
    m = int(bw * 0.30)
    mid = col_energy[m:bw - m]
    if len(mid) == 0:
        return [box]
    split_x = int(np.argmin(mid)) + m
    if col_energy[split_x] < col_energy.mean() * 0.45:
        return [(x1, y1, split_x, bh), (x1 + split_x, y1, bw - split_x, bh)]
    return [box]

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
        conf=0.35,
        iou=0.70,
        verbose=False,
    )

    page_area = float(w_img * h_img)
    min_area_ratio = 0.06 if scan_mode == "fdc_page" else 0.005
    max_area_ratio = 0.48 if scan_mode == "fdc_page" else 0.11

    raw_boxes = []
    if results and results[0].boxes is not None:
        for xyxy in results[0].boxes.xyxy.cpu().numpy():
            x1, y1, x2, y2 = [int(v) for v in xyxy]
            bw, bh = x2 - x1, y2 - y1
            area = bw * bh
            aspect = bw / float(bh) if bh > 0 else 0
            touches_edge = (x1 <= 4 or y1 <= 4 or x2 >= w_img - 4 or y2 >= h_img - 4)
            if not touches_edge and (page_area * min_area_ratio <= area <= page_area * max_area_ratio):
                if 0.42 <= aspect <= 2.60 and bw >= w_img * 0.05 and bh >= h_img * 0.05:
                    for sb in _split_wide_pair((x1, y1, bw, bh), bgr_img):
                        raw_boxes.append(sb)

    clean_boxes = _nms_boxes(raw_boxes, iou_thresh=0.35)
    row_band = max(1, int(h_img * 0.09))
    clean_boxes.sort(key=lambda b: (b[1] // row_band, b[0]))

    # Add 2.5% padding around each detected stamp so perforated edges are preserved cleanly
    crops = []
    for (bx, by, bw, bh) in clean_boxes:
        pad_x = int(bw * 0.03)
        pad_y = int(bh * 0.03)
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
