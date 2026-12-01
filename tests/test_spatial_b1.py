"""Tests for Spatial Benchmark B1 (scripts/spatial/b1.py)."""
import math
import unittest

import pandas as pd

from scripts.spatial import b1

POS = {"R1": {"A": 0.0, "S": 5.0, "B": 25.0, "C": 40.0}, "R2": {"C": 41.0, "D": 50.0}}


def euclid(a, b):
    return 1.0


class ConfusionTests(unittest.TestCase):
    def test_confusion_and_rates(self):
        obs = [700, 700, 100, 100, 800]
        pred = [650, 500, 700, 50, None]
        m = b1.metrics_b1(obs, pred, 5)
        self.assertEqual((m["tp_625"], m["fn_625"], m["fp_625"], m["tn_625"]), (1, 1, 1, 1))
        self.assertAlmostEqual(m["recall_ge_625"], 0.5)
        self.assertAlmostEqual(m["false_alarm_rate_pofd_ge_625"], 0.5)
        self.assertAlmostEqual(m["false_alarm_ratio_ge_625"], 0.5)
        self.assertEqual(m["n_pred"], 4)
        self.assertAlmostEqual(m["mae"], (50 + 200 + 600 + 50) / 4)


class SpacingTests(unittest.TestCase):
    def test_linear_needs_bracket_within_limit(self):
        vals = {"A": 100.0, "B": 600.0, "C": 50.0}
        cat, br = b1.classify_limited("S", ["A", "B", "C"], POS, None)
        self.assertEqual(cat, "INTERIOR_ROUTE")
        self.assertAlmostEqual(b1.predict_limited("LIN_ROUTE", "S", ["A", "B", "C"], vals, POS, euclid, br, None), 200.0)
        cat20, br20 = b1.classify_limited("S", ["A", "B", "C"], POS, 20.0)
        self.assertEqual(cat20, "INSUFFICIENT_SPATIAL_SUPPORT")
        self.assertIsNone(b1.predict_limited("LIN_ROUTE", "S", ["A", "B", "C"], vals, POS, euclid, br20, 20.0))
        self.assertEqual(b1.classify_limited("S", ["A", "B", "C"], POS, 30.0)[0], "INTERIOR_ROUTE")

    def test_nn_and_idw_use_only_anchors_within_limit(self):
        vals = {"A": 100.0, "B": 600.0, "C": 50.0}
        self.assertEqual(b1.predict_limited("NN_ROUTE", "S", ["B", "C"], vals, POS, euclid, None, 10.0), None)
        self.assertEqual(b1.predict_limited("IDW_ROUTE", "S", ["A", "B"], vals, POS, euclid, None, 10.0), 100.0)
        self.assertEqual(b1.predict_limited("IDW_EUC", "S", ["A", "B"], vals, POS, euclid, None, 10.0), 350.0)


class ValueTests(unittest.TestCase):
    def test_scope_filters_source_and_aggregation(self):
        ec = pd.DataFrame([
            dict(station="X", observation_date="2025-03-01", aggregation="tidal_peak_am", ec_mS_m=10.0, source_id="bul"),
            dict(station="X", observation_date="2025-03-01", aggregation="tidal_peak_pm", ec_mS_m=30.0, source_id="bul"),
            dict(station="X", observation_date="2025-03-01", aggregation="tidal_peak_pm", ec_mS_m=99.0, source_id="other"),
            dict(station="X", observation_date="2025-03-02", aggregation="tidal_peak_am", ec_mS_m=5.0, source_id="bul")])
        scope = {"X": ({"bul"}, {"tidal_peak_am", "tidal_peak_pm", "at_07h"})}
        v = b1.legacy_values(ec, scope, "daily_max_2peaks")
        self.assertEqual(v, {("2025-03-01", "X"): (30.0, False)})

    def test_corrected_uses_complete_first_published_only(self):
        d = pd.DataFrame([
            dict(station="X", date="2025-03-01", status="COMPLETE", ec_max_first_published=40.0, flags=""),
            dict(station="X", date="2025-03-02", status="UNDETERMINED", ec_max_first_published=None, flags="U"),
            dict(station="Y", date="2025-03-01", status="COMPLETE", ec_max_first_published=1.0, flags="")])
        self.assertEqual(b1.corrected_values(d, {"X"}), {("2025-03-01", "X"): (40.0, False)})


class CoverageTests(unittest.TestCase):
    def test_supported_length(self):
        self.assertAlmostEqual(b1.supported_length([0.0, 5.0, 25.0, 40.0], None), 40.0)
        self.assertAlmostEqual(b1.supported_length([0.0, 5.0, 25.0, 40.0], 15.0), 20.0)
        self.assertAlmostEqual(b1.supported_length([0.0, 5.0, 25.0, 40.0], 10.0), 5.0)
        self.assertAlmostEqual(b1.supported_length([3.0], 10.0), 0.0)

    def test_shift_positions(self):
        p = b1.shift_positions(POS, "C", 0.5)
        self.assertAlmostEqual(p["R1"]["C"], 40.5)
        self.assertAlmostEqual(p["R2"]["C"], 41.5)
        self.assertAlmostEqual(POS["R1"]["C"], 40.0)

    def test_physical_anchor_count_counts_shared_station_once(self):
        self.assertEqual(b1.physical_count(["C", "A"]), 2)


class BlockTests(unittest.TestCase):
    def test_block_signs(self):
        df = pd.DataFrame(dict(route=["R"] * 4, date=["2025-03-03", "2025-03-04", "2025-03-11", "2025-03-12"],
                               diff=[-1.0, -2.0, 3.0, 1.0]))
        r = b1.block_signs(df)
        self.assertEqual((r["blocks"], r["blocks_below"], r["blocks_above"]), (2, 1, 1))


if __name__ == "__main__":
    unittest.main()
