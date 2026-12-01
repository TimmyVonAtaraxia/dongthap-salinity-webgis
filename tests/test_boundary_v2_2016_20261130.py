"""2016 dry-season boundary check uses deduplicated reported maxima."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.evaluation import check_boundary_v2_2016_20261130 as check


class Boundary2016Tests(unittest.TestCase):
    def test_pairs_deduplicate_and_keep_cua_dai_separate(self):
        pairs, separate = check.build_pairs()
        self.assertEqual(len(pairs), 4)
        self.assertEqual(set(pairs.station), {"VAM_KENH", "VAM_GIONG"})
        self.assertEqual(len(pairs[pairs.station.eq("VAM_KENH")]), 3)
        self.assertEqual(len(separate), 2)
        self.assertTrue(separate.station.eq("BINH_DAI").all())

    def test_all_methods_on_same_pairs(self):
        pairs, _ = check.build_pairs()
        predictions, metrics = check.evaluate(pairs)
        self.assertEqual(len(predictions), 4)
        self.assertEqual(set(metrics.method), set(check.METHODS))
        self.assertEqual(len(metrics), 8)
        self.assertTrue(metrics.n.gt(0).all())
        self.assertTrue(metrics.cap_hits.ge(0).all())


if __name__ == "__main__":
    unittest.main()
