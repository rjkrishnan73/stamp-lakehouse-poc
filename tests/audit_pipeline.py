import json
import os
import re
import sys
import urllib.request
import boto3
from botocore.client import Config

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../src")))

from stamp_crop import decode_mobile_image
from stamp_ocr import _OCR_ENGINE, DICT_WORDS

REPORT_PATH = os.path.join(os.path.dirname(__file__), "audit_report.json")

def _get_s3():
    return boto3.client(
        "s3",
        endpoint_url=os.getenv("MINIO_ENDPOINT", "http://minio:9000"),
        aws_access_key_id="admin",
        aws_secret_access_key="password123",
        config=Config(signature_version="s3v4"),
    )

def _read_s3_image(s3, key):
    raw = s3.get_object(Bucket="stamps", Key=key)["Body"].read()
    return decode_mobile_image(raw)

def run_full_audit():
    s3 = _get_s3()
    api_url = os.getenv("STAMP_API_URL", "http://stamp-web:8080/stamp-api/all")
    with urllib.request.urlopen(api_url, timeout=15) as resp:
        rows = json.loads(resp.read().decode("utf-8"))

    if not rows:
        print("No uploaded stamps found in Web UI yet. Upload pages via http://192.168.1.36:8085 first!")
        return

    report = {"total_stamps": len(rows), "issues_found": 0, "defects": [], "verified_items": []}
    print(f"\n==================== STAMP PIPELINE INTELLIGENCE AUDIT ({len(rows)} Stamps) ====================")

    for r in rows:
        copy_id = r["copy_id"]
        title = r.get("title") or ""
        year = r.get("issue_year")
        val = float(r.get("value_inr") or 0.0)
        crop_key = (r.get("image_path") or "").replace("/stamp_media/", "silver/")

        raw_ocr_lines = []
        if crop_key:
            try:
                bgr_crop = _read_s3_image(s3, crop_key)
                res, _ = _OCR_ENGINE(bgr_crop)
                raw_ocr_lines = [str(x[1]).strip() for x in (res or []) if float(x[2]) >= 0.45]
            except Exception as e:
                raw_ocr_lines = [f"<Error reading crop: {e}>"]

        joined_raw = " ".join(raw_ocr_lines)
        item_defects = []

        # 1. Generic Fallback Check
        if "Commemorative Stamp" in title:
            item_defects.append("FALLBACK_TITLE: Fell back to generic title despite raw OCR lines")

        # 2. Over-Split / Short Fragment Check (e.g., 'Rut Shy Ama', 'gitm Kadadi')
        words = title.split()
        short_non_dict = [
            w for w in words
            if len(w) <= 3 and w.upper() not in DICT_WORDS
            and w.upper() not in {"OF", "AND", "THE", "IN", "ON", "AT", "TO", "PT.", "DR.", "RM.", "J.", "P.", "T.", "M."}
        ]
        if short_non_dict:
            item_defects.append(f"FRAGMENTED_WORDS: Suspicious short/non-dict tokens {short_non_dict}")

        # 3. Truncation Check (Raw OCR has clear English words missing from final title)
        raw_alpha_words = {
            w.upper() for w in re.findall(r"[A-Za-z]{5,}", joined_raw)
            if w.upper() in DICT_WORDS and w.upper() not in {"INDIA", "POSTAGE", "PAISE", "RUPEES", "SHARI"}
        }
        title_upper_words = {w.upper() for w in re.findall(r"[A-Za-z]{4,}", title)}
        missing_words = sorted(raw_alpha_words - title_upper_words)
        if missing_words:
            item_defects.append(f"TRUNCATED_TITLE: Raw OCR saw {missing_words} which was dropped from '{title}'")

        # 4. Missing or Outdated Year Check
        raw_years = [int(y) for y in re.findall(r"(?<!\d)(19[4-9]\d|20[0-2]\d)(?!\d)", joined_raw)]
        if year is None:
            item_defects.append(f"MISSING_YEAR: Year is NULL (raw OCR years: {raw_years or 'none horizontally'})")
        elif raw_years and max(raw_years) > int(year):
            item_defects.append(f"STALE_YEAR: Saved {year}, but newer year {max(raw_years)} exists in OCR")

        # 5. Zero Value Check
        if val <= 0.0:
            item_defects.append(f"ZERO_VALUE: Value is ₹0.00 (raw OCR: {raw_ocr_lines})")

        entry = {
            "copy_id": copy_id,
            "page": f"{r.get('album_name')} Pg {r.get('page_number')} ({r.get('row_slot')})",
            "saved_title": title,
            "saved_year": year,
            "saved_value": val,
            "raw_ocr": raw_ocr_lines,
            "defects": item_defects,
        }

        if item_defects:
            report["issues_found"] += len(item_defects)
            report["defects"].append(entry)
            print(f"\n[DEFECT] #{copy_id} ({entry['page']}) -> Title: '{title}' | Year: {year} | ₹{val:g}")
            print(f"         Raw OCR: {raw_ocr_lines}")
            for d in item_defects:
                print(f"         -> {d}")
        else:
            report["verified_items"].append(entry)

    with open(REPORT_PATH, "w", encoding="utf-8") as f:
        json.dump(report, f, indent=2)

    print("\n===========================================================================================")
    print(f"AUDIT SUMMARY: {len(report['verified_items'])}/{len(rows)} stamps clean | {len(report['defects'])} stamps flagged ({report['issues_found']} total issues)")
    print(f"Full diagnostic JSON saved to: {REPORT_PATH}")
    print("===========================================================================================\n")

if __name__ == "__main__":
    run_full_audit()
