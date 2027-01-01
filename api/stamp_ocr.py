import json
import os
import re
import urllib.request
from collections import Counter
import cv2
import numpy as np
from rapidocr_onnxruntime import RapidOCR

_OCR_ENGINE = RapidOCR()
OLLAMA_HOST_BASE = "http://172.17.0.1" + ":11434/api/chat"
OLLAMA_URL = os.getenv("OLLAMA_URL", OLLAMA_HOST_BASE)
LLM_MODEL = os.getenv("LLM_MODEL", "qwen2.5:1.5b")

SYSTEM_PROMPT = (
    "You are an expert Indian philatelist cleaning noisy OCR strings from a postage stamp. "
    "Return ONLY valid JSON with keys: country, title, item_type.\n"
    "Rules for 'title':\n"
    "1. Reconstruct the exact, full English commemorative subject, person's full name, monument, or theme in Title Case.\n"
    "2. Fix OCR typos and missing spaces (e.g., 'Sachin Tendulkar:20duTestMatch' -> 'Sachin Tendulkar 200th Test Match', "
    "'EMPLOYEES\\'STATEINSURANCECORPORATION' -> 'Employees\\' State Insurance Corporation', "
    "'SHRINEBASILICAVALANKANNI' -> 'Shrine Basilica Velankanni').\n"
    "3. Completely ignore Hindi/Devanagari transliteration gibberish (like 'HRGT', 'HIRGT', 'Dalle', 'VIONI', 'HTEC') and ignore 'INDIA' / 'POSTAGE'.\n"
    "4. Never invent a title not supported by the raw OCR strings; if no subject text exists, return empty string \"\"."
)

def _extract_lines(bgr_img, min_conf=0.45):
    try:
        result, _ = _OCR_ENGINE(bgr_img)
    except Exception:
        return []
    return [str(x[1]).strip() for x in (result or []) if float(x[2]) >= min_conf and len(str(x[1]).strip()) >= 1]

def _enhance_strip(bgr_crop, scale=1.7):
    h, w = bgr_crop.shape[:2]
    up = cv2.resize(bgr_crop, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_CUBIC)
    lab = cv2.cvtColor(up, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    l = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8)).apply(l)
    return cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2BGR)

def _gather_multiview_ocr(bgr_img, scan_mode="stamp_page"):
    lines_0 = _extract_lines(bgr_img, 0.45)
    if scan_mode == "fdc_page":
        return lines_0, lines_0

    h, w = bgr_img.shape[:2]
    all_lines = list(lines_0)

    if h > 60 and w > 60:
        tb = np.vstack([bgr_img[:int(h * 0.30), :], bgr_img[int(h * 0.70):h, :]])
        all_lines.extend(_extract_lines(_enhance_strip(tb, 1.7), 0.45))

        lcw = cv2.rotate(bgr_img[:, :int(w * 0.25)], cv2.ROTATE_90_CLOCKWISE)
        rccw = cv2.rotate(bgr_img[:, int(w * 0.75):w], cv2.ROTATE_90_COUNTERCLOCKWISE)
        mw = min(lcw.shape[1], rccw.shape[1])
        sides = np.vstack([lcw[:, :mw], rccw[:, :mw]])
        all_lines.extend(_extract_lines(_enhance_strip(sides, 1.8), 0.40))

    if sum(c.isalpha() for t in all_lines for c in t) < 8:
        all_lines.extend(_extract_lines(cv2.rotate(bgr_img, cv2.ROTATE_90_CLOCKWISE), 0.45))
        all_lines.extend(_extract_lines(cv2.rotate(bgr_img, cv2.ROTATE_90_COUNTERCLOCKWISE), 0.45))

    dedup = []
    for t in all_lines:
        if t not in dedup:
            dedup.append(t)
    return dedup, lines_0

def _extract_deterministic_numbers(raw_lines, fallback_value=0.0):
    upper_full = re.sub(r"[^A-Z0-9₹./\-\n ]+", " ", "\n".join(raw_lines).upper())
    upper_full = re.sub(r"(\d)([A-Z])", r"\1 \2", upper_full)
    upper_full = re.sub(r"([A-Z])(\d)", r"\1 \2", upper_full)
    upper_full = re.sub(r"\b20\s*(?:0|D|U|TH)+\s*TEST\b", "200TH TEST", upper_full)

    # 1. Issue Year (exclude '2000' paise denomination so 2000 -> ₹20 never becomes Year 2000)
    yr_norm = re.sub(r"(?<=\d)[OQ](?=\d)", "0", upper_full)
    yr_norm = re.sub(r"(?<=\d)[IL](?=\d)", "1", yr_norm)
    date_match = re.search(r"\b(\d{2})[./-](\d{2})[./-](19[4-9]\d|20[0-1]\d|202[0-7])\b", yr_norm)
    postmark_date = f"{date_match.group(3)}-{date_match.group(2)}-{date_match.group(1)}" if date_match else None
    all_years = [int(y) for y in re.findall(r"(?<!\d)(19[4-9]\d|200[1-9]|20[1-2]\d)(?!\d)", yr_norm) if int(y) <= 2027]
    issue_year = int(date_match.group(3)) if date_match else (max(all_years) if all_years else None)

    # 2. Denomination / Value (INR)
    det_val = float(fallback_value) if fallback_value and float(fallback_value) > 0 else 0.0
    if det_val == 0.0:
        denom_txt = re.sub(r"\b\d{2,3}\s*(?:YEARS?|BIRTH|ANNIVERSARY|TH\s+TEST|TEST)\b", "", upper_full)
        denom_txt = re.sub(r"\b(?:19\d{2}|200[1-9]|20[1-2]\d)\b", "", denom_txt)
        num_norm = re.sub(r"(?<=\d)[OQ](?=\d)", "0", denom_txt)
        num_norm = re.sub(r"(?<=\d)[OQ]\b", "0", num_norm)
        num_norm = re.sub(r"\bS(?=00\b)", "5", num_norm)
        if "YEAR" in upper_full:
            num_norm = re.sub(r"\b(50|100|150)\b", "", num_norm)

        dec_match = re.search(r"(?:₹|RS\.?)\s*(\d+)(?:[.,](\d{1,2}))?", num_norm)
        paise_int = re.search(r"\b(100\s*00|75\s*00|50\s*00|25\s*00|20\s*00|15\s*00|10\s*00|5\s*00|4\s*00|3\s*00|2\s*00|1\s*00|50|25|20|15)\b", num_norm)
        small_int = re.search(r"\b([2-9]|[1-4]\d)\b", num_norm)

        if "ONE RUPEE" in num_norm:
            det_val = 1.0
        elif dec_match:
            det_val = float(f"{dec_match.group(1)}.{dec_match.group(2) or '00'}")
        elif paise_int:
            det_val = round(int(re.sub(r"\s+", "", paise_int.group(1))) / 100.0, 2)
        elif small_int and int(small_int.group(1)) in {2, 3, 4, 5, 10, 15, 20, 25, 50}:
            v = int(small_int.group(1))
            det_val = round(v / 100.0, 2) if v in {15, 20, 25, 50} else float(v)

    return det_val, issue_year, postmark_date

def analyze_stamp_ocr(bgr_img, fallback_country="", fallback_value=0.0, scan_mode="stamp_page"):
    raw_lines, _ = _gather_multiview_ocr(bgr_img, scan_mode=scan_mode)
    det_val, issue_year, postmark_date = _extract_deterministic_numbers(raw_lines, fallback_value=fallback_value)

    det_country = fallback_country.strip() if fallback_country and fallback_country.strip() else "Unknown"
    ocr_title = ""
    detected_item_type = "First Day Cover (FDC)" if (scan_mode == "fdc_page" or "FIRST DAY COVER" in " ".join(raw_lines).upper()) else None

    if raw_lines:
        payload = {
            "model": LLM_MODEL,
            "stream": False,
            "format": "json",
            "options": {"temperature": 0.0, "num_predict": 90},
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": f"Raw OCR strings: {json.dumps(raw_lines)}"},
            ],
        }
        try:
            req = urllib.request.Request(
                OLLAMA_URL,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=25) as resp:
                raw = json.loads(resp.read().decode("utf-8"))
            parsed = json.loads(raw.get("message", {}).get("content", "{}"))

            if det_country == "Unknown" and parsed.get("country"):
                c_str = str(parsed["country"]).strip()
                if c_str and c_str.lower() not in {"unknown", "none", "null"}:
                    det_country = "India" if c_str.upper() in {"INDIA", "BHARAT"} else c_str.title()

            if parsed.get("title"):
                t_str = re.sub(r"\s+", " ", str(parsed["title"])).strip()
                if t_str and sum(c.isalpha() for c in t_str) >= 3 and t_str.lower() not in {"unknown", "none", "null", "commemorative stamp", "india commemorative stamp"}:
                    ocr_title = t_str

            if not detected_item_type and parsed.get("item_type"):
                if "first day" in str(parsed["item_type"]).lower() or "fdc" in str(parsed["item_type"]).lower():
                    detected_item_type = "First Day Cover (FDC)"
        except Exception as exc:
            print(f"[LLM Warning] Ollama fallback: {exc}", flush=True)

    joined_up = " ".join(raw_lines).upper()
    if det_country == "Unknown" and ("INDIA" in joined_up or "NDIA" in joined_up or det_val > 0):
        det_country = "India"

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
        "postmark_date": postmark_date,
        "postmark_office": None,
    }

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
