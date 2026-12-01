"""Tests for B0-prime (route rule, log-linear) in scripts/spatial/b0prime.py."""
import hashlib
import json
import math
import subprocess
import unittest
from pathlib import Path

import numpy as np

from scripts.spatial import b0prime as bp
from scripts.spatial import routes as rt

ROOT = Path(__file__).resolve().parents[1]
POS = {"R1": {"A": 0.0, "S": 5.0, "B": 10.0, "C": 20.0, "T": 30.0},
       "R2": {"D": 2.0, "T": 31.0}}
EUC = {"S": {"A": 5.0, "B": 5.0, "C": 15.0, "D": 1.0, "X": 0.5}}


def euclid(a, b):
    return EUC[a][b]


class ClassifyTests(unittest.TestCase):
    def test_interior_on_route(self):
        self.assertEqual(bp.classify_route("S", ["A", "B", "C"], POS), ("INTERIOR_ROUTE", ("R1", "A", "B")))

    def test_other_categories(self):
        self.assertEqual(bp.classify_route("S", [], POS)[0], "NO_ANCHOR")
        self.assertEqual(bp.classify_route("X", ["A"], POS)[0], "OFF_ROUTE")
        self.assertEqual(bp.classify_route("S", ["D"], POS)[0], "NO_ROUTE_ANCHOR")
        self.assertEqual(bp.classify_route("S", ["B", "D"], POS)[0], "ONE_ROUTE_ANCHOR")
        self.assertEqual(bp.classify_route("S", ["B", "C"], POS)[0], "ONE_SIDED_ROUTE")

    def test_two_routes(self):
        pos = {"R1": {"S": 5.0, "B": 10.0}, "R2": {"S": 6.0, "A2": 1.0, "B2": 9.0}}
        self.assertEqual(bp.classify_route("S", ["B", "A2", "B2"], pos), ("INTERIOR_ROUTE", ("R2", "A2", "B2")))


class PredictTests(unittest.TestCase):
    def setUp(self):
        self.vals = {"A": 100.0, "B": 1000.0, "C": 50.0, "D": 7.0, "X": 9999.0}

    def test_linear_and_loglinear(self):
        br = ("R1", "A", "B")
        self.assertAlmostEqual(bp.predict_route("LIN_ROUTE", "S", ["A", "B"], self.vals, POS, euclid, br), 550.0)
        expect = math.expm1((math.log1p(100.0) + math.log1p(1000.0)) / 2)
        self.assertAlmostEqual(bp.predict_route("LOGLIN_ROUTE", "S", ["A", "B"], self.vals, POS, euclid, br), expect)
        self.assertIsNone(bp.predict_route("LIN_ROUTE", "S", ["A", "B"], self.vals, POS, euclid, None))

    def test_loglinear_zero_and_negative(self):
        self.assertAlmostEqual(rt.loglin(0.0, 0.0, 0.0, 10.0, 5.0), 0.0)
        self.assertAlmostEqual(rt.loglin(0.0, 99.0, 0.0, 10.0, 10.0), 99.0)
        with self.assertRaises(ValueError):
            rt.loglin(-1.0, 10.0, 0.0, 10.0, 5.0)

    def test_nn_and_idw_use_route_distance_only(self):
        args = (["A", "C", "D", "X"], self.vals, POS, euclid, None)
        self.assertEqual(bp.predict_route("NN_ROUTE", "S", *args), 100.0)  # D and X are off S's route
        w = [1 / 25, 1 / 225]
        self.assertAlmostEqual(bp.predict_route("IDW_ROUTE", "S", *args), (100 * w[0] + 50 * w[1]) / sum(w))
        we = [1 / 25, 1 / 225, 1.0, 4.0]
        self.assertAlmostEqual(bp.predict_route("IDW_EUC", "S", *args),
                               (100 * we[0] + 50 * we[1] + 7 * we[2] + 9999 * we[3]) / sum(we))


class CaseTests(unittest.TestCase):
    def _cases(self, s_value, exclude=()):
        vals = {("d", "A"): (100.0, False), ("d", "S"): (s_value, False), ("d", "B"): (1000.0, False),
                ("d", "C"): (50.0, False)}
        e = {s: {t: abs(POS["R1"][s] - POS["R1"][t]) for t in "ASBC"} for s in "ASBC"}
        return bp.build_cases("daily_max_2peaks", vals, set("ASBC") - set(exclude), POS,
                              lambda a, b: e[a][b], b0_category=lambda c: "INTERIOR")

    def test_hidden_station_and_exclusion(self):
        low, high = self._cases(1.0), self._cases(5000.0)
        s_low = next(c for c in low if c["station"] == "S")
        s_high = next(c for c in high if c["station"] == "S")
        self.assertNotIn("S", s_low["anchors"])
        for m in bp.METHODS:
            self.assertEqual(s_low[f"pred_{m}"], s_high[f"pred_{m}"])
        clean = self._cases(1.0, exclude=("A",))
        self.assertTrue(all(c["station"] != "A" and "A" not in c["anchors"] for c in clean))

    def test_density_fixed_case_set(self):
        cases = self._cases(300.0)
        vals = {("d", "A"): (100.0, False), ("d", "S"): (300.0, False), ("d", "B"): (1000.0, False),
                ("d", "C"): (50.0, False)}
        e = lambda a, b: abs(POS["R1"][a] - POS["R1"][b])  # noqa: E731
        dens = bp.density(cases, vals, POS, e)
        base = {c["case_id"] for c in cases if c["category"] == "INTERIOR_ROUTE"
                and len(c["route_anchors"]) >= bp.DENSITY_MIN_ANCHORS}
        self.assertTrue(base)
        for _, grp in dens.groupby("m_anchors"):
            self.assertEqual(set(grp.case_id), base)


class MetricTests(unittest.TestCase):
    def test_recall_false_alarm(self):
        m = bp.metrics(np.array([700.0, 700.0, 100.0, 100.0]), np.array([650.0, 600.0, 640.0, 50.0]), 4)
        self.assertAlmostEqual(m["recall_ge_625"], 0.5)
        self.assertAlmostEqual(m["false_alarm_rate_ge_625"], 0.5)


class ProtocolTests(unittest.TestCase):
    def test_protocol_committed_before_run(self):
        folder = ROOT / "outputs/spatial/spatial_b0prime_20261201"
        run = folder / "run_manifest.json"
        if not run.exists():
            self.skipTest("not run yet")
        rel = "outputs/spatial/spatial_b0prime_20261201/protocol.json"
        # --follow --diff-filter=A: the commit that first added the protocol, across the 02/12/2026 folder move.
        when = subprocess.run(["git", "log", "--follow", "--diff-filter=A", "--format=%cI", "--", rel], cwd=ROOT,
                              capture_output=True, text=True).stdout.strip().splitlines()[-1:]
        when = when[0] if when else ""
        manifest = json.loads(run.read_text(encoding="utf-8"))
        self.assertTrue(when)
        self.assertLess(when, manifest["started_at_local"])
        blob = subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=ROOT, capture_output=True).stdout
        self.assertEqual(hashlib.sha256(blob).hexdigest(), manifest["protocol_sha256"])


if __name__ == "__main__":
    unittest.main()
