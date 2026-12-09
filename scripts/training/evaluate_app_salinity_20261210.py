"""Bounded, time-split RF/SVR study of measured app daily maxima (internal research).

Run after build_ec_unified_20261210.py. Never changes a serving registry.
"""
from __future__ import annotations

import csv
import hashlib
import json
import math
from collections import Counter, defaultdict
from datetime import date, timedelta
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.metrics import mean_absolute_error, mean_squared_error
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from sklearn.svm import SVR

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data/derived/ec_unified_20261210/ec_unified.csv"
METEO = ROOT / "data/external/openmeteo_cuatieu_daily_20261129/daily.csv"
OUT = ROOT / "outputs/daily_research/app_salinity_20261210"
HORIZONS = (1, 3, 7)
VAL_START, TEST_START, TEST_END = "2026-03-01", "2026-04-01", "2026-06-01"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def feature_frame():
    d = pd.read_csv(DATA, usecols=['unit', 'day', 'salinity_g_L', 'statistic', 'record_origin'],
                    dtype=str, keep_default_na=False)
    d = d[(d.statistic == "app_daily_max") & d.salinity_g_L.ne("") & d.record_origin.eq("staging_supplement")].copy()
    d["day"] = pd.to_datetime(d.day)
    d["salinity_g_L"] = pd.to_numeric(d.salinity_g_L)
    # Identity is station + calendar day + statistic; duplicate labels cannot enter a split.
    assert not d.duplicated(["unit", "day", "statistic"]).any()
    readings = {(r.unit, r.day): r.salinity_g_L for r in d.itertuples()}
    weather = pd.read_csv(METEO, parse_dates=["date_local"]).set_index("date_local")
    station_ids = sorted(d.unit.unique())
    rows = []
    for (station, day), y0 in sorted(readings.items()):
        day = pd.Timestamp(day)
        for h in HORIZONS:
            target_day = day + timedelta(days=int(h))
            target = readings.get((station, target_day))
            if target is None:
                continue
            row = dict(station=station, issue=day, target_date=target_day, h=h, y0=y0, y=target,
                       lag1=readings.get((station, day - timedelta(days=1)), np.nan),
                       lag3=readings.get((station, day - timedelta(days=3)), np.nan),
                       lag7=readings.get((station, day - timedelta(days=7)), np.nan),
                       sin_doy=math.sin(2 * math.pi * day.dayofyear / 365.25),
                       cos_doy=math.cos(2 * math.pi * day.dayofyear / 365.25))
            # Every weather value is indexed by day d-1, never the target day.
            previous = day - timedelta(days=1)
            row["wind_prev"] = weather.at[previous, "wind_speed_10m_max"] if previous in weather.index else np.nan
            row["pressure_prev"] = weather.at[previous, "pressure_msl_mean"] if previous in weather.index else np.nan
            for sid in station_ids:
                row["station_" + sid] = int(sid == station)
            rows.append(row)
    return pd.DataFrame(rows)


def groups(frame):
    station = [c for c in frame if c.startswith("station_")]
    history = ["y0", "lag1", "lag3", "lag7"] + station
    return {"history": history, "history_season": history + ["sin_doy", "cos_doy"],
            "history_season_weather": history + ["sin_doy", "cos_doy", "wind_prev", "pressure_prev"]}


def candidates():
    # 4 RF + 4 SVR per feature group/horizon; no parallel workers.
    return {
        "RF_80_d6_l3": RandomForestRegressor(n_estimators=80, max_depth=6, min_samples_leaf=3,
                                              min_samples_split=6, max_features=0.75, n_jobs=1, random_state=42),
        "RF_120_d10_l2": RandomForestRegressor(n_estimators=120, max_depth=10, min_samples_leaf=2,
                                                min_samples_split=4, max_features=0.75, n_jobs=1, random_state=42),
        "RF_160_dNone_l5": RandomForestRegressor(n_estimators=160, max_depth=None, min_samples_leaf=5,
                                                   min_samples_split=10, max_features=1.0, n_jobs=1, random_state=42),
        "RF_120_d6_l5": RandomForestRegressor(n_estimators=120, max_depth=6, min_samples_leaf=5,
                                               min_samples_split=10, max_features=0.5, n_jobs=1, random_state=42),
        "SVR_rbf_C1_e01": SVR(kernel="rbf", C=1, epsilon=0.1, gamma="scale"),
        "SVR_rbf_C10_e02": SVR(kernel="rbf", C=10, epsilon=0.2, gamma="scale"),
        "SVR_linear_C1_e01": SVR(kernel="linear", C=1, epsilon=0.1),
        "SVR_rbf_C03_e02": SVR(kernel="rbf", C=0.3, epsilon=0.2, gamma="auto"),
    }


def make_model(name, estimator):
    if name.startswith("SVR"):
        return make_pipeline(SimpleImputer(strategy="median", add_indicator=False), StandardScaler(), estimator)
    return make_pipeline(SimpleImputer(strategy="median", add_indicator=False), estimator)


def metrics(frame, pred, model, split):
    out = []
    work = frame.copy()
    work["pred"] = pred
    for station, part in [("ALL", work), *list(work.groupby("station"))]:
        if part.empty:
            continue
        out.append(dict(split=split, model=model, station=station, h=int(part.h.iloc[0]), n=len(part),
                        mae=mean_absolute_error(part.y, part.pred),
                        rmse=math.sqrt(mean_squared_error(part.y, part.pred)),
                        season="dry" if part.target_date.dt.month.isin([12, 1, 2, 3, 4, 5]).all() else "mixed"))
    return out


def run(out=OUT):
    out.mkdir(parents=True, exist_ok=True)
    frame = feature_frame()
    all_metrics, predictions, decisions = [], [], []
    for h in HORIZONS:
        f = frame[frame.h.eq(h)].copy()
        train = f[f.target_date.lt(VAL_START)]
        val = f[f.target_date.ge(VAL_START) & f.target_date.lt(TEST_START)]
        test = f[f.target_date.ge(TEST_START) & f.target_date.lt(TEST_END)]
        if min(len(train), len(val), len(test)) == 0:
            decisions.append(dict(h=h, status="INSUFFICIENT_SPLIT", train=len(train), validation=len(val), test=len(test)))
            continue
        all_metrics += metrics(val, val.y0, "persistence", "validation")
        best = {}
        for group, cols in groups(f).items():
            for name, estimator in candidates().items():
                model = make_model(name, estimator)
                model.fit(train[cols], train.y)
                pred = np.maximum(0, model.predict(val[cols]))
                all_metrics += metrics(val, pred, name + "__" + group, "validation")
                score = mean_absolute_error(val.y, pred)
                family = "RF" if name.startswith("RF") else "SVR"
                if family not in best or score < best[family][0]:
                    best[family] = (score, name, group, cols)
        all_metrics += metrics(test, test.y0, "persistence", "test")
        fit = f[f.target_date.lt(TEST_START)]
        before_cols = groups(f)['history']
        for baseline_name, baseline_label in (('RF_120_d10_l2', 'RF_before'), ('SVR_rbf_C1_e01', 'SVR_before')):
            baseline = make_model(baseline_name, candidates()[baseline_name])
            baseline.fit(fit[before_cols], fit.y)
            baseline_pred = np.maximum(0, baseline.predict(test[before_cols]))
            all_metrics += metrics(test, baseline_pred, baseline_label, 'test')
            for row, p in zip(test.itertuples(), baseline_pred):
                predictions.append(dict(station=row.station, issue=row.issue.date().isoformat(),
                                        target_date=row.target_date.date().isoformat(), h=h, model=baseline_label,
                                        observed=row.y, predicted=float(p), persistence=row.y0,
                                        evaluation_scope='OUT_OF_TRAINING_TEST'))
        for family, (score, name, group, cols) in best.items():
            # Final fit sees validation labels but never test labels.
            model = make_model(name, candidates()[name])
            model.fit(fit[cols], fit.y)
            pred = np.maximum(0, model.predict(test[cols]))
            all_metrics += metrics(test, pred, family + "_selected", "test")
            artifact = out / f"{family.lower()}_h{h}.joblib"
            joblib.dump(dict(model=model, features=cols, statistic="app_daily_max", horizon=h,
                             train_end="2026-03-31", source_sha256=sha(DATA)), artifact)
            decisions.append(dict(h=h, family=family, config=name, feature_group=group, validation_mae=score,
                                  train=len(train), validation=len(val), test=len(test), model_file=artifact.name))
            for row, p in zip(test.itertuples(), pred):
                predictions.append(dict(station=row.station, issue=row.issue.date().isoformat(),
                                        target_date=row.target_date.date().isoformat(), h=h, model=family,
                                        observed=row.y, predicted=float(p), persistence=row.y0,
                                        evaluation_scope="OUT_OF_TRAINING_TEST"))
    pd.DataFrame(all_metrics).to_csv(out / "metrics.csv", index=False)
    pred_table = pd.DataFrame(predictions)
    pred_table.to_csv(out / "predictions.csv", index=False)
    segments = []
    if not pred_table.empty:
        pred_table['salinity_band'] = pd.cut(pred_table.observed, [-0.001, 1, 4, float('inf')], labels=['0–1', '1–4', '≥4'])
        pred_table['season'] = pd.to_datetime(pred_table.target_date).dt.month.map(lambda m: 'dry' if m in (12,1,2,3,4,5) else 'wet')
        for (station, h, band, season, family), group in pred_table.groupby(['station','h','salinity_band','season','model'], observed=True):
            for model, values in ((family, group.predicted), ('persistence', group.persistence)):
                segments.append(dict(station=station, h=h, salinity_band=str(band), season=season, model=model,
                                     n=len(group), mae=mean_absolute_error(group.observed, values),
                                     rmse=math.sqrt(mean_squared_error(group.observed, values))))
    pd.DataFrame(segments).to_csv(out / 'error_segments.csv', index=False)
    (out / "selection.json").write_text(json.dumps(decisions, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    manifest = dict(source_sha256=sha(DATA), meteo_sha256=sha(METEO), calendar_lags=True,
                    label="app_daily_max only", timezone="Asia/Ho_Chi_Minh", validation=[VAL_START, TEST_START],
                    test=[TEST_START, TEST_END], n_candidates=8, n_feature_groups=3, n_jobs=1,
                    limitation="Retrospective; app values unverified; weather vintage at issue time unverified; no serving registry change",
                    files={p.name: sha(p) for p in out.iterdir() if p.is_file() and p.name != "manifest.json"})
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return decisions


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, indent=2))
