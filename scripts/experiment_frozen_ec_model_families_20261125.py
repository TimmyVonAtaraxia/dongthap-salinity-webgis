"""Alternative model families for My Tho frozen-EC outages, matched to data shape.

EC is heavily right-skewed (skew ~5.4, 34/463 months >= 100 mS/m) and the high
months are a dry-season low-flow regime. Families tested:
  * Tweedie / Gamma GLM-style boosting (log link) for skewed positive targets
  * Hurdle: classifier P(EC>=60) x regime regressors
  * Analog years: k nearest past dry seasons by Kratie flow anomaly (physical analog)
  * Ridge on log EC with inverse/log discharge (exponential decay of EC with flow)
  * Quantile RF median (robust central forecast)
Same frozen protocol and windows as experiment_frozen_ec_tuning_20261125.py.
Writes only to outputs/frozen_ec_families_20261125/.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor, RandomForestClassifier, RandomForestRegressor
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

OUTPUT = ROOT / "outputs/frozen_ec_families_20261125"
WH = FEATURES + HYDRO
PHYS = ["month_sin", "month_cos", "log_q_t2", "log_q3_t2", "log_q_ratio_t2",
        "tc_stage3_t2", "q_deficit_dry", "inv_q_dry", "dry"]


def rf_ref():
    return make_pipeline(SimpleImputer(strategy="median"), RandomForestRegressor(
        n_estimators=300, max_depth=8, min_samples_leaf=3, random_state=42, n_jobs=-1))


def tweedie(power):
    return make_pipeline(SimpleImputer(strategy="median"), HistGradientBoostingRegressor(
        loss="gamma" if power == 2 else "poisson", max_iter=200, learning_rate=0.05,
        max_leaf_nodes=8, min_samples_leaf=15, l2_regularization=1.0, random_state=42))


def hurdle(known, future, cols, cut=60.0):
    y = known[TARGET].to_numpy()
    hi = y >= cut
    clf = make_pipeline(SimpleImputer(strategy="median"), RandomForestClassifier(
        n_estimators=300, max_depth=6, min_samples_leaf=3, class_weight="balanced",
        random_state=42, n_jobs=-1)).fit(known[cols], hi)
    p = clf.predict_proba(future[cols])[:, 1]
    lo_m = make_pipeline(SimpleImputer(strategy="median"), RandomForestRegressor(
        n_estimators=300, max_depth=6, min_samples_leaf=5, random_state=42, n_jobs=-1)
    ).fit(known.loc[~hi, cols], y[~hi])
    hi_m = make_pipeline(SimpleImputer(strategy="median"), RandomForestRegressor(
        n_estimators=300, max_depth=4, min_samples_leaf=3, random_state=42, n_jobs=-1)
    ).fit(known.loc[hi, cols], np.log(y[hi]))
    return (1 - p) * lo_m.predict(future[cols]) + p * np.exp(hi_m.predict(future[cols]))


def ridge_log(known, future, cols):
    m = make_pipeline(SimpleImputer(strategy="median"), StandardScaler(),
                      RidgeCV(alphas=np.logspace(-2, 3, 20)))
    y = np.log(known[TARGET].to_numpy())
    m.fit(known[cols], y)
    smear = np.mean(np.exp(y - m.predict(known[cols])))
    return np.exp(m.predict(future[cols])) * smear


def analog(known, future, k=5):
    """Same calendar month in the k past years with closest Kratie q3 anomaly."""
    out = []
    for row in future.itertuples():
        same = known[known.month_start.dt.month == row.month_start.month].dropna(subset=["log_q_ratio_t2"])
        if same.empty or not np.isfinite(row.log_q_ratio_t2):
            out.append(np.nan)
            continue
        d = (same.log_q_ratio_t2 - row.log_q_ratio_t2).abs() + 0.5 * (same.log_q3_t2 - row.log_q3_t2).abs()
        near = same.loc[d.nsmallest(k).index, TARGET]
        out.append(float(np.median(near)))
    return np.array(out)


def quantile_rf_median(known, future, cols):
    m = rf_ref().fit(known[cols], known[TARGET])
    forest = m.steps[-1][1]
    imp = m.steps[0][1]
    trees = np.stack([t.predict(imp.transform(future[cols])) for t in forest.estimators_])
    return np.median(trees, axis=0)


def run():
    frame = add_features(data_matrix(5))
    rows = []
    for wname, (start, end) in {**INNER, **EXPERIMENTS}.items():
        known = freeze_training(frame, start, 5).dropna(subset=["kratie_q_t2", "kratie_q3_t2"])
        future = frame[frame.month_start.between(start, end)].copy()
        assert known.month_start.max() < future.month_start.min()
        clim = recent_climatology(known, future.month_start)
        r = pd.DataFrame({"window": wname, "kind": "inner" if wname in INNER else "reported",
                          "target_month": future.month_start.to_numpy(), "actual": future[TARGET].to_numpy()})
        r["RF_main"] = rf_ref().fit(known[WH], known[TARGET]).predict(future[WH])
        r["Persistence"] = float(known[TARGET].iloc[-1])
        r["Gamma_HGB"] = tweedie(2).fit(known[PHYS], known[TARGET]).predict(future[PHYS])
        r["Poisson_HGB"] = tweedie(1).fit(known[PHYS], known[TARGET]).predict(future[PHYS])
        r["Hurdle_RF"] = hurdle(known, future, WH)
        r["Hurdle_RF_phys"] = hurdle(known, future, PHYS)
        r["Ridge_logEC_phys"] = ridge_log(known, future, PHYS)
        r["Analog_k5"] = analog(known, future, 5)
        r["Analog_k3"] = analog(known, future, 3)
        r["QRF_median"] = quantile_rf_median(known, future, WH)
        r["Ens_RF_Hurdle_Analog"] = r[["RF_main", "Hurdle_RF", "Analog_k5"]].mean(axis=1)
        r["Ens_RF_Ridge"] = 0.5 * r.RF_main + 0.5 * r.Ridge_logEC_phys
        r["Ens_RF_Clim_dry_wet"] = np.where(future.dry.to_numpy() == 1, r.RF_main, 0.5 * r.RF_main + 0.5 * clim)
        rows.append(r)
        print(wname, len(known), flush=True)
    p = pd.concat(rows, ignore_index=True)
    models = [c for c in p.columns if c not in ("window", "kind", "target_month", "actual")]
    rec = [dict(window=w, kind=g.kind.iloc[0], model=m, **score(g.actual.to_numpy(), g[m].fillna(g.RF_main).to_numpy()))
           for w, g in p.groupby("window") for m in models]
    met = pd.DataFrame(rec)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    p.to_csv(OUTPUT / "predictions.csv", index=False)
    met.to_csv(OUTPUT / "metrics.csv", index=False)
    return met


if __name__ == "__main__":
    met = run()
    for kind in ("inner", "reported"):
        t = met[met.kind == kind].pivot_table(index="model", columns="window", values=["mae", "rmse"]).round(2)
        print(kind); print(t.to_string())
        print(met[met.kind == kind].groupby("model")[["missed_high_100", "false_alerts_100"]].sum().to_string())
