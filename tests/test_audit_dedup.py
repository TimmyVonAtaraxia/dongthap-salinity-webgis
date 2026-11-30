import sys
import unittest
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.audit import dedup_audit


def row(time, agg="tidal_peak_am"):
    return pd.Series({"aggregation": agg, "observation_time_local": time})


class DedupTests(unittest.TestCase):
    def test_different_clock_time_is_non_equivalent(self):
        self.assertEqual(dedup_audit.classify(row("03:10"), row("04:50")), "NON_EQUIVALENT_MERGE")

    def test_same_time_is_equivalent(self):
        self.assertEqual(dedup_audit.classify(row(float("nan")), row(float("nan"))), "EQUIVALENT")

    def test_missing_kept(self):
        self.assertEqual(dedup_audit.classify(row("03:10"), None), "KEPT_ROW_NOT_FOUND")


if __name__ == "__main__":
    unittest.main()
