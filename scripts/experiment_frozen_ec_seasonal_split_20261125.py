"""Train separate dry-season and wet-season models for My Tho frozen-EC outages.

Each season model is fitted only on that season's frozen training months and
predicts only that season's target months. Variants differ in season definition,
features, estimator and target transform. Selection uses only inner windows
(pre-2019); reported windows are scored for transparency.
Same frozen protocol as experiment_frozen_ec_tuning_20261125.py.
Writes only to outputs/frozen_ec_seasonal_split_20261125/.
"""
from __future__ import annotations

import sys
from itertools import product
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import ExtraTreesRegressor, RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.linear_model import RidgeCV
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.domain.multivariate_ec import FEATURES  # noqa: E402
from scripts.evaluate_frozen_ec_gap import EXPERIMENTS, freeze_training  # noqa: E402
from scripts.experiment_frozen_ec_tuning_20261125 import (  # noqa: E402
    HYDRO, INNER, TARGET, add_features, recent_climatology, score)
from tools.feature_building import data_matrix  # noqa: E402

OUTPUT = ROOT / "outputs/frozen_ec_seasonal_split_20261125"
WH = FEATURES + HYDRO
SEASONS = {
    "dry_DecMay": [12, 1, 2, 3, 4, 5],
    "dry_JanMay": [1, 2, 3, 4, 5],
    "dry_FebMay": [2, 3, 4, 5],
}
DRY_FEATURES = {
    "WH": WH,
    "hydro_cal": ["month_sin", "month_cos"] + HYDRO,
    "hydro_log": ["month_sin", "month_cos", "log_q_t2", "log_q3_t2", "log_q_ratio_t2",
                  "tc_stage_t2", "tc_stage3_t2", "q_deficit_dry", "rainfall_mm"],
}
DRY_MODELS = ("rf_ref", "rf_leaf5_d6", "et_leaf3", "rf_log")
WET_MODELS = ("rf_ref", "rf_leaf8_d5", "clim_recent", "ridge_log", "rf_clim_half")


def rf(depth=8, leaf=3):
    return RandomForestRegressor(n_estimators=300, max_depth=depth, min_samples_leaf=leaf,
                                 random_state=42, n_jobs=-1)


def fit_predict(kind, known, future, cols):
    y = known[TARGET].to_numpy()
    if kind == "clim_recent":
        return recent_climatology(known, future.month_start)
    if kind == "ridge_log":
        m = make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                          RidgeCV(alphas=np.logspace(-2, 3, 20))).fit(known[cols], np.log(y))
        smear = np.mean(np.exp(np.log(y) - m.predict(known[cols])))
        return np.exp(m.predict(future[cols])) * smear
    if kind == "rf_clim_half":
        return 0.5 * fit_predict("rf_ref", known, future, cols) + 0.5 * recent_climatology(known, future.month_start)
    est = {"rf_ref": lambda: rf(), "rf_leaf5_d6": lambda: rf(6, 5), "rf_leaf8_d5": lambda: rf(5, 8),
           "et_leaf3": lambda: ExtraTreesRegressor(n_estimators=300, max_depth=8, min_samples_leaf=3,
                                                   random_state=42, n_jobs=-1),
           "rf_log": lambda: rf()}[kind]()
    m = make_pipeline(SimpleImputer(strategy="median"), est)
    if kind == "rf_log":
        m.fit(known[cols], np.log1p(y))
        smear = np.mean(np.exp(np.log1p(y) - m.predict(known[cols])))
        return np.expm1(m.predict(future[cols])) * smear
    return m.fit(known[cols], y).predict(future[cols])


def run():
    frame = add_features(data_matrix(5))
    out = []
    for wname, (start, end) in {**INNER, **EXPERIMENTS}.items():
        known = freeze_training(frame, start, 5).dropna(subset=["kratie_q_t2", "kratie_q3_t2"])
        future = frame[frame.month_start.between(start, end)].copy()
        assert known.month_start.max() < future.month_start.min()
        r = pd.DataFrame({"window": wname, "kind": "inner" if wname in INNER else "reported",
                          "target_month": future.month_start.to_numpy(), "actual": future[TARGET].to_numpy()})
        r["RF_main"] = fit_predict("rf_ref", known, future, WH)
        r["Persistence"] = float(known[TARGET].iloc[-1])
        cache = {}
        for season, months in SEASONS.items():
            kd = known[known.month_start.dt.month.isin(months)]
            kw = known[~known.month_start.dt.month.isin(months)]
            fd = future.month_start.dt.month.isin(months).to_numpy()
            for fs, dm in product(DRY_FEATURES, DRY_MODELS):
                cache[(season, "dry", fs, dm)] = fit_predict(dm, kd, future[fd], DRY_FEATURES[fs])
            for wm in WET_MODELS:
                cache[(season, "wet", wm)] = fit_predict(wm, kw, future[~fd], WH)
            for fs, dm, wm in product(DRY_FEATURES, DRY_MODELS, WET_MODELS):
                pred = np.empty(len(future))
                pred[fd] = cache[(season, "dry", fs, dm)]
                pred[~fd] = cache[(season, "wet", wm)]
                r[f"{season}|dry:{fs}:{dm}|wet:{wm}"] = np.clip(pred, 0, None)
        out.append(r.copy())
        print(wname, len(known), flush=True)
    p = pd.concat(out, ignore_index=True)
    models = [c for c in p.columns if c not in ("window", "kind", "target_month", "actual")]
    met = pd.DataFrame([dict(window=w, kind=g.kind.iloc[0], model=m, **score(g.actual.to_numpy(), g[m].to_numpy()))
                        for w, g in p.groupby("window") for m in models])
    inner = met[met.kind == "inner"].merge(met[(met.kind == "inner") & (met.model == "RF_main")][["window", "mae", "rmse"]],
                                           on="window", suffixes=("", "_ref"))
    inner["rel"] = (inner.mae / inner.mae_ref + inner.rmse / inner.rmse_ref) / 2
    sel = inner.groupby("model").agg(inner_rel=("rel", "mean"), inner_worst=("rel", "max"),
                                     inner_missed=("missed_high_100", "sum")).reset_index()
    ref_missed = int(sel.loc[sel.model == "RF_main", "inner_missed"].iloc[0])
    ok = sel[(sel.inner_worst <= 1.10) & (sel.inner_missed <= ref_missed)].sort_values("inner_rel")
    OUTPUT.mkdir(parents=True, exist_ok=True)
    p.to_csv(OUTPUT / "predictions.csv", index=False)
    met.to_csv(OUTPUT / "metrics.csv", index=False)
    sel.sort_values("inner_rel").to_csv(OUTPUT / "inner_selection.csv", index=False)
    return met, ok


if __name__ == "__main__":
    met, ok = run()
    rep = met[met.kind == "reported"].pivot_table(index="model", columns="window", values=["mae", "rmse"])
    rep.columns = [f"{a}_{b[4:]}" for a, b in rep.columns]
    miss = met[met.kind == "reported"].groupby("model").missed_high_100.sum().rename("rep_missed")
    table = ok.set_index("model").join(rep).join(miss)
    pd.set_option("display.width", 250)
    print("selected (inner rule):", ok.model.iloc[0] if len(ok) else None)
    print(table.head(15).round(2).to_string())
    print(rep.join(miss).loc[["RF_main", "Persistence"]].round(2).to_string())
