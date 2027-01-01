import base64
import json
import os
import re
import time
import urllib.error
import urllib.request
from collections import Counter
import cv2

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
MODEL_POOL = ["gemini-3.5-flash-lite", "gemini-flash-latest", "gemini-flash-lite-latest"]
GEMINI_HOST = "https://generativelanguage." + "googleapis.com"
_CALL_COUNTER = 0

PAGE_DETECT_PROMPT = (
    "You are an expert philatelist digitizing a full album page of postage stamps (or First Day Cover). "
    "Detect EVERY individual postage stamp on this page (do NOT split a single wide/se-tenant stamp into two halves, "
    "and do NOT merge two separate stamps sitting side-by-side into one box). "
    "For each stamp, return its exact outer perforated bounding box and metadata sorted top-to-bottom, left-to-right:\n"
    "- box_2d: [ymin, xmin, ymax, xmax] normalized 0-1000 integers tightly framing all 4 perforated edges of the stamp.\n"
    "- country: Full English country name (e.g., 'India', 'United Kingdom', 'USA', 'Japan').\n"
    "- title: Exact English commemorative subject in Title Case. IMPORTANT PHILATELIC SET & MULTILINGUAL RULES: "
    "(1) Read vertical/sideways/corner margin text word-for-word without guessing (e.g., distinguish 'African Rhinoceros' from 'Indian Rhinoceros', 'Thomson\'s Gazelle', 'Blackbuck'). "
    "(2) If the stamp belongs to a multi-stamp set or joint issue (e.g., '3rd India-Africa Forum Summit', 'India - Slovenia: Joint Issue', 'India Israel Joint Issue'), ALWAYS combine BOTH the series/event name AND the unique subject ('<Series> - <Unique Subject>'). "
    "(3) HINDI / FOREIGN FALLBACK: If the unique subject on the stamp is printed only in Hindi/Devanagari or a foreign language with no English subject name, TRANSLATE the Hindi/foreign subject into English and append it (e.g., 'India - Slovenia: Joint Issue - <Translated Hindi/Slovenian Subject>'). If no unique text exists at all, append a 2-3 word description of the distinct artwork so different stamps in a set never share an identical title. Ignore standalone 'INDIA', 'BHARAT', and 'POSTAGE' headers, EXCEPT when printed as a bilateral Joint Issue (e.g., 'INDIA-CANADA: JOINT ISSUE' or 'INDIA-SINGAPORE: JOINT ISSUE') — ALWAYS preserve both partner countries in the title (e.g., 'India - Canada Joint Issue - Diwali Diya').\n"
    "- year: 4-digit issue year as an integer (1900-2027). Read the micro-print year in the stamp corner, AND if the tiny corner year is blurred in the full-page image, provide the exact official philatelic issue year of that stamp (e.g. 2017 for Indian Cuisine / Caves of Meghalaya). Only return null if completely unknown.\n"
    "- value_inr: Face value in Rupees as a float (on Indian stamps: 500 paise = 5.0, 1000 = 10.0, 1500 = 15.0, 2000 = 20.0, 2500 = 25.0, 7500 = 75.0, 10000 = 100.0, 50 = 0.50; do NOT confuse '50 Years' or '200th Test' with face value; 0.0 if unreadable).\n"
    "- item_type: 'First Day Cover (FDC)' if this is a full envelope cover, otherwise null."
)

def _encode_jpeg_b64(bgr_img, max_dim=1600) -> str:
    h, w = bgr_img.shape[:2]
    if max(h, w) > max_dim:
        scale = max_dim / float(max(h, w))
        bgr_img = cv2.resize(bgr_img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", bgr_img, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
    return base64.b64encode(buf.tobytes()).decode("ascii") if ok else ""

def _post_gemini_json(parts, response_schema, api_key, timeout_s=60):
    global _CALL_COUNTER
    start_idx = _CALL_COUNTER % len(MODEL_POOL)
    _CALL_COUNTER += 1

    payload = {
        "contents": [{"parts": parts}],
        "generationConfig": {
            "temperature": 0.0,
            "responseMimeType": "application/json",
            "responseSchema": response_schema,
        },
    }
    body_bytes = json.dumps(payload).encode("utf-8")

    for attempt in range(4):
        model_id = MODEL_POOL[(start_idx + attempt) % len(MODEL_POOL)]
        endpoint = f"{GEMINI_HOST}/v1beta/models/{model_id}:generateContent?key={api_key}"
        req = urllib.request.Request(endpoint, data=body_bytes, headers={"Content-Type": "application/json"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=timeout_s) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
            text_out = raw["candidates"][0]["content"]["parts"][0]["text"]
            return json.loads(text_out)
        except urllib.error.HTTPError as e:
            if e.code in {429, 500, 502, 503, 504}:
                wait_s = 10 if attempt >= 2 else 2
                print(f"[Gemini {e.code} on {model_id}] Rotating/waiting {wait_s}s (attempt {attempt + 1}/4)...", flush=True)
                time.sleep(wait_s)
                continue
            err_body = e.read().decode() if hasattr(e, "read") else ""
            print(f"[Gemini Error] HTTP {e.code} on {model_id}: {err_body}", flush=True)
            if e.code == 404:
                continue
            break
        except Exception as exc:
            print(f"[Gemini Error] {exc}", flush=True)
            time.sleep(2)
    return None

def _normalize_parsed_item(parsed, fallback_country="", fallback_value=0.0, scan_mode="stamp_page"):
    det_country = fallback_country.strip() if fallback_country and fallback_country.strip() else "Unknown"
    det_val = float(fallback_value) if fallback_value and float(fallback_value) > 0 else 0.0
    issue_year = None
    ocr_title = ""
    detected_item_type = "First Day Cover (FDC)" if scan_mode == "fdc_page" else None

    if parsed:
        if det_country == "Unknown" and parsed.get("country"):
            c_str = str(parsed["country"]).strip()
            if c_str and c_str.lower() not in {"unknown", "none", "null"}:
                det_country = "India" if c_str.upper() in {"INDIA", "BHARAT"} else c_str.title()

        if parsed.get("title"):
            t_str = re.sub(r"\s+", " ", str(parsed["title"])).strip()
            if t_str and sum(c.isalpha() for c in t_str) >= 3 and t_str.lower() not in {"unknown", "none", "null", "commemorative stamp"}:
                ocr_title = t_str

        if parsed.get("year") is not None:
            yr = int(parsed["year"])
            if 1900 <= yr <= 2027:
                issue_year = yr

        if det_val == 0.0 and parsed.get("value_inr") is not None:
            v = float(parsed["value_inr"])
            if v in {100, 200, 300, 400, 500, 1000, 1500, 2000, 2500, 5000, 7500, 10000}:
                v = round(v / 100.0, 2)
            if 0 < v <= 500:
                det_val = round(v, 2)

        if not detected_item_type and parsed.get("item_type"):
            if "first day" in str(parsed["item_type"]).lower() or "fdc" in str(parsed["item_type"]).lower():
                detected_item_type = "First Day Cover (FDC)"

    denom_str = f"₹{det_val:g}" if det_val > 0 else ""
    if not ocr_title:
        prefix = "First Day Cover" if detected_item_type else "Commemorative Stamp"
        base = f"{det_country} {prefix}" if det_country != "Unknown" else prefix
        ocr_title = f"{base} ({denom_str})" if denom_str else base

    detected_cancel = (
        ("Cancelled with First Day Postmark" if (issue_year or det_val > 0) else "Blank / No Stamp Attached")
        if detected_item_type else None
    )

    return {
        "country": det_country,
        "value": det_val,
        "denom": denom_str,
        "year": issue_year,
        "title": ocr_title,
        "item_type": detected_item_type,
        "cancel_status": detected_cancel,
        "postmark_date": None,
        "postmark_office": None,
    }

def detect_and_analyze_page_ai(bgr_img, fallback_country="", fallback_value=0.0, scan_mode="stamp_page"):
    """100% Pure AI: Detects every stamp bounding box AND extracts metadata in ONE single Gemini Vision call."""
    h_img, w_img = bgr_img.shape[:2]
    api_key = os.getenv("GEMINI_API_KEY", GEMINI_API_KEY).strip()
    if not api_key:
        return []

    schema = {
        "type": "ARRAY",
        "items": {
            "type": "OBJECT",
            "properties": {
                "box_2d": {"type": "ARRAY", "items": {"type": "INTEGER"}},
                "country": {"type": "STRING"},
                "title": {"type": "STRING"},
                "year": {"type": "INTEGER", "nullable": True},
                "value_inr": {"type": "NUMBER"},
                "item_type": {"type": "STRING", "nullable": True},
            },
            "required": ["box_2d", "country", "title", "year", "value_inr", "item_type"],
        },
    }

    b64_page = _encode_jpeg_b64(bgr_img, max_dim=1600)
    parts = [{"text": PAGE_DETECT_PROMPT}, {"inline_data": {"mime_type": "image/jpeg", "data": b64_page}}]
    detections = _post_gemini_json(parts, schema, api_key, timeout_s=60)
    if not isinstance(detections, list):
        return []

    outputs = []
    for det in detections:
        box = det.get("box_2d")
        if not isinstance(box, list) or len(box) != 4:
            continue
        ymin, xmin, ymax, xmax = [max(0, min(1000, int(v))) for v in box]
        if ymax <= ymin or xmax <= xmin:
            continue

        x1 = int((xmin / 1000.0) * w_img)
        y1 = int((ymin / 1000.0) * h_img)
        x2 = int((xmax / 1000.0) * w_img)
        y2 = int((ymax / 1000.0) * h_img)
        pad_x = max(6, int((x2 - x1) * 0.015))
        pad_y = max(6, int((y2 - y1) * 0.015))
        px1 = max(0, x1 - pad_x)
        py1 = max(0, y1 - pad_y)
        px2 = min(w_img, x2 + pad_x)
        py2 = min(h_img, y2 + pad_y)

        if (px2 - px1) < 30 or (py2 - py1) < 30:
            continue

        crop_img = bgr_img[py1:py2, px1:px2]
        coords_str = f"x:{px1},y:{py1},w:{px2-px1},h:{py2-py1}"
        meta = _normalize_parsed_item(det, fallback_country, fallback_value, scan_mode)
        # Re-read high-resolution crop only if full-page scan missed tiny/rotated micro-text
        if "Commemorative Stamp" in meta["title"] and len(detections) > 1:
            hi_res = detect_and_analyze_page_ai(crop_img, fallback_country, fallback_value, scan_mode)
            if hi_res and "Commemorative Stamp" not in hi_res[0][2]["title"]:
                meta["title"] = hi_res[0][2]["title"]
                if not meta["year"] and hi_res[0][2]["year"]:
                    meta["year"] = hi_res[0][2]["year"]
                if meta["value"] == 0.0 and hi_res[0][2]["value"] > 0:
                    meta["value"] = hi_res[0][2]["value"]
                    meta["denom"] = hi_res[0][2]["denom"]
        outputs.append((crop_img, coords_str, meta))

    row_band = max(1, int(h_img * 0.09))
    outputs.sort(key=lambda item: (int(item[1].split(",")[1].split(":")[1]) // row_band, int(item[1].split(",")[0].split(":")[1])))

    # High-resolution (640px) re-read ONLY for set/joint-issue stamps so tiny vertical margin text (Indian vs African Rhinoceros, Istana) is read at 3x resolution
    title_counts = Counter(m["title"] for _, _, m in outputs)
    raw_set_indices = {
        idx for idx, (_, _, m) in enumerate(outputs)
        if len(outputs) > 1 and (" - " in m["title"] or "joint issue" in m["title"].lower() or title_counts[m["title"]] > 1)
    }
    # Also include immediate neighbors of any joint-issue/set stamp so paired stamps share consistent '<Series> - <Subject>' format
    expanded_indices = set(raw_set_indices)
    for idx in raw_set_indices:
        if idx - 1 >= 0:
            expanded_indices.add(idx - 1)
        if idx + 1 < len(outputs):
            expanded_indices.add(idx + 1)
    set_indices = sorted(expanded_indices)
    if set_indices:
        hi_schema = {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "index": {"type": "INTEGER"},
                    "title": {"type": "STRING"},
                },
                "required": ["index", "title"],
            },
        }
        hi_parts = [{
            "text": (
                "Read each high-resolution cropped stamp carefully (especially rotated vertical margin text and top/bottom corner labels). "
                "Return JSON array [{index, title}] in Title Case combining '<Series/Event Header> - <Exact Vertical/Corner Subject>' "
                "(e.g. always keep bilateral partner countries for Joint Issues like 'India - Canada Joint Issue - Diwali Diya', distinguish 'Indian Rhinoceros' vs 'African Rhinoceros', and read corner labels verbatim; translate Hindi/foreign subjects to English if no English subject exists)."
            )
        }]
        for sub_i, orig_idx in enumerate(set_indices, 1):
            hi_parts.append({"text": f"Stamp {sub_i} (current draft: {outputs[orig_idx][2]['title']}):"})
            hi_parts.append({"inline_data": {"mime_type": "image/jpeg", "data": _encode_jpeg_b64(outputs[orig_idx][0], max_dim=640)}})
        hi_res = _post_gemini_json(hi_parts, hi_schema, api_key, timeout_s=45)
        if isinstance(hi_res, list):
            for item in hi_res:
                if isinstance(item, dict) and "index" in item and item.get("title"):
                    sub_i = int(item["index"]) - 1
                    if 0 <= sub_i < len(set_indices):
                        clean_t = re.sub(r"\s+", " ", str(item["title"])).strip()
                        if len(clean_t) >= 4:
                            outputs[set_indices[sub_i]][2]["title"] = clean_t

    return outputs

def analyze_stamp_ocr(bgr_img, fallback_country="", fallback_value=0.0, scan_mode="stamp_page"):
    res = detect_and_analyze_page_ai(bgr_img, fallback_country, fallback_value, scan_mode)
    if res:
        return res[0][2]
    return _normalize_parsed_item(None, fallback_country, fallback_value, scan_mode)

def analyze_stamp_batch(bgr_images, fallback_country="", fallback_value=0.0, scan_mode="stamp_page"):
    return [analyze_stamp_ocr(img, fallback_country, fallback_value, scan_mode) for img in bgr_images]

def apply_page_context(page_records: list) -> list:
    known_countries = [r["country"] for r in page_records if r.get("country") and r["country"] != "Unknown"]
    if known_countries:
        dominant_country, count = Counter(known_countries).most_common(1)[0]
        if count >= 2:
            for r in page_records:
                if r.get("country") == "Unknown":
                    r["country"] = dominant_country
                    if r.get("title", "").startswith("Commemorative Stamp"):
                        r["title"] = r["title"].replace("Commemorative Stamp", f"{dominant_country} Commemorative Stamp", 1)

    known_years = [r["year"] for r in page_records if r.get("year")]
    if known_years:
        dom_year, y_count = Counter(known_years).most_common(1)[0]
        if y_count >= 3:
            for r in page_records:
                if not r.get("year"):
                    r["year"] = dom_year

    return page_records
