"""Contracts for registering the merged openItems datasets."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.audit import qa_enrichment_20261129 as qa
from scripts.processing import build_enrichment_metadata_20261129 as metadata


class OpenItemsRegistrationTests(unittest.TestCase):
    def test_new_sources_are_audited(self):
        for name in ("bulletins_2016_2020_20261129", "nchmf_ocr_20261129",
                     "riverbed_bathymetry_20261129", "../../docs/research/open_items/source_verification_unep_dhi"):
            self.assertIn(name, qa.DATASETS)

    def test_catalog_contains_new_sources(self):
        ids = set(metadata.catalog().dataset_id)
        self.assertTrue({"bulletins_2016_2020_20261129", "nchmf_ocr_20261129",
                         "riverbed_bathymetry_20261129", "source_verification_unep_dhi"} <= ids)

    def test_aliases_cover_open_items(self):
        aliases = metadata.open_items_aliases()
        lookup = dict(zip(aliases.source_station_id, aliases.canonical_station))
        self.assertEqual(lookup["VAM_KENH"], "VAM_KENH")
        self.assertEqual(lookup["BINH_DAI"], "BINH_DAI")
        self.assertEqual(lookup["VAM_GIONG"], "VAM_GIONG")


if __name__ == "__main__":
    unittest.main()
