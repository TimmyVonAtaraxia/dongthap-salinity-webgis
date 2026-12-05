"""One RF trained on all months; wet-season forecasts blended with recent climatology.

prediction = RF                                   in dry months
prediction = (1 - w) * RF + w * climatology       in wet months

RF is the serving configuration (WH features, 300 trees, depth 8, leaf 3, seed 42),
fitted once per frozen window. Climatology = monthly median EC of the last 8 years
before the freeze (falls back to the full frozen record). Primary variant fixed in
advance: dry = Dec-May, w = 0.5. Other w and season definitions are a sensitivity
check only. Same frozen protocol as experiment_frozen_ec_tuning_20261125.py.
Writes only to outputs/frozen_ec_wet_blend_20261125/.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.pipeline import make_pipeline

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.domain.multivariate_ec import FEATURES  # noqa: E402
from scripts.evaluate_frozen_ec_gap import EXPERIMENTS, freeze_training  # noqa: E402
from scripts.experiment_frozen_ec_tuning_20261125 import (  # noqa: E402
    HYDRO, INNER, TARGET, add_features, recent_climatology, score)
from tools.feature_building import data_matrix  # noqa: E402

OUTPUT = ROOT / "outputs/frozen_ec_wet_blend_20261125"
WH = FEATURES + HYDRO
PRIMARY = ("dry_DecMay", 0.5)
SEASONS = {"dry_DecMay": [12, 1, 2, 3, 4, 5], "dry_JanMay": [1, 2, 3, 4, 5],
           "dry_NovMay": [11, 12, 1, 2, 3, 4, 5]}
WEIGHTS = (0.25, 0.5, 0.75, 1.0)


def run():
    frame = add_features(data_matrix(5))
    parts = []
    for wname, (start, end) in {**INNER, **EXPERIMENTS}.items():
        known = freeze_training(frame, start, 5).dropna(subset=["kratie_q_t2", "kratie_q3_t2"])
        future = frame[frame.month_start.between(start, end)].copy()
        if known.month_start.max() >= future.month_start.min():
            raise ValueError("Frozen training overlaps window")
        rf = make_pipeline(SimpleImputer(strategy="median"), RandomForestRegressor(
            n_estimators=300, max_depth=8, min_samples_leaf=3, random_state=42, n_jobs=-1))
        rf_pred = rf.fit(known[WH], known[TARGET]).predict(future[WH])
        clim = recent_climatology(known, future.month_start)
        cols = {"window": wname, "kind": "inner" if wname in INNER else "reported",
                "target_month": future.month_start.to_numpy(), "actual": future[TARGET].to_numpy(),
                "RF_main": rf_pred, "Climatology8y": clim,
                "Persistence": np.full(len(future), float(known[TARGET].iloc[-1]))}
        month = future.month_start.dt.month.to_numpy()
        for season, dry_months in SEASONS.items():
            wet = ~np.isin(month, dry_months)
            for w in WEIGHTS:
                cols[f"{season}|w{w}"] = np.where(wet, (1 - w) * rf_pred + w * clim, rf_pred)
        parts.append(pd.DataFrame(cols))
    pred = pd.concat(parts, ignore_index=True)
    models = [c for c in pred.columns if c not in ("window", "kind", "target_month", "actual")]
    metrics = pd.DataFrame([dict(window=w, kind=g.kind.iloc[0], model=m,
                                 **score(g.actual.to_numpy(), g[m].to_numpy()))
                            for w, g in pred.groupby("window") for m in models])
    OUTPUT.mkdir(parents=True, exist_ok=True)
    pred.to_csv(OUTPUT / "predictions.csv", index=False)
    metrics.to_csv(OUTPUT / "metrics.csv", index=False)
    return pred, metrics


if __name__ == "__main__":
    pred, metrics = run()
    primary = f"{PRIMARY[0]}|w{PRIMARY[1]}"
    pd.set_option("display.width", 220)
    for m in ("RF_main", primary, "Persistence", "Climatology8y"):
        print(m)
        print(metrics[metrics.model == m][["window", "mae", "rmse", "bias", "false_alerts_100",
                                           "missed_high_100"]].round(2).to_string(index=False))
    rel = metrics.merge(metrics[metrics.model == "RF_main"][["window", "mae", "rmse"]], on="window",
                        suffixes=("", "_rf"))
    rel["d_mae_pct"] = 100 * (rel.mae / rel.mae_rf - 1)
    rel["d_rmse_pct"] = 100 * (rel.rmse / rel.rmse_rf - 1)
    print("sensitivity (% change vs RF_main; negative = better)")
    print(rel[rel.model.str.contains(r"\|w")].pivot_table(index="model", columns="window",
          values=["d_mae_pct", "d_rmse_pct"]).round(1).to_string())
    print(metrics[metrics.model.str.contains(r"\|w") | (metrics.model == "RF_main")]
          .groupby(["model", "kind"])[["missed_high_100", "false_alerts_100"]].sum().unstack().to_string())
