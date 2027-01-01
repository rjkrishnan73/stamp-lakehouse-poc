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

SINGLE_PROMPT = (
    "You are an expert philatelist cataloging a cropped postage stamp image. "
    "Examine the image carefully (even if sideways or rotated 90/180/270 degrees) and return strict JSON with:\n"
    "- country: Full English country name (e.g., 'India', 'United Kingdom', 'USA', 'Japan').\n"
    "- title: Exact English commemorative subject, person's full name, monument, or organization printed on the stamp in Title Case "
    "(ignore Hindi/Malayalam/regional script, ignore 'INDIA' and 'POSTAGE'; if only an illustration with no English title, give a concise 2-4 word description).\n"
    "- year: 4-digit issue year printed on the stamp as an integer (1900-2027), or null if not printed.\n"
    "- value_inr: Face value in Rupees as a float (on Indian stamps: 500 paise = 5.0, 1000 = 10.0, 1500 = 15.0, 2000 = 20.0, 2500 = 25.0, 10000 = 100.0, 50 = 0.50; do NOT confuse '50 Years' or '200th Test' with face value; 0.0 if unreadable).\n"
    "- item_type: 'First Day Cover (FDC)' if this is a full envelope cover, otherwise null."
)

BATCH_PROMPT = (
    "You are an expert philatelist cataloging a batch of cropped postage stamp images labeled Crop 1 through Crop N. "
    "Examine every stamp carefully (even if sideways or rotated 90/180/270 degrees) and return a strict JSON array with one object per crop in order:\n"
    "- index: The 1-based integer crop number (1..N).\n"
    "- country: Full English country name (e.g., 'India', 'United Kingdom', 'USA', 'Japan').\n"
    "- title: Exact English commemorative subject, person's full name, monument, or organization printed on the stamp in Title Case "
    "(ignore Hindi/Malayalam/regional script, ignore 'INDIA' and 'POSTAGE'; if only an illustration with no English title, give a concise 2-4 word description).\n"
    "- year: 4-digit issue year printed on the stamp as an integer (1900-2027), or null if not printed.\n"
    "- value_inr: Face value in Rupees as a float (on Indian stamps: 500 paise = 5.0, 1000 = 10.0, 1500 = 15.0, 2000 = 20.0, 2500 = 25.0, 10000 = 100.0, 50 = 0.50; do NOT confuse '50 Years' or '200th Test' with face value; 0.0 if unreadable).\n"
    "- item_type: 'First Day Cover (FDC)' if this is a full envelope cover, otherwise null."
)

def _encode_jpeg_b64(bgr_img, max_dim=512) -> str:
    h, w = bgr_img.shape[:2]
    if max(h, w) > max_dim:
        scale = max_dim / float(max(h, w))
        bgr_img = cv2.resize(bgr_img, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", bgr_img, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    return base64.b64encode(buf.tobytes()).decode("ascii") if ok else ""

def _post_gemini_json(parts, response_schema, api_key, timeout_s=45):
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

def analyze_stamp_ocr(bgr_img, fallback_country="", fallback_value=0.0, scan_mode="stamp_page"):
    api_key = os.getenv("GEMINI_API_KEY", GEMINI_API_KEY).strip()
    schema = {
        "type": "OBJECT",
        "properties": {
            "country": {"type": "STRING"},
            "title": {"type": "STRING"},
            "year": {"type": "INTEGER", "nullable": True},
            "value_inr": {"type": "NUMBER"},
            "item_type": {"type": "STRING", "nullable": True},
        },
        "required": ["country", "title", "year", "value_inr", "item_type"],
    }
    parsed = None
    if api_key:
        b64 = _encode_jpeg_b64(bgr_img, max_dim=1024 if scan_mode == "fdc_page" else 640)
        parts = [{"text": SINGLE_PROMPT}, {"inline_data": {"mime_type": "image/jpeg", "data": b64}}]
        parsed = _post_gemini_json(parts, schema, api_key, timeout_s=30)
    return _normalize_parsed_item(parsed, fallback_country, fallback_value, scan_mode)

def analyze_stamp_batch(bgr_images, fallback_country="", fallback_value=0.0, scan_mode="stamp_page"):
    """Processes ALL crops on an album page in ONE single Gemini API call (~4-6s total per page!)."""
    if not bgr_images:
        return []
    if len(bgr_images) == 1:
        return [analyze_stamp_ocr(bgr_images[0], fallback_country, fallback_value, scan_mode)]

    api_key = os.getenv("GEMINI_API_KEY", GEMINI_API_KEY).strip()
    batch_schema = {
        "type": "ARRAY",
        "items": {
            "type": "OBJECT",
            "properties": {
                "index": {"type": "INTEGER"},
                "country": {"type": "STRING"},
                "title": {"type": "STRING"},
                "year": {"type": "INTEGER", "nullable": True},
                "value_inr": {"type": "NUMBER"},
                "item_type": {"type": "STRING", "nullable": True},
            },
            "required": ["index", "country", "title", "year", "value_inr", "item_type"],
        },
    }

    parsed_map = {}
    if api_key:
        parts = [{"text": BATCH_PROMPT}]
        for idx, img in enumerate(bgr_images, 1):
            parts.append({"text": f"Crop {idx}:"})
            parts.append({"inline_data": {"mime_type": "image/jpeg", "data": _encode_jpeg_b64(img, max_dim=480)}})
        res_list = _post_gemini_json(parts, batch_schema, api_key, timeout_s=60)
        if isinstance(res_list, list):
            for item in res_list:
                if isinstance(item, dict) and "index" in item:
                    parsed_map[int(item["index"])] = item

    results = []
    for idx in range(1, len(bgr_images) + 1):
        results.append(_normalize_parsed_item(parsed_map.get(idx), fallback_country, fallback_value, scan_mode))
    return results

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
