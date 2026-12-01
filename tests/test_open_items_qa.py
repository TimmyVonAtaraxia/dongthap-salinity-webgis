"""Checksum checks for the new source manifests."""
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from scripts.open_items.qa_open_items import verify_manifest, verify_git_blob, verify_input_files, csv_summary


class OpenItemsQaTests(unittest.TestCase):
    def test_repeated_bulletin_maxima_counted_once_for_unique_observations(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "observed.csv"
            path.write_text("station_id,observation_time,value,quality_flag\nA,2016-02-28,31.5,x\nA,2016-02-28,31.5,x\n", encoding="utf-8")
            self.assertEqual(csv_summary(path)["unique_station_date_value"], 1)

    def test_input_pdf_hash_mismatch_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "input.pdf"
            source.write_bytes(b"source")
            manifest = {"input_files": [{"file": str(source), "bytes": 6,
                                         "sha256": hashlib.sha256(b"source").hexdigest()}]}
            self.assertEqual(verify_input_files(manifest), [])
            source.write_bytes(b"changed")
            self.assertTrue(verify_input_files(manifest))

    def test_relative_input_pdf_path_uses_manifest_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "source.pdf").write_bytes(b"pdf")
            manifest = {"input_files": [{"file": "source.pdf", "bytes": 3,
                                         "sha256": hashlib.sha256(b"pdf").hexdigest()}]}
            self.assertEqual(verify_input_files(manifest, directory=root), [])

    def test_committed_sources_match_manifest(self):
        root = Path(__file__).resolve().parents[1]
        for folder in (
            root / "data/raw/observations/bulletins_2016_2020_20261129",
            root / "docs/research/open_items/source_verification_unep_dhi",
        ):
            self.assertEqual(verify_git_blob(folder, revision="HEAD"), [])

    def test_manifest_detects_tampered_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "source.txt").write_text("original", encoding="utf-8")
            manifest = {"files": [{"file": "source.txt", "bytes": 8,
                                    "sha256": hashlib.sha256(b"original").hexdigest()}]}
            (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            self.assertEqual(verify_manifest(root)["errors"], [])
            (root / "source.txt").write_text("changed", encoding="utf-8")
            self.assertTrue(verify_manifest(root)["errors"])


if __name__ == "__main__":
    unittest.main()
