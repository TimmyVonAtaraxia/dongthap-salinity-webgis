"""Large-scale tuning of the My Tho frozen-EC model without peeking at the reported windows.

Protocol
--------
* Same frozen rule as FROZEN_EC_REMEDY_RESEARCH_V1: fit once at the first issue date,
  later EC goes only to the scorer, weather/hydrology use target t-2.
* Candidate selection uses ONLY inner pseudo-outages that end before the first
  reported window (2019-01). The three reported windows (2019-2021, 2021-2023,
  2022-2023) are scored afterwards for every candidate, for transparency, but the
  selected candidate is fixed before looking at them.
* Selection score = mean over inner windows of (MAE/MAE_ref + RMSE/RMSE_ref) / 2,
  where ref = current primary RF (WeatherHydrology, 300 trees, depth 8, leaf 3).
* Writes only to outputs/frozen_ec_tuning_20261125/. Does not touch the registry
  or any deployed artifact.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import ExtraTreesRegressor, HistGradientBoostingRegressor, RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.pipeline import make_pipeline

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.domain.multivariate_ec import FEATURES  # noqa: E402
from scripts.evaluate_frozen_ec_gap import EXPERIMENTS, freeze_training  # noqa: E402
from tools.feature_building import data_matrix  # noqa: E402

OUTPUT = ROOT / "outputs/frozen_ec_tuning_20261125"
TARGET = "conductivity_mS_per_m"
HYDRO = ["kratie_q_t2", "kratie_q3_t2", "kratie_q_ratio_t2", "tc_stage_t2", "tc_stage3_t2"]
INNER = {
    "inner_2007_2009": ("2007-01-01", "2009-12-01"),
    "inner_2010_2012": ("2010-01-01", "2012-12-01"),
    "inner_2013_2015": ("2013-01-01", "2015-12-01"),
    "inner_2016_2018": ("2016-01-01", "2018-12-01"),
}
DRY = [12, 1, 2, 3, 4, 5]


def add_features(frame):
    f = frame.copy()
    month = f.month_start.dt.month
    f["dry"] = month.isin(DRY).astype(float)
    f["log_q_t2"] = np.log(f.kratie_q_t2)
    f["log_q3_t2"] = np.log(f.kratie_q3_t2)
    f["log_q_ratio_t2"] = np.log(f.kratie_q_ratio_t2.clip(0.05, 5))
    f["q_deficit_dry"] = f.dry * (-f.log_q_ratio_t2).clip(lower=0)
    f["stage_dry"] = f.dry * f.tc_stage3_t2
    f["inv_q_dry"] = f.dry * 1e4 / f.kratie_q3_t2
    f["rain_dry"] = f.dry * f.rainfall_mm
    return f


FEATURE_SETS = {
    "WH": FEATURES + HYDRO,                                    # current primary
    "H_cal": ["month_sin", "month_cos"] + HYDRO,               # drop noisy weather
    "H_cal_rain": ["month_sin", "month_cos", "rainfall_mm"] + HYDRO,
    "H_eng": ["month_sin", "month_cos", "rainfall_mm", "log_q_t2", "log_q3_t2",
              "log_q_ratio_t2", "tc_stage_t2", "tc_stage3_t2", "q_deficit_dry", "inv_q_dry"],
    "H_eng_min": ["month_sin", "month_cos", "log_q3_t2", "log_q_ratio_t2",
                  "tc_stage3_t2", "q_deficit_dry"],
    "WH_eng": FEATURES + HYDRO + ["q_deficit_dry", "inv_q_dry", "stage_dry", "rain_dry"],
}


def rf(depth=8, leaf=3, feat=1.0, crit="squared_error", n=300):
    return RandomForestRegressor(n_estimators=n, max_depth=depth, min_samples_leaf=leaf,
                                 max_features=feat, criterion=crit, random_state=42, n_jobs=-1)


ESTIMATORS = {
    "rf_ref": lambda: rf(),
    "rf_leaf8": lambda: rf(leaf=8),
    "rf_d5_leaf5": lambda: rf(depth=5, leaf=5),
    "rf_d6_leaf5_mf05": lambda: rf(depth=6, leaf=5, feat=0.5),

    "et_d6_leaf5": lambda: ExtraTreesRegressor(n_estimators=300, max_depth=6, min_samples_leaf=5,
                                               random_state=42, n_jobs=-1),
    "hgb_abs": lambda: HistGradientBoostingRegressor(loss="absolute_error", max_iter=200,
        learning_rate=0.05, max_leaf_nodes=8, min_samples_leaf=15, l2_regularization=1.0, random_state=42),
}
TARGET_TRANSFORMS = ("raw", "log")
WEIGHTINGS = {"none": None, "recency10y": 10.0, "recency20y": 20.0}
SHRINK = (0.0, 0.3, 0.5)   # blend weight on recent monthly median climatology


def recency_weights(months, cutoff, half_life_years):
    if half_life_years is None:
        return None
    age = (cutoff - months).dt.days.to_numpy() / 365.25
    return 0.5 ** (age / half_life_years)


def recent_climatology(known, future_months, years=8):
    recent = known[known.month_start >= known.month_start.max() - pd.DateOffset(years=years)]
    table = recent.groupby(recent.month_start.dt.month)[TARGET].median()
    full = known.groupby(known.month_start.dt.month)[TARGET].median()
    return future_months.dt.month.map(table).fillna(future_months.dt.month.map(full)).to_numpy()


def fit_predict(known, future, columns, estimator, transform, weighting):
    model = make_pipeline(SimpleImputer(strategy="median"), ESTIMATORS[estimator]())
    y = known[TARGET].to_numpy()
    y_fit = np.log1p(y) if transform == "log" else y
    w = recency_weights(known.month_start, known.month_start.max(), WEIGHTINGS[weighting])
    step = model.steps[-1][0]
    kwargs = {} if w is None else {f"{step}__sample_weight": w}
    model.fit(known[columns], y_fit, **kwargs)
    pred = model.predict(future[columns])
    if transform == "log":
        resid = y_fit - model.predict(known[columns])
        pred = np.expm1(pred) * np.mean(np.exp(resid))  # Duan smearing
    return np.clip(pred, 0, None)


def score(actual, pred):
    err = pred - actual
    high = actual >= 100
    return dict(n=len(actual), mae=float(np.abs(err).mean()), rmse=float(np.sqrt((err ** 2).mean())),
                bias=float(err.mean()), false_alerts_100=int(((pred >= 100) & ~high).sum()),
                missed_high_100=int(((pred < 100) & high).sum()))


def candidate_grid():
    for fs in FEATURE_SETS:
        for est in ESTIMATORS:
            for tr in TARGET_TRANSFORMS:
                for wt in WEIGHTINGS:
                    yield fs, est, tr, wt


def run(output=OUTPUT, delay=5, quick=False):
    frame = add_features(data_matrix(delay))
    windows = {**INNER, **EXPERIMENTS}
    preds = []
    grid = list(candidate_grid())
    if quick:
        grid = grid[:6]
    for wname, (start, end) in windows.items():
        known = freeze_training(frame, start, delay)
        known = known.dropna(subset=["kratie_q_t2", "kratie_q3_t2"])
        future = frame[frame.month_start.between(start, end)].copy()
        if len(future) != len(pd.date_range(start, end, freq="MS")):
            raise ValueError(f"Incomplete window {wname}")
        if known.month_start.max() >= future.month_start.min():
            raise ValueError("Leak: training overlaps window")
        actual = future[TARGET].to_numpy()
        clim = recent_climatology(known, future.month_start)
        base = dict(window=wname, kind="inner" if wname in INNER else "reported",
                    frozen_through=known.month_start.max().date().isoformat(), n_train=len(known))
        rows = pd.DataFrame({"target_month": future.month_start.to_numpy(), "actual": actual})
        rows["Persistence"] = float(known[TARGET].iloc[-1])
        rows["RecentClim8y"] = clim
        rows["MonthlyClimatology"] = future.month_start.dt.month.map(
            known.groupby(known.month_start.dt.month)[TARGET].mean()).to_numpy()
        for fs, est, tr, wt in grid:
            raw = fit_predict(known, future, FEATURE_SETS[fs], est, tr, wt)
            for s in SHRINK:
                rows[f"{fs}|{est}|{tr}|{wt}|s{s}"] = (1 - s) * raw + s * clim
        for k, v in base.items():
            rows[k] = v
        preds.append(rows)
        print(wname, "train", len(known), "through", base["frozen_through"], flush=True)
    pred = pd.concat(preds, ignore_index=True)
    models = [c for c in pred.columns if "|" in c] + ["Persistence", "RecentClim8y", "MonthlyClimatology"]
    records = []
    for wname, g in pred.groupby("window"):
        for m in models:
            records.append(dict(window=wname, kind=g.kind.iloc[0], model=m, **score(g.actual.to_numpy(), g[m].to_numpy())))
    metrics = pd.DataFrame(records)
    ref = "WH|rf_ref|raw|none|s0.0"
    inner = metrics[metrics.kind == "inner"].merge(
        metrics[(metrics.kind == "inner") & (metrics.model == ref)][["window", "mae", "rmse"]],
        on="window", suffixes=("", "_ref"))
    inner["rel"] = (inner.mae / inner.mae_ref + inner.rmse / inner.rmse_ref) / 2
    selection = inner.groupby("model").agg(inner_rel=("rel", "mean"), inner_worst_rel=("rel", "max"),
                                           inner_mae=("mae", "mean"), inner_rmse=("rmse", "mean"),
                                           inner_missed=("missed_high_100", "sum"),
                                           inner_false=("false_alerts_100", "sum")).reset_index()
    # Rule fixed in advance: best mean relative score, must not be worse than ref in any inner window
    # by more than 10%, and must not miss more high-EC months than ref on the inner windows.
    ref_missed = int(selection.loc[selection.model == ref, "inner_missed"].iloc[0])
    eligible = selection[(selection.inner_worst_rel <= 1.10) & (selection.inner_missed <= ref_missed)]
    selected = eligible.sort_values("inner_rel").iloc[0].model
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    pred.to_csv(output / "predictions.csv", index=False)
    metrics.to_csv(output / "metrics.csv", index=False)
    selection.sort_values("inner_rel").to_csv(output / "inner_selection.csv", index=False)
    manifest = dict(
        protocol_id="FROZEN_EC_TUNING_INNER_SELECTION_V1", station="MYTHO", ec_delay_days=delay,
        inner_windows=INNER, reported_windows=EXPERIMENTS, reference_model=ref, selected_model=selected,
        selection_rule="min mean inner (MAE/MAE_ref+RMSE/RMSE_ref)/2; worst inner window <=1.10; inner missed_high_100 <= ref",
        feature_sets=FEATURE_SETS, shrink_target="recent 8-year monthly median EC before freeze",
        limitations=["Reported windows were inspected in earlier studies; they are not a blind test.",
                     "Inner windows have fewer high-EC months than 2019-2021.",
                     "Publication timing of hydrology/weather assumed +5 days."],
        sklearn_version=sklearn.__version__,
        output_sha256={n: hashlib.sha256((output / n).read_bytes()).hexdigest()
                       for n in ("predictions.csv", "metrics.csv", "inner_selection.csv")})
    (output / "run_manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", "utf-8")
    return metrics, selection, selected, ref


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--output", type=Path, default=OUTPUT)
    ap.add_argument("--quick", action="store_true")
    a = ap.parse_args()
    metrics, selection, selected, ref = run(a.output, quick=a.quick)
    print("selected:", selected)
    show = metrics[metrics.kind == "reported"]
    for m in [ref, selected, "Persistence", "RecentClim8y", "MonthlyClimatology"]:
        print(m, show[show.model == m][["window", "mae", "rmse", "false_alerts_100", "missed_high_100"]].round(2).to_string(index=False))
