"""Two-pass transcription and rendering contract for image-only pages."""
import csv
import hashlib
import json
import shutil
import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.open_items.render_pdf_pages import PAGE_SPECS, render_pages, available_renderer
from scripts.open_items.ocr_bulletins import compare_passes, export_agreed_cells, _normalize


class OcrContractTests(unittest.TestCase):
    def test_forecast_peak_day_and_distance_preserved(self):
        row = {"file": "19054.pdf", "page": "1", "row": "3", "column": "Smax dự báo",
               "raw_cell": "24.6", "station_name": "Vàm Kênh",
               "period_or_date": "2024-03-11/2024-03-20", "kind": "forecast",
               "peak_date": "2024-03-11", "distance_to_mouth_km": "02"}
        result = _normalize(row, ["observation_time", "distance_to_mouth_km", "period_start", "period_end"])
        self.assertEqual(result["observation_time"], "2024-03-11")
        self.assertEqual(result["distance_to_mouth_km"], "02")
        self.assertEqual(result["period_end"], "2024-03-20")

    @unittest.skipUnless(importlib.util.find_spec("fitz") or importlib.util.find_spec("pypdfium2") or shutil.which("pdftoppm"),
                         "No PDF renderer installed (PyMuPDF, pypdfium2, pdftoppm)")
    def test_render_page_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            paths = render_pages(Path(tmp))
            self.assertEqual(len(paths), 6)
            self.assertEqual({p.name for p in paths}, {
                "22905_p2.png", "22905_p4.png", "22844_p2.png", "22844_p4.png",
                "19054_p1.png", "19054_p2.png",
            })
            self.assertTrue(all(p.stat().st_size > 0 for p in paths))

    def test_committed_page_hashes(self):
        folder = Path(__file__).resolve().parents[1] / "data/raw/observations/nchmf_ocr_20261129"
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        pages = {item["file"]: item["sha256"] for item in manifest["files"] if item["file"].startswith("pages/")}
        self.assertEqual(set(pages), {f"pages/{stem}_p{page}.png" for stem, page in PAGE_SPECS})
        for name, expected in pages.items():
            self.assertEqual(hashlib.sha256((folder / name).read_bytes()).hexdigest(), expected)

    def test_renderer_is_reported(self):
        self.assertIn(available_renderer(), {"PyMuPDF", "pypdfium2", "pdftoppm", None})

    def test_pass_agreement(self):
        first = [{"file": "x.pdf", "page": "2", "row": "1", "column": "Smax", "raw_cell": "4,2",
                  "station_name": "Vàm Kênh", "period_or_date": "2020-03-01", "kind": "observed"}]
        second = [dict(first[0], raw_cell="4,3")]
        agreed, disagreements = compare_passes(first, second)
        self.assertEqual(agreed, [])
        self.assertEqual(len(disagreements), 1)

    def test_only_agreed_cells_exported(self):
        first = [{"file": "x.pdf", "page": "2", "row": "1", "column": "Smax", "raw_cell": "4,2",
                  "station_name": "Vàm Kênh", "period_or_date": "2020-03-01", "kind": "observed"}]
        second = [dict(first[0], raw_cell="4,3")]
        with tempfile.TemporaryDirectory() as tmp:
            export_agreed_cells(first, second, Path(tmp))
            with (Path(tmp) / "observed_salinity.csv").open(encoding="utf-8-sig", newline="") as stream:
                self.assertEqual(len(list(csv.DictReader(stream))), 0)
            with (Path(tmp) / "disagreements.csv").open(encoding="utf-8-sig", newline="") as stream:
                self.assertEqual(len(list(csv.DictReader(stream))), 1)


if __name__ == "__main__":
    unittest.main()
