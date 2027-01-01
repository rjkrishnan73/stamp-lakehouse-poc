import glob
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "../src")))

from stamp_crop import decode_mobile_image, detect_and_crop_items, compute_phash
from stamp_ocr import analyze_stamp_ocr, apply_page_context

FIXTURES_DIR = os.path.join(os.path.dirname(__file__), "fixtures")

def hamming_distance(hex1: str, hex2: str) -> int:
    return bin(int(hex1, 16) ^ int(hex2, 16)).count("1")

def _process_single_page(path: str):
    fname = os.path.basename(path)
    with open(path, "rb") as f:
        bgr_img = decode_mobile_image(f.read())
    assert bgr_img is not None, f"Failed to decode image: {fname}"
    crops = detect_and_crop_items(bgr_img, scan_mode="stamp_page")
    raw_records = []
    for crop_img, coords in crops:
        ocr = analyze_stamp_ocr(crop_img)
        if ocr["country"] == "Unknown" and ocr["value"] == 0.0 and ocr["title"] == "Commemorative Stamp":
            continue
        raw_records.append({
            "page": fname,
            "coords": coords,
            "phash": compute_phash(crop_img),
            "img": crop_img,
            **ocr,
        })
    enriched = apply_page_context(raw_records)
    print(f"  [Test Setup] {fname}: {len(enriched)} valid stamps cropped", flush=True)
    return fname, enriched

class TestMultiPageStampPipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.page_files = sorted(
            glob.glob(os.path.join(FIXTURES_DIR, "*.jpg"))
            + glob.glob(os.path.join(FIXTURES_DIR, "*.jpeg"))
            + glob.glob(os.path.join(FIXTURES_DIR, "*.png"))
        )
        assert len(cls.page_files) > 0, f"No test images found in {FIXTURES_DIR}"
        cls.pages_data = dict(_process_single_page(p) for p in cls.page_files)

    def test_01_each_page_crops_valid_stamps(self):
        for fname, stamps in self.pages_data.items():
            with self.subTest(page=fname):
                self.assertGreaterEqual(len(stamps), 4, f"{fname}: too few stamps detected ({len(stamps)})")
                self.assertLessEqual(len(stamps), 35, f"{fname}: possible over-splitting ({len(stamps)})")

    def test_02_no_unknown_countries_on_known_pages(self):
        for fname, stamps in self.pages_data.items():
            with self.subTest(page=fname):
                unknowns = [s for s in stamps if s["country"] == "Unknown"]
                self.assertEqual(len(unknowns), 0, f"{fname} had Unknown country crops: {unknowns}")

    def test_03_reference_page_regression(self):
        if "page_33adc62155.jpg" not in self.pages_data:
            self.skipTest("Reference page_33adc62155.jpg not in fixtures")
        stamps = self.pages_data["page_33adc62155.jpg"]
        self.assertGreaterEqual(len(stamps), 20)
        titles = " | ".join(s["title"] for s in stamps)
        self.assertIn("Buddha", titles)
        self.assertIn("Maraimalai Adigal", titles)

    def test_04_duplicate_rescan_stability_across_pages(self):
        for fname, stamps in self.pages_data.items():
            with self.subTest(page=fname):
                sample_img = stamps[0]["img"]
                h, w = sample_img.shape[:2]
                trimmed = sample_img[int(h * 0.02):int(h * 0.98), int(w * 0.02):int(w * 0.98)]
                dist = hamming_distance(stamps[0]["phash"], compute_phash(trimmed))
                self.assertLessEqual(dist, 10, f"{fname}: CLIP SimHash drift {dist} > 10 bits")

if __name__ == "__main__":
    unittest.main(verbosity=2)
