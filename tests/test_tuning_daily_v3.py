import sys
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.tuning import tune_daily_v3 as tv


def pairs_frame():
    days = pd.date_range("2025-02-01", "2025-04-30", freq="D")
    rows = []
    for h in (1, 7):
        for d in days:
            rows.append({"station": "A", "h": h, "issue_date": (d - pd.Timedelta(days=h)).strftime("%Y-%m-%d"),
                         "target_date": d.strftime("%Y-%m-%d"), "actual": 100.0, "ec_last_published": 90.0})
    return pd.DataFrame(rows)


def cfg(config_id, family="ridge", group="F1_LIVE", max_depth=0, mae=100.0, miss=0, se=1.0, scope="station",
        target="LEVEL", alpha=1.0, leaf=0, mf=0.0):
    return {"config_id": config_id, "family": family, "group": group, "live": group.endswith("_LIVE"),
            "max_depth": max_depth, "scope": scope, "target": target, "alpha": alpha,
            "min_samples_leaf": leaf, "max_features": mf, "mae": mae, "miss_ge_625": miss, "mae_se": se}


class TuningTests(unittest.TestCase):
    def test_no_future_in_train(self):
        pairs = pairs_frame()
        for origin in tv.make_origins(pd.Timestamp("2025-02-01"), pd.Timestamp("2025-04-30")):
            for h in (1, 7):
                part = pairs[pairs.h.eq(h)]
                train, valid = tv.fold_masks(part, origin)
                self.assertTrue((pd.to_datetime(part[train].target_date) < origin).all())
                self.assertTrue((pd.to_datetime(part[valid].issue_date) >= origin).all())

    def test_delta_roundtrip(self):
        x = np.array([[1.0], [2.0], [3.0]])
        last = np.array([100.0, 200.0, 300.0])
        level = last + np.array([5.0, -10.0, 20.0])
        level_model = tv.fit_model({"family": "ridge", "alpha": 1e-9}, x, level - last)
        direct = tv.predict(level_model, x, last, "DELTA")
        self.assertTrue(np.allclose(direct, last + level_model.predict(x)))

    def test_selection_rule(self):
        persistence = {"mae": 100.0, "miss_ge_625": 5}
        # tie within 1 SE: simpler (ridge F1) beats rf F2 with slightly lower MAE
        rows = [cfg("rf", family="random_forest", group="F2_LIVE", max_depth=5, mae=80.0, se=3.0, leaf=3, mf=1.0),
                cfg("ridge", mae=82.0)]
        self.assertEqual(tv.select(pd.DataFrame(rows), persistence)["config_id"], "ridge")
        # more misses than persistence is excluded
        rows = [cfg("bad", mae=50.0, miss=6), cfg("ok", mae=90.0, miss=5)]
        self.assertEqual(tv.select(pd.DataFrame(rows), persistence)["config_id"], "ok")
        # less than 5% better than persistence -> persistence
        rows = [cfg("small", mae=96.0)]
        self.assertEqual(tv.select(pd.DataFrame(rows), persistence)["config_id"], "persistence")

    def test_live_only_selected(self):
        persistence = {"mae": 100.0, "miss_ge_625": 5}
        rows = [cfg("hindcast", group="F3", mae=10.0), cfg("live", group="F3_LIVE", mae=60.0)]
        self.assertEqual(tv.select(pd.DataFrame(rows), persistence)["config_id"], "live")
        rows = [cfg("hindcast", group="F3", mae=10.0)]
        self.assertEqual(tv.select(pd.DataFrame(rows), persistence)["config_id"], "persistence")

    def test_insufficient_data(self):
        self.assertEqual(tv.sufficiency(99), "INSUFFICIENT_DATA")
        self.assertEqual(tv.sufficiency(100), "TUNED")


if __name__ == "__main__":
    unittest.main()
