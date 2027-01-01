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
    "CHAMPARAN", "SATYAGRAHA", "ADIKAVI", "NANNAYA", "BHISHAM", "SAHNI", "SACHIN", "TENDULKAR", "ACHARYA", "GYANSAGAR", "CUSTOMS", "NILGIRI",
    "WOOD", "PIGEON", "VULNERABLE", "BIRDS", "TRAM", "BUS", "FORD", "AUSTIN",
    "DOUBLE", "DECKER", "BOUTCHA", "PALANQUIN", "COFFEE", "LITTI", "CHOKHA",
    "CHHOLE", "BHATURE", "TIRUPATI", "LADDOO", "MOTICHUR", "SANDESH", "DAL", "BATI",
    "CHHAPPAN", "BHOG", "INSTITUTE", "DEFENCE", "STUDIES", "ANALYSES", "RASHTRAPATI",
    "BHAVAN", "SINGAPORE", "PATNA", "HIGH", "COURT", "MAHANT", "AVAIDYANATH",
    "AZHAGUMUTHU", "KONE", "GURAJADA", "VENKATA", "APPARAO", "OFFICERS", "TRAINING",
    "ACADEMY", "CHENNAI", "TIMES", "COUNCIL", "CHURCHES", "VIGILANCE", "COMMISSION",
    "PEDIATRICS", "CENTRAL", "BUREAU", "INVESTIGATION", "MALAYALA", "MANORAMA",
    "GOVIND", "BALLABH", "PANT", "HOSPITAL", "SHIVRAM", "HARI", "RAJGURU", "BHAKRA",
    "DAM", "SHRINE", "BASILICA", "VELANKANNI", "VALANKANNI", "MUMBAI", "GPO", "AGRA",
    "HPO", "NALWA", "NAGALAND", "JAGJIT", "BAHADUR", "BABU", "BANARSI", "DAS",
    "SWAMI", "VIVEKANANDA", "PARA", "SPECIAL", "FORCES", "FOREIGN", "TRADE", "SATHYA",
    "SAI", "BABA", "CHARKHA", "BARDOLI", "TURBAN", "MITHILA", "PUNERI", "HARYANVI",
    "GUJARATI", "RAJASTHANI", "MYSORE", "PETA", "KARAKUL", "CAP", "DASTAR", "SHIMLA",
    "GAIETY", "THEATRE", "COMPLEX", "SHANKARA", "GANDHARVA", "KUMAR", "PATTAMMAL",
    "SLOVENIA", "BETI", "BACHAO", "PADHAO", "ZOOLOGICAL", "SURVEY", "CHILDRENS",
    "CHILDREN", "DAY", "DIAMOND", "JUBILEE", "CBI", "PURSUIT", "EXCELLENCE",
    "PLATINUM", "GAUHATI", "DURGA", "PRASAD", "CHAUDHARY", "RAMGOPAL", "MAHESHWARI",
    "SHYAMA", "CHARAN", "SHUKLA", "MOTILAL", "NEHRU", "NARAYANA", "SHIVARATRI",
    "SHIVAYOGI", "KADADI", "EMPLOYEES", "CORPORATION", "INSURANCE", "PROTECTION",
    "CONSUMER", "ACT", "CENTENARY", "AVIATION", "CIVIL", "AIRBORNE", "WARNING",
    "CONTROL", "SYSTEM", "INTERNATIONAL", "CENTRE", "FESTIVAL", "LIGHTS", "DIWALI",
    "DEEPAVALI", "ISRAEL", "JOINT", "ISSUE", "SHEKHAWATI", "PAINTING", "WARLI",
    "DARGAH", "SHARIF", "AJMER", "URS", "INDO", "TIBETAN", "BORDER", "POLICE",
    "FORCE", "PURAN", "CHANDRA", "GUPTA", "GODIJI", "TEMPLE", "THANJAVUR", "TELUGU",
    "COLLEGE", "ALLEPPEY", "LIGHTHOUSE", "MAHABALIPURAM", "ARMED", "MEDICAL", "PUNE",
    "ALAGAPPA", "CHETTIAR", "MARAIMALAI", "ADIGAL", "SAMRAT", "ASHOKA", "KOTTAYAM",
    "SEMINARY", "SWACHH", "BHARAT", "BURMAN", "MANOHAR", "BHAI", "PATEL", "BIMAL",
    "ROY", "RITWIK", "GHATAK", "BUDDHA", "VASWANI", "DADA", "BIRENDER", "SINGH",
    "RAO", "MOHAN", "RAJA", "RAM", "UTTAR", "PRADESH", "MANN", "BAAT", "MILLETS"
})

DICT_WORDS -= {
    "DALLE", "DELLE", "SIDS", "SID", "SAT", "ATS", "PELLE", "DALE", "HIRCI", "UGH",
    "TS", "HIV", "TCIT", "GMGIDRUI", "SHARI", "VIONI", "NBA", "NAI", "IKF", "EDDA",
    "RIG", "TEIGR", "GIRHIGTH", "EIG", "STANA", "HEINE", "RH", "YA", "LAO"
}

GLUE_3 = {"FOR", "AND", "THE", "GPO", "HPO", "SAI", "DAS", "RAO", "RAM", "ACT", "CAP", "DAM", "CBI", "BUS", "DAL"}

def _is_garbled_script(word):
    up = word.upper()
    if len(up) <= 2 or up in DICT_WORDS:
        return False
    if re.search(r"[AEIOU]{4,}|[^AEIOUY]{4,}|^[HRG]{2,}|Q[BCDFGHJKLMNPQRSTVWXYZ]", up):
        return True
    if not re.search(r"[AEIOUY]", up):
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
        for j in range(max(0, i - 18), i):
            w = low[j:i]
            up = w.upper()
            if up in DICT_WORDS and (len(w) >= 4 or up in GLUE_3):
                cost = 1.0 / (len(w) ** 1.6)
            else:
                cost = len(w) * 5.0
            if dp[j] + cost < dp[i]:
                dp[i] = dp[j] + cost
                parent[i] = j
    res, idx = [], n
    while idx > 0:
        prev = parent[idx]
        res.append(low[prev:idx])
        idx = prev
    return res[::-1]

def _dynamic_normalize_phrase(raw_text, upper_context=""):
    t = re.sub(r"\bUGHTS\b|\bUCHTS\b", "LIGHTS", raw_text.replace('"', " ").replace("-", " "), flags=re.I)
    t = re.sub(r"([a-z])([A-Z])", r"\1 \2", t)
    t = re.sub(r"(\d)([A-Za-z])", r"\1 \2", t)
    t = re.sub(r"([A-Za-z])(\d)", r"\1 \2", t)

    # Preserve model/issue years attached to vehicle/event titles (e.g., FORD 1938, AUSTIN 1926)
    yr_suffix = ""
    m_yr = re.search(r"\b(19[0-9]\d|20[0-2]\d)\b", t)
    if m_yr and re.search(r"[A-Za-z]{3,}", t):
        yr_suffix = f" {m_yr.group(1)}"

    raw_tokens = []
    for tok in re.findall(r"[A-Za-z']+", t):
        core = tok.strip("'")
        if not core:
            continue
        if re.match(r"^[A-Z]{0,6}(?:INDIA|NDIA|INDLA|TNDIA|INOIA|DDIA|INDA)$", core.upper()):
            continue
        if len(core) >= 9 and core.upper() not in DICT_WORDS:
            parts = [p for p in _split_joined_words(core) if len(p) >= 2]
            dict_parts = sum(1 for p in parts if p.upper() in DICT_WORDS)
            avg_len = (sum(len(p) for p in parts) / len(parts)) if parts else 0
            # Only accept split if >=2 dictionary words were found AND (len > 14 or every chunk is a dictionary word)
            if dict_parts >= 2 and avg_len >= 3.8 and (len(core) > 14 or dict_parts == len(parts)):
                raw_tokens.extend(parts)
            else:
                raw_tokens.append(tok)
        else:
            raw_tokens.append(tok)

    clean_tokens = []
    for tok in raw_tokens:
        core = tok.strip("'")
        up = core.upper()
        if up in {"INDIA", "NDIA", "INDLA", "INDIG", "TNDIA", "INOIA", "DDIA", "INDA", "INDIO"}:
            continue
        if up == "BHARAT" and "SWACHH" not in [x.strip("'").upper() for x in raw_tokens]:
            continue
        if up == "STATE" and "INSURANCE" not in upper_context:
            continue
        if up in METADATA_NOISE or _is_garbled_script(up):
            continue
        if len(up) >= 6 and up not in DICT_WORDS and DICT_LIST_5PLUS:
            match = process.extractOne(up, DICT_LIST_5PLUS, scorer=fuzz.ratio)
            if match and match[1] >= 86 and abs(len(match[0]) - len(up)) <= 1:
                up = match[0]
        if len(up) >= 2:
            clean_tokens.append(up.title() + ("'" if tok.endswith("'") else ""))

    valid_anchors = [i for i, tk in enumerate(clean_tokens) if tk.strip("'").upper() in DICT_WORDS and (len(tk.strip("'")) >= 4 or tk.strip("'").upper() in GLUE_3)]
    if valid_anchors and valid_anchors[0] > 0:
        clean_tokens = clean_tokens[valid_anchors[0]:]

    while len(clean_tokens) >= 3 and clean_tokens[-1].strip("'").upper() not in DICT_WORDS and len(clean_tokens[-1].strip("'")) <= 6:
        clean_tokens.pop()

    res = " ".join(clean_tokens)
    if res and yr_suffix and yr_suffix.strip() not in res:
        res = res + yr_suffix
    return res

def _extract_neural_lines(bgr_img, min_conf=0.50):
    try:
        result, _ = _OCR_ENGINE(bgr_img)
    except Exception:
        return []
    return [(str(x[1]).strip(), float(x[2])) for x in (result or []) if float(x[2]) >= min_conf and len(str(x[1]).strip()) >= 1]

def _enhance_strip(bgr_crop, scale=1.6):
    if scale == 1.0:
        return bgr_crop
    h, w = bgr_crop.shape[:2]
    up = cv2.resize(bgr_crop, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_CUBIC)
    lab = cv2.cvtColor(up, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    l = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8)).apply(l)
    return cv2.cvtColor(cv2.merge((l, a, b)), cv2.COLOR_LAB2BGR)

def _find_best_upright_crop(bgr_img):
    lines_0 = _extract_neural_lines(bgr_img, min_conf=0.45)
    up_0 = " ".join(t.upper() for t, _ in lines_0)
    hits_0 = sum(1 for tk in re.findall(r"[A-Z]{3,}", up_0) if tk in DICT_WORDS)
    has_country_or_year_0 = bool(re.search(r"(?:INDIA|BHARAT|POSTAGE|PAISE|\b19[4-9]\d\b|\b20[0-1]\d\b|\b202[0-7]\b)", up_0))
    if hits_0 >= 2 or (hits_0 >= 1 and has_country_or_year_0) or (has_country_or_year_0 and len(lines_0) >= 3):
        return bgr_img, lines_0, lines_0

    rotations = [
        (bgr_img, lines_0),
        (cv2.rotate(bgr_img, cv2.ROTATE_90_CLOCKWISE), None),
        (cv2.rotate(bgr_img, cv2.ROTATE_90_COUNTERCLOCKWISE), None),
    ]
    best_score = -1.0
    best_img = bgr_img
    best_lines = lines_0

    for rot_img, pre_lines in rotations:
        lines = pre_lines if pre_lines is not None else _extract_neural_lines(rot_img, min_conf=0.45)
        joined_up = " ".join(t.upper() for t, _ in lines)
        tokens = re.findall(r"[A-Z]{3,}", joined_up)
        dict_hits = sum(1 for tk in tokens if tk in DICT_WORDS)
        country_bonus = 25.0 if any(c in joined_up for c in ("INDIA", "BHARAT", "POSTAGE", "PAISE")) else 0.0
        score = (dict_hits * 20.0) + country_bonus + sum(c for _, c in lines)
        if score > best_score:
            best_score = score
            best_img = rot_img
            best_lines = lines

    merged_lines = best_lines if best_img is bgr_img else (best_lines + lines_0)
    return best_img, merged_lines, lines_0

def analyze_stamp_ocr(bgr_img, fallback_country="", fallback_value=0.0, scan_mode="stamp_page"):
    if scan_mode == "fdc_page":
        upright_orig = bgr_img
        lines = _extract_neural_lines(_enhance_strip(bgr_img, 1.4), 0.50)
        lines_0 = lines
    else:
        upright_orig, lines, lines_0 = _find_best_upright_crop(bgr_img)

    uh, uw = upright_orig.shape[:2]
    if scan_mode != "fdc_page" and uh > 60 and uw > 60:
        combined_band = np.vstack([upright_orig[:int(uh * 0.30), :], upright_orig[int(uh * 0.70):uh, :]])
        lines = lines + _extract_neural_lines(_enhance_strip(combined_band, 1.7), 0.45)

    raw_texts = [t for t, _ in lines]
    joined = re.sub(r"(\d)([A-Za-z])", r"\1 \2", "\n".join(raw_texts))
    joined = re.sub(r"([A-Za-z])(\d)", r"\1 \2", joined)
    upper_full = re.sub(r"[^A-Z0-9₹./\-\n ]+", " ", joined.upper())

    det_country = fallback_country.strip() if fallback_country and fallback_country.strip() else "Unknown"
    if det_country == "Unknown":
        for kw, cname in COUNTRIES.items():
            if kw in upper_full:
                det_country = cname
                break
    if det_country == "Unknown":
        for t in raw_texts:
            alpha = re.sub(r"[^A-Z]", "", t.upper())
            if len(alpha) >= 5:
                m = process.extractOne(alpha, list(COUNTRIES.keys()), scorer=fuzz.ratio)
                if m and m[1] >= 88:
                    det_country = COUNTRIES[m[0]]
                    break

    denom_txt = re.sub(r"\b\d{2,3}\s*(?:YEARS?|BIRTH|ANNIVERSARY)\b", "", upper_full)
    denom_txt = re.sub(r"\b(?:19\d{2}|200[1-9]|20[1-2]\d)\b", "", denom_txt)
    num_norm = re.sub(r"(?<=\d)[OQ](?=\d)", "0", denom_txt)
    num_norm = re.sub(r"(?<=\d)[OQ]\b", "0", num_norm)
    num_norm = re.sub(r"\bS(?=00\b)", "5", num_norm)
    num_norm = re.sub(r"(?<=\d)[IL](?=\d)", "1", num_norm)
    if "YEAR" in upper_full:
        num_norm = re.sub(r"\b(50|100|150)\b", "", num_norm)

    det_val = float(fallback_value) if fallback_value and float(fallback_value) > 0 else 0.0
    dec_match = re.search(r"(?:₹|RS\.?)\s*(\d+)(?:[.,](\d{1,2}))?", num_norm)
    paise_int = re.search(r"\b(100\s*00|75\s*00|50\s*00|25\s*00|20\s*00|15\s*00|10\s*00|5\s*00|4\s*00|3\s*00|2\s*00|1\s*00|50|25|20|15)\b", num_norm)
    small_int = re.search(r"\b([2-9]|[1-4]\d)\b", num_norm)

    if det_val == 0.0:
        if "ONE RUPEE" in num_norm:
            det_val = 1.0
        elif dec_match:
            det_val = float(f"{dec_match.group(1)}.{dec_match.group(2) or '00'}")
        elif paise_int:
            det_val = round(int(re.sub(r"\s+", "", paise_int.group(1))) / 100.0, 2)
        elif small_int and int(small_int.group(1)) in {2, 3, 4, 5, 10, 15, 20, 25, 50}:
            v = int(small_int.group(1))
            det_val = round(v / 100.0, 2) if v in {15, 20, 25, 50} else float(v)

    if det_val == 0.0 and uh > 60 and uw > 60:
        corners = np.vstack([
            upright_orig[:int(uh * 0.32), int(uw * 0.58):uw],
            upright_orig[int(uh * 0.68):uh, int(uw * 0.58):uw],
        ])
        c_txt = " ".join(t.upper() for t, _ in _extract_neural_lines(_enhance_strip(corners, 2.2), 0.35))
        c_norm = re.sub(r"(?<=\d)[OQ]", "0", c_txt)
        c_paise = re.search(r"\b(100\s*00|75\s*00|50\s*00|25\s*00|20\s*00|15\s*00|10\s*00|5\s*00|4\s*00|3\s*00|2\s*00|1\s*00|50|25|20|15)\b", c_norm)
        if c_paise:
            det_val = round(int(re.sub(r"\s+", "", c_paise.group(1))) / 100.0, 2)

    denom_str = f"₹{det_val:g}" if det_val > 0 else ""

    if det_country == "Unknown" and (paise_int or det_val > 0 or "₹" in upper_full or "POSTAG" in upper_full or "BENGALURU" in upper_full):
        det_country = "India"

    yr_source = re.sub(r"\b20\s*(?:0|D|U|TH)+\s*TEST\b", "200TH TEST", upper_full + " " + " ".join(t.upper() for t, _ in lines_0))
    yr_norm = re.sub(r"(?<=\d)[OQ](?=\d)", "0", yr_source)
    yr_norm = re.sub(r"(?<=\d)[IL](?=\d)", "1", yr_norm)
    date_match = re.search(r"\b(\d{2})[./-](\d{2})[./-](19[4-9]\d|20[0-1]\d|202[0-7])\b", yr_norm)
    postmark_date = f"{date_match.group(3)}-{date_match.group(2)}-{date_match.group(1)}" if date_match else None
    all_years = [int(y) for y in re.findall(r"(?<!\d)(19[4-9]\d|20[0-1]\d|202[0-7])(?!\d)", yr_norm)]

    if not date_match and uw > 60 and uh > 60:
        left_cw = cv2.rotate(upright_orig[:, :int(uw * 0.25)], cv2.ROTATE_90_CLOCKWISE)
        left_ccw = cv2.rotate(upright_orig[:, :int(uw * 0.25)], cv2.ROTATE_90_COUNTERCLOCKWISE)
        right_ccw = cv2.rotate(upright_orig[:, int(uw * 0.72):uw], cv2.ROTATE_90_COUNTERCLOCKWISE)
        right_cw = cv2.rotate(upright_orig[:, int(uw * 0.72):uw], cv2.ROTATE_90_CLOCKWISE)
        mw = min(left_cw.shape[1], left_ccw.shape[1], right_ccw.shape[1], right_cw.shape[1])
        all_sides = np.vstack([left_cw[:, :mw], left_ccw[:, :mw], right_ccw[:, :mw], right_cw[:, :mw]])
        side_txt = " ".join(t.upper() for t, _ in _extract_neural_lines(_enhance_strip(all_sides, 2.0), 0.35))
        side_norm = re.sub(r"(?<=\d)[OQ](?=\d)", "0", side_txt)
        side_norm = re.sub(r"(?<=\d)[IL](?=\d)", "1", side_norm)
        all_years.extend([int(y) for y in re.findall(r"(?<!\d)(19[4-9]\d|20[0-1]\d|202[0-7])(?!\d)", side_norm)])

    issue_year = int(date_match.group(3)) if date_match else (max(all_years) if all_years else None)

    detected_item_type = "First Day Cover (FDC)" if ("FIRST DAY COVER" in upper_full or scan_mode == "fdc_page") else None
    postmark_office = "Bengaluru 560 001" if ("BENGALURU" in upper_full or "560 001" in upper_full or "560001" in upper_full) else None
    detected_cancel = (("Cancelled with First Day Postmark" if (date_match or postmark_office or paise_int) else "Blank / No Stamp Attached") if detected_item_type else None)

    candidates = []
    seen_phrases = []
    for raw_t, conf in lines:
        p0 = _dynamic_normalize_phrase(raw_t, upper_full)
        alpha_0 = sum(c.isalpha() for c in p0)
        w0 = p0.split()
        h0 = sum(1 for w in w0 if w.strip("'").upper() in DICT_WORDS)
        if p0 and conf >= 0.45 and (alpha_0 >= 5 or (alpha_0 >= 3 and h0 >= 1)):
            if len(w0) == 1 and h0 == 0 and len(w0[0]) <= 6:
                continue
            if p0 not in seen_phrases:
                seen_phrases.append(p0)

    for raw_t, conf in sorted(lines, key=lambda x: x[1], reverse=True):
        phrase = _dynamic_normalize_phrase(raw_t, upper_full)
        alpha_len = sum(c.isalpha() for c in phrase)
        words = phrase.split()
        dict_hits = sum(1 for w in words if w.strip("'").upper() in DICT_WORDS)
        if conf >= 0.45 and (alpha_len >= 5 or (alpha_len >= 3 and dict_hits >= 1)):
            if len(words) == 1 and dict_hits == 0 and len(words[0]) <= 6:
                continue
            tagline_penalty = -35 if phrase.lower().startswith("in pursuit") else 0
            score = (dict_hits * 25) + alpha_len + (conf * 10) + tagline_penalty
            candidates.append((score, phrase[:80]))

    p0_hits = sum(1 for w in seen_phrases[0].split() if w.strip("'").upper() in DICT_WORDS) if seen_phrases else 0
    p1_hits = sum(1 for w in seen_phrases[1].split() if w.strip("'").upper() in DICT_WORDS) if len(seen_phrases) >= 2 else 0
    if len(seen_phrases) >= 2 and p0_hits >= 2 and p1_hits >= 2 and fuzz.partial_ratio(seen_phrases[0].upper(), seen_phrases[1].upper()) < 55:
        merged = " ".join(seen_phrases[:2])
        m_hits = sum(1 for w in merged.split() if w.strip("'").upper() in DICT_WORDS)
        candidates.append(((m_hits * 25) + sum(c.isalpha() for c in merged) + 8, merged[:80]))

    if candidates:
        candidates.sort(key=lambda x: x[0], reverse=True)
        ocr_title = candidates[0][1]
    else:
        prefix = "First Day Cover" if detected_item_type else "Commemorative Stamp"
        base = f"{det_country} {prefix}" if det_country != "Unknown" else prefix
        ocr_title = f"{base} ({denom_str})" if denom_str else base

    ocr_title = re.sub(r"\bValankanni\b", "Velankanni", ocr_title, flags=re.I)
    ocr_title = re.sub(r"\b(Dargah|Sharif)\s+Amer\b", r"\1 Ajmer", ocr_title, flags=re.I)
    ocr_title = re.sub(r"\bSurveyor\b|\bSurveyof\b", "Survey Of", ocr_title, flags=re.I)
    ocr_title = re.sub(r"\bOpal\s+Maheshwari\b", "Ramgopal Maheshwari", ocr_title, flags=re.I)
    ocr_title = re.sub(r"'S\b", "'s", ocr_title)
    ocr_title = re.sub(r"^(?:Drrm|Dirm|Dr\s*Rm)\b", "Dr. RM.", ocr_title, flags=re.I)
    ocr_title = re.sub(r"\bPt\s+([A-Za-z])", lambda m: f"Pt. {m.group(1).upper()}", ocr_title)
    ocr_title = re.sub(r"\bDr\s+([A-Za-z])", lambda m: f"Dr. {m.group(1).upper()}", ocr_title)

    return {
        "country": det_country, "value": det_val, "denom": denom_str,
        "year": issue_year, "title": ocr_title, "item_type": detected_item_type,
        "cancel_status": detected_cancel, "postmark_date": postmark_date,
        "postmark_office": postmark_office,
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
