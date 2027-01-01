import os
import re
from collections import Counter
import cv2
import numpy as np
from rapidocr_onnxruntime import RapidOCR
from rapidfuzz import fuzz, process

_OCR_ENGINE = RapidOCR()

COUNTRIES = {
    "INDIA": "India", "BHARAT": "India", "SRI LANKA": "Sri Lanka", "CEYLON": "Sri Lanka",
    "JAPAN": "Japan", "NIPPON": "Japan", "UNITED KINGDOM": "United Kingdom",
    "GREAT BRITAIN": "United Kingdom", "USA": "USA", "UNITED STATES": "USA",
    "AUSTRALIA": "Australia", "CANADA": "Canada", "GERMANY": "Germany",
    "DEUTSCHLAND": "Germany", "FRANCE": "France", "NEPAL": "Nepal", "BHUTAN": "Bhutan",
    "SINGAPORE": "Singapore", "MALAYSIA": "Malaysia", "CHINA": "China", "RUSSIA": "Russia",
    "ITALY": "Italy", "SPAIN": "Spain", "BRAZIL": "Brazil", "SWITZERLAND": "Switzerland",
}

METADATA_NOISE = {
    "POSTAGE", "POSTAGO", "REVENUE", "INDIA", "PAISE", "RUPEES", "RUPEE",
    "FIRST", "DAY", "COVER", "GOVT", "STATE", "NFERENCE", "KOVAI", "MICRON", "EKENT"
}

DICT_WORDS = set()
DICT_LIST_5PLUS = []
if os.path.exists("/usr/share/dict/words"):
    with open("/usr/share/dict/words", encoding="utf-8", errors="ignore") as f:
        for line in f:
            w = line.strip().upper()
            if w.isalpha() and len(w) >= 3:
                DICT_WORDS.add(w)
                if len(w) >= 5:
                    DICT_LIST_5PLUS.append(w)

DICT_WORDS.update({
    "ALAGAPPA", "CHETTIAR", "MARAIMALAI", "ADIGAL", "SAMRAT", "ASHOKA",
    "KOTTAYAM", "SEMINARY", "SWACHH", "BHARAT", "BURMAN", "MANOHAR", "BHAI",
    "PATEL", "BIMAL", "ROY", "RITWIK", "GHATAK", "BUDDHA", "PATNA", "CHOLA",
    "RAJENDRA", "GUJHIYA", "BIRYANI", "DOSA", "DHOKLA", "VADA", "PAV",
    "VASWANI", "DADA", "BIRENDER", "SINGH", "RAO", "MOHAN", "RAJA", "RAM",
    "BHAVAN", "UTTAR", "PRADESH", "SARDAR", "ANTAJI", "MANKESHWAR", "MANN",
    "BAAT", "MILLETS", "SURAKSHIT", "JEEVAN", "PRASHIKSHIT", "PARLIAMENT", "COMPLEX"
})

def _is_garbled_script(word):
    up = word.upper()
    if len(up) <= 2 or up in DICT_WORDS:
        return False
    if re.search(r"[AEIOU]{4,}|[^AEIOUY]{4,}|^[HRG]{2,}|Q[BCDFGHJKLMNPQRSTVWXYZ]", up):
        return True
    if len(up) >= 6 and len(set(up)) <= len(up) * 0.42:
        return True
    return False

def _split_joined_words(s: str) -> list:
    low = s.lower()
    n = len(low)
    dp = [10**9] * (n + 1)
    parent = [0] * (n + 1)
    dp[0] = 0
    for i in range(1, n + 1):
        for j in range(max(0, i - 16), i):
            w = low[j:i]
            cost = 1 if (w.upper() in DICT_WORDS and len(w) >= 3) else (len(w) * 4)
            if dp[j] + cost < dp[i]:
                dp[i] = dp[j] + cost
                parent[i] = j
    res, idx = [], n
    while idx > 0:
        prev = parent[idx]
        res.append(low[prev:idx])
        idx = prev
    return res[::-1]

def _dynamic_normalize_phrase(raw_text):
    t = raw_text.replace("'", " ").replace('"', " ").replace("-", " ")
    t = re.sub(r"(\d)([A-Za-z])", r"\1 \2", t)
    t = re.sub(r"([A-Za-z])(\d)", r"\1 \2", t)
    t = re.sub(r"([a-z])([A-Z])", r"\1 \2", t)

    raw_tokens = []
    for tok in re.findall(r"[A-Za-z]+", t):
        if len(tok) >= 13 and tok.upper() not in DICT_WORDS:
            parts = [p for p in _split_joined_words(tok) if len(p) >= 2]
            avg_len = (sum(len(p) for p in parts) / len(parts)) if parts else 0
            raw_tokens.extend(parts if avg_len >= 3.4 else [tok])
        else:
            raw_tokens.append(tok)

    clean_tokens = []
    for tok in raw_tokens:
        up = tok.upper()
        if "INDIA" in up or up in {"NDIA", "INDLA"}:
            continue
        if up == "BHARAT" and "SWACHH" not in [x.upper() for x in raw_tokens]:
            continue
        if up in METADATA_NOISE or _is_garbled_script(up):
            continue
        if len(up) >= 7 and up not in DICT_WORDS and DICT_LIST_5PLUS:
            match = process.extractOne(up, DICT_LIST_5PLUS, scorer=fuzz.ratio)
            if match and match[1] >= 88 and abs(len(match[0]) - len(up)) <= 1:
                up = match[0]
        if len(up) >= 2:
            clean_tokens.append(up.title())

    # Trim Hindi-to-Latin prefix noise before the first recognized dictionary/philatelic word
    dict_indices = [i for i, w in enumerate(clean_tokens) if w.upper() in DICT_WORDS and len(w) >= 3]
    if dict_indices and dict_indices[0] > 0:
        first_valid = dict_indices[0]
        # Keep 2-letter initials like 'J.P.' or 'R.M.' right before a known surname
        if first_valid >= 1 and len(clean_tokens[first_valid - 1]) == 2 and clean_tokens[first_valid - 1].upper() not in {"TU", "ATE", "KA", "KI", "KE"}:
            first_valid -= 1
        clean_tokens = clean_tokens[first_valid:]
    return " ".join(clean_tokens)

def _extract_neural_lines(bgr_img, min_conf=0.50):
    try:
        result, _ = _OCR_ENGINE(bgr_img)
    except Exception:
        return []
    return [(str(x[1]).strip(), float(x[2])) for x in (result or []) if float(x[2]) >= min_conf and len(str(x[1]).strip()) >= 1]

def _enhance_strip(bgr_crop, scale=2.5):
    if scale == 1.0:
        return bgr_crop
    h, w = bgr_crop.shape[:2]
    up = cv2.resize(bgr_crop, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_CUBIC)
    lab = cv2.cvtColor(up, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    l = cv2.createCLAHE(clipLimit=2.4, tileGridSize=(8, 8)).apply(l)
    bgr_clahe = cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2BGR)
    # Mild unsharp mask so tiny stamp border text & numerals sharpen like a magnifying glass
    blur = cv2.GaussianBlur(bgr_clahe, (0, 0), 1.5)
    return cv2.addWeighted(bgr_clahe, 1.35, blur, -0.35, 0)

def _find_best_upright_crop(bgr_img):
    """Tests 0°, 90°, 180°, 270° and locks onto the single orientation where text is upright."""
    h, w = bgr_img.shape[:2]
    base = _enhance_strip(bgr_img, 2.0 if max(h, w) < 600 else 1.1)
    rotations = [
        (bgr_img, base),
        (cv2.rotate(bgr_img, cv2.ROTATE_90_CLOCKWISE), cv2.rotate(base, cv2.ROTATE_90_CLOCKWISE)),
        (cv2.rotate(bgr_img, cv2.ROTATE_180), cv2.rotate(base, cv2.ROTATE_180)),
        (cv2.rotate(bgr_img, cv2.ROTATE_90_COUNTERCLOCKWISE), cv2.rotate(base, cv2.ROTATE_90_COUNTERCLOCKWISE)),
    ]
    best_score = -1.0
    best_pair = rotations[0]
    best_lines = []

    for orig_rot, proc_rot in rotations:
        lines = _extract_neural_lines(proc_rot, min_conf=0.52)
        joined_up = " ".join(t.upper() for t, _ in lines)
        tokens = re.findall(r"[A-Z]{3,}", joined_up)
        dict_hits = sum(1 for tk in tokens if tk in DICT_WORDS)
        country_bonus = 25.0 if any(c in joined_up for c in ("INDIA", "BHARAT", "POSTAGE", "PAISE")) else 0.0
        conf_sum = sum(c for _, c in lines)
        score = (dict_hits * 18.0) + country_bonus + conf_sum
        if score > best_score:
            best_score = score
            best_pair = (orig_rot, proc_rot)
            best_lines = lines

    return best_pair[0], best_pair[1], best_lines

def analyze_stamp_ocr(bgr_img, fallback_country="", fallback_value=0.0, scan_mode="stamp_page"):
    if scan_mode == "fdc_page":
        h, w = bgr_img.shape[:2]
        upright_orig = bgr_img
        lines = _extract_neural_lines(_enhance_strip(bgr_img, 1.4), 0.52)
    else:
        upright_orig, _, lines = _find_best_upright_crop(bgr_img)

    uh, uw = upright_orig.shape[:2]
    # Zoom 3.5x into the top 30% and bottom 30% border frames where India Post prints titles, years, and denominations
    if scan_mode != "fdc_page" and uh > 60 and uw > 60:
        top_band = _enhance_strip(upright_orig[:int(uh * 0.30), :], 3.2)
        bot_band = _enhance_strip(upright_orig[int(uh * 0.70):uh, :], 3.2)
        zoom_lines = _extract_neural_lines(top_band, 0.45) + _extract_neural_lines(bot_band, 0.45)
        lines = lines + zoom_lines

    raw_texts = [t for t, _ in lines]
    joined = re.sub(r"(\d)([A-Za-z])", r"\1 \2", "\n".join(raw_texts))
    joined = re.sub(r"([A-Za-z])(\d)", r"\1 \2", joined)
    upper_full = re.sub(r"[^A-Z0-9₹./\-\n ]+", " ", joined.upper())

    # 1. Country Detection
    det_country = fallback_country.strip() if fallback_country and fallback_country.strip() else "Unknown"
    if det_country == "Unknown":
        for kw, cname in COUNTRIES.items():
            if kw in upper_full:
                det_country = cname
                break
    if det_country == "Unknown":
        for t in raw_texts:
            alpha = re.sub(r"[^A-Z]", "", t.upper())
            if len(alpha) >= 4:
                m = process.extractOne(alpha, list(COUNTRIES.keys()), scorer=fuzz.partial_ratio)
                if m and m[1] >= 85 and len(alpha) <= len(m[0]) + 4:
                    det_country = COUNTRIES[m[0]]
                    break

    # 2. Denomination / Value (INR) — prioritizing clear 3/4-digit paise (500, 1500, 2000, 7500)
    det_val = float(fallback_value) if fallback_value and float(fallback_value) > 0 else 0.0
    dec_match = re.search(r"(?:₹|RS\.?)\s*(\d+)(?:[.,](\d{1,2}))?", upper_full)
    paise_int = re.search(r"\b(75\s*00|50\s*00|25\s*00|20\s*00|15\s*00|10\s*00|5\s*00|4\s*00|3\s*00|2\s*00|1\s*00|50|25|20|15)\b", upper_full)
    small_int = re.search(r"\b([1-9]|[1-4]\d)\b", upper_full)

    if det_val == 0.0:
        if "ONE RUPEE" in upper_full:
            det_val = 1.0
        elif dec_match:
            det_val = float(f"{dec_match.group(1)}.{dec_match.group(2) or '00'}")
        elif paise_int:
            det_val = round(int(re.sub(r"\s+", "", paise_int.group(1))) / 100.0, 2)
        elif small_int and int(small_int.group(1)) in {1, 2, 3, 4, 5, 10, 15, 20, 25, 50}:
            v = int(small_int.group(1))
            det_val = round(v / 100.0, 2) if v in {15, 20, 25, 50} else float(v)
    denom_str = f"₹{det_val:g}" if det_val > 0 else ""

    if det_country == "Unknown" and (paise_int or "₹" in upper_full or "POSTAG" in upper_full or "BENGALURU" in upper_full):
        det_country = "India"

    # 3. Issue Year (Latest valid 4-digit year so 1923-2011 -> 2011)
    year_norm = re.sub(r"(?<=\d)[OQ](?=\d)", "0", upper_full)
    year_norm = re.sub(r"(?<=\d)[IL](?=\d)", "1", year_norm)
    year_norm = re.sub(r"(?<=20\d)S", "5", year_norm)
    date_match = re.search(r"\b(\d{2})[./-](\d{2})[./-](19\d\d|20\d\d)\b", year_norm)
    postmark_date = f"{date_match.group(3)}-{date_match.group(2)}-{date_match.group(1)}" if date_match else None
    all_years = [int(y) for y in re.findall(r"(?<!\d)(19[4-9]\d|20[0-2]\d)(?!\d)", year_norm)]
    issue_year = int(date_match.group(3)) if date_match else (max(all_years) if all_years else None)

    detected_item_type = "First Day Cover (FDC)" if ("FIRST DAY COVER" in upper_full or scan_mode == "fdc_page") else None
    postmark_office = "Bengaluru 560 001" if ("BENGALURU" in upper_full or "560 001" in upper_full or "560001" in upper_full) else None
    detected_cancel = (("Cancelled with First Day Postmark" if (date_match or postmark_office or paise_int) else "Blank / No Stamp Attached") if detected_item_type else None)

    # 4. Title Extraction from Upright + 3.2x Zoomed Border Strips
    candidates = []
    seen_phrases = []
    for raw_t, conf in sorted(lines, key=lambda x: x[1], reverse=True):
        phrase = _dynamic_normalize_phrase(raw_t)
        alpha_len = sum(c.isalpha() for c in phrase)
        if alpha_len >= 4 and conf >= 0.48:
            if phrase not in seen_phrases:
                seen_phrases.append(phrase)
            words = phrase.split()
            dict_hits = sum(1 for w in words if w.upper() in DICT_WORDS)
            score = (dict_hits * 22) + alpha_len + (conf * 10)
            candidates.append((score, phrase[:80]))

    if len(seen_phrases) >= 2 and fuzz.partial_ratio(seen_phrases[0].upper(), seen_phrases[1].upper()) < 60:
        merged = " ".join(seen_phrases[:2])
        m_words = merged.split()
        m_hits = sum(1 for w in m_words if w.upper() in DICT_WORDS)
        candidates.append(((m_hits * 22) + sum(c.isalpha() for c in merged) + 6, merged[:80]))

    if candidates:
        candidates.sort(key=lambda x: x[0], reverse=True)
        ocr_title = candidates[0][1]
    else:
        prefix = "First Day Cover" if detected_item_type else "Commemorative Stamp"
        base = f"{det_country} {prefix}" if det_country != "Unknown" else prefix
        ocr_title = f"{base} ({denom_str})" if denom_str else base

    ocr_title = re.sub(r"^(?:Drrm|Dirm|Dr\s*Rm)\b", "Dr. RM.", ocr_title, flags=re.I)
    ocr_title = re.sub(r"\bDr\s+([A-Za-z])", lambda m: f"Dr. {m.group(1).upper()}", ocr_title)

    return {
        "country": det_country, "value": det_val, "denom": denom_str,
        "year": issue_year, "title": ocr_title, "item_type": detected_item_type,
        "cancel_status": detected_cancel, "postmark_date": postmark_date,
        "postmark_office": postmark_office,
    }

def apply_page_context(page_records: list) -> list:
    known_countries = [r["country"] for r in page_records if r.get("country") and r["country"] != "Unknown"]
    if not known_countries:
        return page_records
    dominant_country, count = Counter(known_countries).most_common(1)[0]
    if count >= 2:
        for r in page_records:
            if r.get("country") == "Unknown":
                r["country"] = dominant_country
                if r.get("title", "").startswith("Commemorative Stamp"):
                    r["title"] = r["title"].replace("Commemorative Stamp", f"{dominant_country} Commemorative Stamp", 1)
    return page_records
