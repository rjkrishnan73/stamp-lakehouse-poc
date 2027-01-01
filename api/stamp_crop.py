import io
import os
import subprocess
import tempfile
import cv2
import mysql.connector
import numpy as np
import open_clip
import torch
from PIL import Image, ImageOps
from ultralytics import FastSAM

_SAM_MODEL = None
_CLIP_MODEL = None
_CLIP_PREPROCESS = None

def _get_sam():
    global _SAM_MODEL
    if _SAM_MODEL is None:
        os.makedirs("/model_cache", exist_ok=True)
        _SAM_MODEL = FastSAM("/model_cache/FastSAM-s.pt")
    return _SAM_MODEL

def _get_clip():
    global _CLIP_MODEL, _CLIP_PREPROCESS
    if _CLIP_MODEL is None:
        os.makedirs("/model_cache", exist_ok=True)
        model, _, preprocess = open_clip.create_model_and_transforms(
            "ViT-B-32", pretrained="openai", cache_dir="/model_cache"
        )
        model.eval()
        _CLIP_MODEL = model
        _CLIP_PREPROCESS = preprocess
    return _CLIP_MODEL, _CLIP_PREPROCESS

def get_db():
    return mysql.connector.connect(
        host=os.getenv("DB_HOST", "mariadb"),
        port=int(os.getenv("DB_PORT", "3306")),
        user=os.getenv("DB_USER", "poc_user"),
        password=os.getenv("DB_PASSWORD", "PocPass123!"),
        database=os.getenv("DB_NAME", "stamp_collection_db"),
    )

def decode_mobile_image(raw_bytes: bytes):
    try:
        pil_img = Image.open(io.BytesIO(raw_bytes))
        pil_img = ImageOps.exif_transpose(pil_img).convert("RGB")
        arr = np.array(pil_img)
        bgr = cv2.cvtColor(arr, cv2.COLOR_RGB2BGR)
    except Exception:
        with tempfile.NamedTemporaryFile(suffix=".heic") as src, tempfile.NamedTemporaryFile(suffix=".jpg") as dst:
            src.write(raw_bytes)
            src.flush()
            subprocess.run(["heif-convert", "-q", "90", src.name, dst.name], check=True)
            bgr = cv2.imread(dst.name)

    h, w = bgr.shape[:2]
    if max(h, w) > 3000:
        scale = 3000.0 / float(max(h, w))
        bgr = cv2.resize(bgr, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    return bgr

def compute_visual_embedding(bgr_img) -> np.ndarray:
    model, preprocess = _get_clip()
    rgb = cv2.cvtColor(bgr_img, cv2.COLOR_BGR2RGB)
    tensor = preprocess(Image.fromarray(rgb)).unsqueeze(0)
    with torch.no_grad():
        feat = model.encode_image(tensor)
        feat = feat / feat.norm(dim=-1, keepdim=True)
    return feat.squeeze(0).cpu().numpy().astype(np.float32)

def compute_phash(bgr_img) -> str:
    emb = compute_visual_embedding(bgr_img)
    rng = np.random.default_rng(42)
    proj = rng.standard_normal((64, emb.shape[0])).astype(np.float32)
    bits = (proj @ emb) > 0
    val = 0
    for b in bits:
        val = (val << 1) | int(b)
    return f"{val:016x}"

def _merge_continuous_twin_stamps(boxes, gray_img):
    """Merges side-by-side sub-boxes of a single wide stamp (e.g. Parliament Complex) when paper continues seamlessly between them."""
    if len(boxes) < 2:
        return boxes
    boxes = sorted(boxes, key=lambda b: (b[1], b[0]))
    merged = []
    used = [False] * len(boxes)
    h_img, w_img = gray_img.shape[:2]

    for i in range(len(boxes)):
        if used[i]:
            continue
        x1, y1, w1, h1 = boxes[i]
        for j in range(i + 1, len(boxes)):
            if used[j]:
                continue
            x2, y2, w2, h2 = boxes[j]
            # Check if horizontally adjacent on same row with similar height
            y_overlap = max(0, min(y1 + h1, y2 + h2) - max(y1, y2))
            if y_overlap < 0.70 * min(h1, h2):
                continue
            left, right = (boxes[i], boxes[j]) if x1 < x2 else (boxes[j], boxes[i])
            gap = right[0] - (left[0] + left[2])
            if 0 <= gap <= int(0.25 * min(w1, w2)):
                # Sample brightness in the vertical bridge between the two halves
                gx1 = max(0, left[0] + left[2] - 4)
                gx2 = min(w_img, right[0] + 4)
                gy1 = max(y1, y2) + int(0.15 * min(h1, h2))
                gy2 = min(y1 + h1, y2 + h2) - int(0.15 * min(h1, h2))
                if gx2 > gx1 and gy2 > gy1:
                    bridge_mean = float(np.mean(gray_img[gy1:gy2, gx1:gx2]))
                    # Continuous light stamp paper (>155 brightness, not dark stockbook gap)
                    if bridge_mean > 155.0:
                        nx1 = min(x1, x2)
                        ny1 = min(y1, y2)
                        nx2 = max(x1 + w1, x2 + w2)
                        ny2 = max(y1 + h1, y2 + h2)
                        x1, y1, w1, h1 = nx1, ny1, nx2 - nx1, ny2 - ny1
                        used[j] = True
        merged.append((x1, y1, w1, h1))
    return merged

def _nms_and_containment_filter(boxes, iou_thresh=0.30):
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
            if area1 > 0 and (inter / area1) > iou_thresh:
                suppress = True
                break
        if not suppress:
            kept.append(b)
    return kept

def _expand_to_stamp_perforations(bgr_img, gray_img, bx, by, bw, bh):
    """Expands FastSAM inner-artwork crops outward until hitting dark stockbook background or neighbor gap."""
    h_img, w_img = gray_img.shape[:2]
    max_expand_x = max(18, int(bw * 0.16))
    max_expand_y = max(22, int(bh * 0.18))

    # Top expansion: expand upward while strip remains stamp paper (not dark stockbook strip < 75)
    py1 = by
    for step in range(4, max_expand_y + 1, 4):
        cand_y = by - step
        if cand_y <= 2:
            break
        row_strip = gray_img[cand_y:cand_y + 3, bx + int(bw * 0.15):bx + int(bw * 0.85)]
        if row_strip.size > 0 and float(np.mean(row_strip)) < 75.0:
            break
        py1 = cand_y

    # Bottom expansion: expand downward while strip remains stamp paper
    py2 = by + bh
    for step in range(4, max_expand_y + 1, 4):
        cand_y = by + bh + step
        if cand_y >= h_img - 2:
            break
        row_strip = gray_img[cand_y - 3:cand_y, bx + int(bw * 0.15):bx + int(bw * 0.85)]
        if row_strip.size > 0 and float(np.mean(row_strip)) < 75.0:
            break
        py2 = cand_y

    # Left & Right expansion: generous 10% perforated border margin (min 16px)
    pad_x = max(16, int(bw * 0.10))
    px1 = max(0, bx - pad_x)
    px2 = min(w_img, bx + bw + pad_x)
    py1 = max(0, py1 - 6)
    py2 = min(h_img, py2 + 6)
    return px1, py1, px2, py2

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
    max_area_ratio = 0.48 if scan_mode == "fdc_page" else 0.24

    raw_boxes = []
    if results and results[0].boxes is not None:
        for xyxy in results[0].boxes.xyxy.cpu().numpy():
            x1, y1, x2, y2 = [int(v) for v in xyxy]
            bw, bh = x2 - x1, y2 - y1
            area = bw * bh
            aspect = bw / float(bh) if bh > 0 else 0
            touches_edge = (x1 <= 3 or y1 <= 3 or x2 >= w_img - 3 or y2 >= h_img - 3)
            if not touches_edge and (page_area * min_area_ratio <= area <= page_area * max_area_ratio):
                if 0.35 <= aspect <= 2.95 and bw >= w_img * 0.06 and bh >= h_img * 0.06:
                    raw_boxes.append((x1, y1, bw, bh))

    gray_img = cv2.cvtColor(bgr_img, cv2.COLOR_BGR2GRAY)
    clean_boxes = _nms_and_containment_filter(raw_boxes, iou_thresh=0.30)
    clean_boxes = _merge_continuous_twin_stamps(clean_boxes, gray_img)
    clean_boxes = _nms_and_containment_filter(clean_boxes, iou_thresh=0.30)

    row_band = max(1, int(h_img * 0.09))
    clean_boxes.sort(key=lambda b: (b[1] // row_band, b[0]))

    crops = []
    for (bx, by, bw, bh) in clean_boxes:
        px1, py1, px2, py2 = _expand_to_stamp_perforations(bgr_img, gray_img, bx, by, bw, bh)
        crops.append((bgr_img[py1:py2, px1:px2], f"x:{px1},y:{py1},w:{px2-px1},h:{py2-py1}"))

    return crops

def get_or_create_id(cursor, table, name_col, id_col, val):
    cursor.execute(f"SELECT {id_col} FROM {table} WHERE {name_col} = %s", (val,))
    row = cursor.fetchone()
    if row:
        return row[0]
    cursor.execute(f"INSERT INTO {table} ({name_col}) VALUES (%s)", (val,))
    return cursor.lastrowid
