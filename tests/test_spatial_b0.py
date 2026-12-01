"""Tests for the spatial interpolation benchmark B0 (scripts/spatial/b0_benchmark.py)."""
import json
import math
import subprocess
import unittest
from pathlib import Path

import pandas as pd

from scripts.spatial import b0_benchmark as b0

ROOT = Path(__file__).resolve().parents[1]


def rows(*items):
    return pd.DataFrame([dict(station=s, observation_date=d, aggregation=a, ec_mS_m=v,
                              observation_time_local=t) for s, d, a, v, t in items])


class ValueTests(unittest.TestCase):
    def test_two_peaks_needs_both_and_takes_max(self):
        ec = rows(("A", "2026-01-01", "tidal_peak_am", 100.0, "07:00"),
                  ("A", "2026-01-02", "tidal_peak_am", 100.0, "07:00"),
                  ("A", "2026-01-02", "tidal_peak_pm", 300.0, "19:00"),
                  ("A", "2026-01-02", "tidal_peak_pm", 250.0, "05:00"))
        v = b0.station_values(ec, "daily_max_2peaks")
        self.assertNotIn(("2026-01-01", "A"), v)
        self.assertEqual(v[("2026-01-02", "A")], (300.0, True))  # multi-valued day flagged

    def test_types_not_mixed(self):
        ec = rows(("A", "2026-01-01", "at_07h", 999.0, "07:00"),
                  ("A", "2026-01-01", "tidal_peak_am", 100.0, "07:00"),
                  ("A", "2026-01-01", "tidal_peak_pm", 120.0, "19:00"),
                  ("B", "2026-01-01", "at_07h", 50.0, "07:00"),
                  ("B", "2026-01-01", "max_to_morning", 5000.0, ""))
        self.assertEqual(b0.station_values(ec, "daily_max_2peaks"), {("2026-01-01", "A"): (120.0, False)})
        self.assertEqual(b0.station_values(ec, "at_07h"),
                         {("2026-01-01", "A"): (999.0, False), ("2026-01-01", "B"): (50.0, False)})


def chain(**pos):
    """Stations on one straight channel; network distance = |x_a - x_b|; component 0 unless named '*_far'."""
    comp = {s: (1 if s.endswith("far") else 0) for s in pos}

    def dist(a, b):
        return abs(pos[a] - pos[b]) if comp[a] == comp[b] else math.inf
    return dist, comp


class ClassifyTests(unittest.TestCase):
    def setUp(self):
        self.dist, self.comp = chain(A=0.0, S=2.0, B=8.0, C=12.0, X_far=1.0)

    def test_interior_picks_tightest_pair(self):
        cat, pair = b0.classify("S", ["A", "B", "C"], self.dist, self.comp, tol_km=0.1)
        self.assertEqual((cat, pair), ("INTERIOR", ("A", "B")))

    def test_one_sided_one_anchor_none_cross(self):
        self.assertEqual(b0.classify("S", ["B", "C"], self.dist, self.comp, 0.1)[0], "ONE_SIDED")
        self.assertEqual(b0.classify("S", ["B"], self.dist, self.comp, 0.1)[0], "ONE_ANCHOR")
        self.assertEqual(b0.classify("S", [], self.dist, self.comp, 0.1)[0], "NO_ANCHOR")
        self.assertEqual(b0.classify("S", ["X_far"], self.dist, self.comp, 0.1)[0], "CROSS_ROUTE_ONLY")
        self.assertEqual(b0.classify("S", ["B", "X_far"], self.dist, self.comp, 0.1)[0], "ONE_ANCHOR")


class PredictTests(unittest.TestCase):
    def setUp(self):
        self.dist, self.comp = chain(A=0.0, S=2.0, B=8.0, X_far=1.0)
        self.values = {"A": 100.0, "B": 300.0, "X_far": 900.0}
        self.euclid = lambda a, b: {("S", "A"): 2.0, ("S", "B"): 6.0, ("S", "X_far"): 1.0}[(a, b)]

    def test_linear_along_river(self):
        p = b0.predict("LIN_NET", "S", ["A", "B"], self.values, self.dist, self.euclid, self.comp, ("A", "B"))
        self.assertAlmostEqual(p, 100.0 + 200.0 * 2.0 / 8.0)
        self.assertIsNone(b0.predict("LIN_NET", "S", ["A", "B"], self.values, self.dist, self.euclid, self.comp, None))

    def test_nn_and_idw(self):
        args = (["A", "B", "X_far"], self.values, self.dist, self.euclid, self.comp, ("A", "B"))
        self.assertEqual(b0.predict("NN_NET", "S", *args), 100.0)  # X_far is off-network for S
        w = [1 / 4, 1 / 36]
        self.assertAlmostEqual(b0.predict("IDW_NET", "S", *args), (100 * w[0] + 300 * w[1]) / sum(w))
        we = [1 / 4, 1 / 36, 1.0]
        self.assertAlmostEqual(b0.predict("IDW_EUC", "S", *args), (100 * we[0] + 300 * we[1] + 900) / sum(we))

    def test_idw_zero_distance_returns_anchor(self):
        euclid = lambda a, b: 0.0 if b == "A" else 5.0  # noqa: E731
        self.assertEqual(b0.predict("IDW_EUC", "S", ["A", "B"], self.values, self.dist, euclid, self.comp, None), 100.0)


class CaseTests(unittest.TestCase):
    def _cases(self, s_value):
        dist, comp = chain(A=0.0, S=2.0, B=8.0)
        values = {("d1", "A"): (100.0, False), ("d1", "S"): (s_value, False), ("d1", "B"): (300.0, False)}
        euclid = lambda a, b: abs({"A": 0.0, "S": 2.0, "B": 8.0}[a] - {"A": 0.0, "S": 2.0, "B": 8.0}[b])  # noqa: E731
        return b0.build_cases("daily_max_2peaks", values, ["A", "S", "B"], dist, euclid, comp, tol_km=0.1)

    def test_hidden_station_never_used(self):
        low, high = self._cases(10.0), self._cases(5000.0)
        s_low = [c for c in low if c["station"] == "S"][0]
        s_high = [c for c in high if c["station"] == "S"][0]
        self.assertNotIn("S", s_low["anchors"])
        for m in b0.NETWORK_METHODS:
            self.assertEqual(s_low[f"pred_{m}"], s_high[f"pred_{m}"])
        self.assertEqual(s_low["observed"], 10.0)

    def test_density_keeps_cases_fixed(self):
        dist, comp = chain(A=0.0, S=2.0, B=8.0, C=12.0, D=20.0)
        pos = {"A": 0.0, "S": 2.0, "B": 8.0, "C": 12.0, "D": 20.0}
        values = {("d1", k): (float(10 * i), False) for i, k in enumerate(pos)}
        euclid = lambda a, b: abs(pos[a] - pos[b])  # noqa: E731
        cases = b0.build_cases("daily_max_2peaks", values, list(pos), dist, euclid, comp, tol_km=0.1)
        dens = b0.density(cases, values, dist, euclid, comp, tol_km=0.1)
        base = {c["case_id"] for c in cases if c["category"] == "INTERIOR"
                and len(c["anchors"]) >= b0.DENSITY_MIN_ANCHORS}
        self.assertTrue(base)
        for m, grp in dens.groupby("m_anchors"):
            self.assertEqual(set(grp.case_id), base, m)
        self.assertEqual(sorted(dens.m_anchors.unique()), list(range(1, b0.DENSITY_MIN_ANCHORS + 1)))


class MetricTests(unittest.TestCase):
    def test_metrics(self):
        df = pd.DataFrame(dict(observed=[100.0, 700.0, 200.0], pred=[110.0, 600.0, None]))
        m = b0.metrics(df.observed, df.pred, n_cases=4)
        self.assertEqual(m["n_pred"], 2)
        self.assertAlmostEqual(m["coverage"], 0.5)
        self.assertAlmostEqual(m["mae"], 55.0)
        self.assertAlmostEqual(m["bias"], -45.0)
        self.assertAlmostEqual(m["rmse"], math.sqrt((100 + 10000) / 2))
        self.assertEqual((m["n_obs_ge_625"], m["miss_ge_625"]), (1, 1))


class ProtocolTests(unittest.TestCase):
    def test_protocol_committed_before_run(self):
        path = ROOT / "outputs/spatial/spatial_b0_20261201/protocol.json"
        run = ROOT / "outputs/spatial/spatial_b0_20261201/run_manifest.json"
        if not run.exists():
            self.skipTest("benchmark not run yet")
        # --follow --diff-filter=A: the commit that first added the protocol, across the 02/12/2026 folder move.
        log = subprocess.run(["git", "log", "--follow", "--diff-filter=A", "--format=%cI", "--", str(path.relative_to(ROOT))],
                             cwd=ROOT, capture_output=True, text=True).stdout.strip().splitlines()[-1:]
        log = log[0] if log else ""
        self.assertTrue(log, "protocol.json not committed")
        manifest = json.loads(run.read_text(encoding="utf-8"))
        self.assertLess(log, manifest["started_at_local"])
        blob = subprocess.run(["git", "show", f"HEAD:{path.relative_to(ROOT).as_posix()}"], cwd=ROOT,
                              capture_output=True).stdout
        import hashlib
        self.assertEqual(hashlib.sha256(blob).hexdigest(), manifest["protocol_sha256"])


if __name__ == "__main__":
    unittest.main()
