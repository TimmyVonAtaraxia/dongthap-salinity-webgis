"""Task 9: rolling-origin tuning of daily EC candidates (V3, shadow only).

Two modes:
  --declare  build the dataset, folds and grid; write outputs/daily_research/daily_v3_tuning/search_space.json. No model is fit.
  --run      requires a committed search_space.json identical to a fresh declaration; fits, selects, packages.

Never touches data/models/, runs/daily_ec/, the V2 protocol or serving code. Candidates go to
runs/daily_ec_v3_candidates/ and data/archive/prospective_v3/ inside the audit worktree.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import itertools
import json
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

sys.dont_write_bytecode = True
WORKTREE = Path(__file__).resolve().parents[2]
if str(WORKTREE) not in sys.path:
    sys.path.insert(0, str(WORKTREE))

from scripts.audit import common, temporal_coverage  # noqa: E402

OUT = WORKTREE / "outputs/daily_research/daily_v3_tuning"
RUNS = WORKTREE / "runs/daily_ec_v3_candidates"
SHADOW = WORKTREE / "data/archive/prospective_v3"
VERSION = "20261130T_DAILY_V3_CAND"
STATIONS = ("RACH_MUONG", "VAM_KENH", "VAM_GIONG")  # LONG_HAI excluded: Task 2 gives < 100 pairs at every h
HORIZONS = (1, 3, 7)
WINDOWS = (("2025-02-01", "2025-05-31"), ("2025-11-01", "2026-05-31"))
MIN_PAIRS = 100
MIN_TRAIN = 30
WARMUP_DAYS = 30
STEP_DAYS = 7
HYDRO_LAG_DAYS = 7  # Task 4: max retrieved-day minus latest-date lag of Kratie/Tan Chau Manual/Vam Kenh Manual
MISS_THRESHOLD = 625.0
TIME_LIMIT_S = 2 * 3600
EXTERNAL = common.SOURCE / "data/external"
INPUTS = {
    "tide": EXTERNAL / "fes2022b_mouths_20261129/cua_tieu_daily_range.csv",
    "kratie": EXTERNAL / "mrc_kratie_discharge_20261029/014901_Discharge_Calculated daily discharge_22a8130e.csv",
    "tanchau": EXTERNAL / "tien_manual_2024_2026_20261029/019803_Water_Level_Manual_3bd17f3a_daily.csv",
    "weather": EXTERNAL / "openmeteo_cuatieu_daily_20261129/daily.csv",
    "vamkenh": EXTERNAL / "mrc_vamkenh_wl_2024_2026_20261129/water_level_daily.csv",
    "sea": EXTERNAL / "copernicus_marine_cuatieu_20261129/daily.csv",
}
GROUPS = {
    "F0_LIVE": ["ec_last_published", "ec_age_days"],
    "F1_LIVE": ["ec_last_published", "ec_age_days", "tide_range_target"],
    "F2_LIVE": ["ec_last_published", "ec_age_days", "tide_range_target", "kratie_q_7d_lag7", "tanchau_wl_lag7"],
    "F3_LIVE": ["ec_last_published", "ec_age_days", "tide_range_target", "kratie_q_7d_lag7", "tanchau_wl_lag7",
                "vamkenh_wl_lag7"],
    "F2": ["ec_last_published", "ec_age_days", "tide_range_target", "kratie_q_7d", "tanchau_wl_t1"],
    "F3": ["ec_last_published", "ec_age_days", "tide_range_target", "kratie_q_7d", "tanchau_wl_t1",
           "wind_max_t", "msl_t", "so_offshore_t1", "vamkenh_wl_t1"],
}
GROUP_ORDER = {"F0_LIVE": 0, "F1_LIVE": 1, "F2_LIVE": 2, "F2": 2, "F3_LIVE": 3, "F3": 3}
FEATURE_WINDOWS = {
    "ec_last_published": "latest bulletin peak (max of peaks that day) with publication day <= t (source available_at; fallback p90 lag)",
    "ec_age_days": "t - observation day of ec_last_published; pairs with age > 7 excluded",
    "tide_range_target": "FES2022b daily range at Cua Tieu on t+h (DETERMINISTIC_FUTURE_OK)",
    "kratie_q_7d_lag7": "mean Kratie discharge t-13..t-7 (window end t-7 = measured lag), all 7 days required",
    "tanchau_wl_lag7": "Tan Chau Manual daily mean on t-7",
    "vamkenh_wl_lag7": "Vam Kenh daily mean on t-7 (training archive is the Telemetry series; live store only has Manual with 7 d lag)",
    "kratie_q_7d": "V2 window t-7..t-1 (violates measured lag; comparison only)",
    "tanchau_wl_t1": "V2 window t-1 (violates measured lag; comparison only)",
    "vamkenh_wl_t1": "V2 window t-1 (violates measured lag; comparison only)",
    "wind_max_t": "Open-Meteo archive on t (HINDCAST_ONLY)",
    "msl_t": "Open-Meteo archive on t (HINDCAST_ONLY)",
    "so_offshore_t1": "CMEMS GLORYS12/analysis on t-1 (HINDCAST_ONLY)",
}
ALL_FEATURES = sorted({f for g in GROUPS.values() for f in g})
RIDGE_ALPHAS = (0.1, 1.0, 10.0, 100.0)
RF_GRID = [{"max_depth": d, "min_samples_leaf": l, "max_features": m}
           for d in (3, 5, 8) for l in (3, 5, 10) for m in (0.5, 1.0)]
TARGETS = ("LEVEL", "DELTA")
SCOPES = ("station", "POOLED")
SELECTION_RULE = [
    "1. Per station x h compute MAE, RMSE, bias, miss_ge_625, false_alarm_ge_625 over all fold predictions.",
    "2. Exclude configurations whose miss_ge_625 exceeds persistence on the same rows.",
    "3. Best = lowest MAE; candidates = MAE <= best MAE + 1 standard error of the best configuration's per-fold MAE; "
    "choose the simplest by key (Ridge<RF, F0<F1<F2<F3, smaller max_depth, station<POOLED, LEVEL<DELTA, larger alpha, "
    "larger min_samples_leaf, smaller max_features, then MAE).",
    "4. Selected MAE must be <= 0.95 x persistence MAE; otherwise persistence.",
    "5. Only *_LIVE feature groups are eligible; others are reported for comparison only.",
    "Station x h with < 100 usable L1 pairs in the two seasons: INSUFFICIENT_DATA, persistence, no tuning.",
]


# ---------------------------------------------------------------- pure helpers (tested)
def sufficiency(n_pairs: int) -> str:
    return "TUNED" if n_pairs >= MIN_PAIRS else "INSUFFICIENT_DATA"


def make_origins(first_label: pd.Timestamp, end: pd.Timestamp) -> list[pd.Timestamp]:
    origins, origin = [], pd.Timestamp(first_label) + pd.DateOffset(days=WARMUP_DAYS)
    while origin <= end:
        origins.append(origin)
        origin = origin + pd.DateOffset(days=STEP_DAYS)
    return origins


def fold_masks(part: pd.DataFrame, origin: pd.Timestamp):
    target = pd.to_datetime(part.target_date).to_numpy(dtype="datetime64[D]")
    issue = pd.to_datetime(part.issue_date).to_numpy(dtype="datetime64[D]")
    start = np.datetime64(pd.Timestamp(origin).date(), "D")
    end = start + np.timedelta64(STEP_DAYS, "D")
    train = target < start
    valid = (issue >= start) & (issue < end)
    return train, valid


def fit_model(spec: dict, x: np.ndarray, y: np.ndarray):
    from sklearn.ensemble import RandomForestRegressor
    from sklearn.linear_model import Ridge
    from sklearn.pipeline import make_pipeline
    from sklearn.preprocessing import StandardScaler
    if spec["family"] == "ridge":
        return make_pipeline(StandardScaler(), Ridge(alpha=spec["alpha"])).fit(x, y)
    return RandomForestRegressor(n_estimators=300, random_state=42, n_jobs=1, max_depth=spec["max_depth"],
                                 min_samples_leaf=spec["min_samples_leaf"],
                                 max_features=spec["max_features"]).fit(x, y)


def predict(model, x: np.ndarray, ec_last: np.ndarray, target: str) -> np.ndarray:
    raw = model.predict(x)
    return np.maximum(0.0, ec_last + raw if target == "DELTA" else raw)


def grade(actual, predicted) -> dict:
    a, p = np.asarray(actual, float), np.asarray(predicted, float)
    if not len(a):
        return {"n": 0, "mae": np.nan, "rmse": np.nan, "bias": np.nan, "miss_ge_625": 0, "false_alarm_ge_625": 0}
    e = p - a
    return {"n": len(a), "mae": float(np.abs(e).mean()), "rmse": float(np.sqrt((e ** 2).mean())), "bias": float(e.mean()),
            "miss_ge_625": int(((a >= MISS_THRESHOLD) & (p < MISS_THRESHOLD)).sum()),
            "false_alarm_ge_625": int(((a < MISS_THRESHOLD) & (p >= MISS_THRESHOLD)).sum())}


def complexity_key(row) -> tuple:
    return (0 if row["family"] == "ridge" else 1, GROUP_ORDER.get(row["group"], 9), row.get("max_depth", 0) or 0,
            0 if row["scope"] == "station" else 1, 0 if row["target"] == "LEVEL" else 1,
            -(row.get("alpha", 0) or 0), -(row.get("min_samples_leaf", 0) or 0), row.get("max_features", 0) or 0,
            row["mae"])


def select(table: pd.DataFrame, persistence: dict) -> dict:
    live = table[table.live.astype(bool) & table.mae.notna()]
    live = live[live.miss_ge_625 <= persistence["miss_ge_625"]]
    if live.empty:
        return {"config_id": "persistence", "reason": "no eligible live configuration"}
    best = live.loc[live.mae.idxmin()]
    se = 0.0 if pd.isna(best.mae_se) else float(best.mae_se)
    band = live[live.mae <= best.mae + se]
    chosen = min(band.to_dict("records"), key=complexity_key)
    if chosen["mae"] > 0.95 * persistence["mae"]:
        return {"config_id": "persistence", "reason": f"best eligible MAE {chosen['mae']:.2f} not <= 0.95 x persistence "
                                                      f"{persistence['mae']:.2f}", "runner_up": chosen["config_id"]}
    return {**chosen, "reason": "selected by rule"}


# ---------------------------------------------------------------- data
def sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def daily_series():
    tide = pd.read_csv(INPUTS["tide"], float_precision="round_trip").set_index("date_local").tide_range_cm
    k = pd.read_csv(INPUTS["kratie"], usecols=["observed_at", "value"])
    kratie = k.dropna(subset=["value"]).groupby(k.observed_at.str[:10]).value.mean()
    tanchau = pd.read_csv(INPUTS["tanchau"]).dropna(subset=["level_mean_m"]).groupby("date_local").level_mean_m.mean()
    w = pd.read_csv(INPUTS["weather"])
    wind = w.dropna(subset=["wind_speed_10m_max"]).groupby("date_local").wind_speed_10m_max.mean()
    msl = w.dropna(subset=["pressure_msl_mean"]).groupby("date_local").pressure_msl_mean.mean()
    vk = pd.read_csv(INPUTS["vamkenh"]).dropna(subset=["level_mean_m"]).groupby("date_local").level_mean_m.mean()
    s = pd.read_csv(INPUTS["sea"])
    s = s[s.point_id.eq("CUA_TIEU") & s.variable.eq("so")]
    sea = s.dropna(subset=["value"]).groupby("date_local").value.mean()
    return {"tide": tide, "kratie": kratie, "tanchau": tanchau, "wind": wind, "msl": msl, "vamkenh": vk, "sea": sea}


def shifted(series: pd.Series, days: pd.Series, offset: int) -> np.ndarray:
    keys = (pd.to_datetime(days) + pd.Timedelta(days=offset)).dt.strftime("%Y-%m-%d")
    return keys.map(series).to_numpy(float)


def window_mean(series: pd.Series, days: pd.Series, start: int, end: int) -> np.ndarray:
    cols = np.column_stack([shifted(series, days, k) for k in range(start, end + 1)])
    out = cols.mean(axis=1)
    out[np.isnan(cols).any(axis=1)] = np.nan
    return out


def in_windows(day: pd.Series) -> np.ndarray:
    d = pd.to_datetime(day)
    mask = np.zeros(len(d), bool)
    for a, b in WINDOWS:
        mask |= ((d >= a) & (d <= b)).to_numpy()
    return mask


def build_dataset():
    ec = common.load_ec("20261129")
    labels = common.daily_label_status(ec)
    lag = temporal_coverage.measured_p90_lag(ec)
    latest = common.LatestPublished(common.published_peaks(ec, lag))
    frames = []
    for h in HORIZONS:
        p = common.usable_pairs(labels[labels.station.isin(STATIONS)], latest, h)
        frames.append(p[in_windows(p.target_date)])
    pairs = pd.concat(frames, ignore_index=True)
    s = daily_series()
    t = pairs.issue_date
    pairs["tide_range_target"] = [s["tide"].get(d) for d in pairs.target_date]
    pairs["tide_range_target"] = pairs.tide_range_target.astype(float)
    pairs["kratie_q_7d"] = window_mean(s["kratie"], t, -7, -1)
    pairs["kratie_q_7d_lag7"] = window_mean(s["kratie"], t, -6 - HYDRO_LAG_DAYS, -HYDRO_LAG_DAYS)
    pairs["tanchau_wl_t1"] = shifted(s["tanchau"], t, -1)
    pairs["tanchau_wl_lag7"] = shifted(s["tanchau"], t, -HYDRO_LAG_DAYS)
    pairs["vamkenh_wl_t1"] = shifted(s["vamkenh"], t, -1)
    pairs["vamkenh_wl_lag7"] = shifted(s["vamkenh"], t, -HYDRO_LAG_DAYS)
    pairs["wind_max_t"] = shifted(s["wind"], t, 0)
    pairs["msl_t"] = shifted(s["msl"], t, 0)
    pairs["so_offshore_t1"] = shifted(s["sea"], t, -1)
    usable_counts = pairs.groupby(["station", "h"]).size().to_dict()
    complete = pairs.dropna(subset=ALL_FEATURES).reset_index(drop=True)
    for station in STATIONS:
        complete[f"is_{station}"] = (complete.station == station).astype(float)
    inputs_sha = {str(p.relative_to(common.SOURCE)).replace("\\", "/"): sha(p) for p in INPUTS.values()}
    inputs_sha["data/derived/ec_unified_20261129/ec_unified.csv"] = sha(common.ec_path("20261129"))
    inputs_sha["data/external/tiengiang_dry_bulletins_20261129/observed_salinity.csv"] = sha(
        EXTERNAL / "tiengiang_dry_bulletins_20261129/observed_salinity.csv")
    return complete, usable_counts, pairs, inputs_sha


def folds_for(data: pd.DataFrame, origins) -> pd.DataFrame:
    rows = []
    for station, h in itertools.product(STATIONS, HORIZONS):
        part = data[(data.station == station) & (data.h == h)]
        pooled = data[data.h == h]
        for fid, origin in enumerate(origins):
            train, valid = fold_masks(part, origin)
            ptrain, _ = fold_masks(pooled, origin)
            usable = train.sum() >= MIN_TRAIN and valid.sum() >= 1
            rows.append({"station": station, "h": h, "fold_id": fid, "origin_date": origin.date().isoformat(),
                         "n_train": int(train.sum()), "n_train_pooled": int(ptrain.sum()), "n_valid": int(valid.sum()),
                         "used": bool(usable)})
    return pd.DataFrame(rows)


def grid() -> list[dict]:
    configs = []
    for scope, group, target in itertools.product(SCOPES, GROUPS, TARGETS):
        for alpha in RIDGE_ALPHAS:
            configs.append({"scope": scope, "group": group, "target": target, "family": "ridge", "alpha": alpha,
                            "max_depth": 0, "min_samples_leaf": 0, "max_features": 0.0})
        for rf in RF_GRID:
            configs.append({"scope": scope, "group": group, "target": target, "family": "random_forest", "alpha": 0.0, **rf})
    for c in configs:
        c["live"] = c["group"].endswith("_LIVE")
        c["config_id"] = (f"{c['scope']}|{c['group']}|{c['target']}|{c['family']}|a{c['alpha']}|d{c['max_depth']}"
                          f"|l{c['min_samples_leaf']}|m{c['max_features']}")
    return configs


def declare() -> dict:
    data, usable_counts, raw_pairs, inputs_sha = build_dataset()
    first = pd.to_datetime(data.target_date).min()
    origins = make_origins(first, pd.Timestamp(WINDOWS[-1][1]))
    folds = folds_for(data, origins)
    configs = grid()
    status = {}
    for station, h in itertools.product(STATIONS, HORIZONS):
        n_usable = int(usable_counts.get((station, h), 0))
        n_cohort = int(((data.station == station) & (data.h == h)).sum())
        status[f"{station}|{h}"] = {"n_usable_pairs_in_windows": n_usable, "n_cohort_all_features": n_cohort,
                                    "status": sufficiency(n_usable),
                                    "n_folds_used": int(folds[(folds.station == station) & (folds.h == h)].used.sum())}
    tuned = [k for k, v in status.items() if v["status"] == "TUNED"]
    per_station_configs = [c for c in configs if c["scope"] == "station"]
    pooled_configs = [c for c in configs if c["scope"] == "POOLED"]
    tuned_h = sorted({int(k.split("|")[1]) for k in tuned})
    space = {
        "version": VERSION, "status": "declared_before_first_fit", "protocol": "exploratory_after_holdout",
        "stations": list(STATIONS), "long_hai": "excluded: Task 2 usable pairs 87/82/74 < 100",
        "horizons": list(HORIZONS), "seasons": [list(w) for w in WINDOWS], "season_2026_27_used": False,
        "label": "COMPLETE day (both tidal peaks), value = max(AM, PM) in ec_unified_20261129",
        "min_usable_pairs": MIN_PAIRS, "min_train_rows_per_fold": MIN_TRAIN,
        "origins": {"first_label": first.date().isoformat(), "warmup_days": WARMUP_DAYS, "step_days": STEP_DAYS,
                    "n_origins": len(origins), "train": "pairs with target_date < origin",
                    "valid": "pairs with origin <= issue_date < origin + 7 days"},
        "cohort": "rows complete for every feature of every group (identical rows for all configurations and baselines)",
        "hydrology_lag_days": HYDRO_LAG_DAYS,
        "hydrology_lag_source": "outputs/data_quality/data_readiness_audit/publication_lag.csv, mrc_live_latest.csv (lag 6-7 d)",
        "tan_chau_telemetry_variant": "not used: no historical Tan Chau Telemetry daily series in the training inputs",
        "feature_groups": GROUPS, "feature_windows": FEATURE_WINDOWS,
        "hindcast_only_features": ["wind_max_t", "msl_t", "so_offshore_t1"],
        "targets": list(TARGETS), "scopes": {"station": "one model per station", "POOLED":
                                              "one model per h on RACH_MUONG+VAM_KENH+VAM_GIONG with one-hot station"},
        "models": {"ridge": {"scaler": "StandardScaler", "alpha": list(RIDGE_ALPHAS)},
                   "random_forest": {"n_estimators": 300, "random_state": 42, "grid": RF_GRID}},
        "baselines": ["persistence", "climatology (median of 14 nearest day-of-year training targets, station)"],
        "selection_rule": SELECTION_RULE,
        "n_configs_per_station_h": len(configs),
        "n_live_configs_per_station_h": sum(c["live"] for c in configs),
        "tuned_station_h": tuned,
        "n_station_h_x_config_evaluated": len(tuned) * len(configs),
        "n_model_fit_jobs": len(tuned) * len(per_station_configs) + len(tuned_h) * len(pooled_configs),
        "station_h_status": status,
        "input_sha256": inputs_sha,
        "time_limit_seconds": TIME_LIMIT_S,
        "added_after_results": [],
    }
    OUT.mkdir(parents=True, exist_ok=True)
    folds.to_csv(OUT / "folds.csv", index=False, lineterminator="\n")
    (OUT / "search_space.json").write_text(json.dumps(space, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return space


# ---------------------------------------------------------------- run
def run_job(config: dict, data: pd.DataFrame, folds: pd.DataFrame, stations: list[str], h: int) -> pd.DataFrame:
    feats = GROUPS[config["group"]] + ([f"is_{s}" for s in STATIONS] if config["scope"] == "POOLED" else [])
    out = []
    base = data[data.h == h] if config["scope"] == "POOLED" else data[(data.h == h) & (data.station == stations[0])]
    used = folds[(folds.h == h) & folds.used & folds.station.isin(stations)]
    for origin, fparts in used.groupby("origin_date"):
        o = pd.Timestamp(origin)
        train, valid = fold_masks(base, o)
        valid &= base.station.isin(fparts.station).to_numpy()
        if not valid.any() or train.sum() < MIN_TRAIN:
            continue
        tr, va = base[train], base[valid]
        y = tr.actual.to_numpy() - (tr.ec_last_published.to_numpy() if config["target"] == "DELTA" else 0)
        model = fit_model(config, tr[feats].to_numpy(float), y)
        pred = predict(model, va[feats].to_numpy(float), va.ec_last_published.to_numpy(float), config["target"])
        out.append(pd.DataFrame({"row": va.index, "origin_date": origin, "station": va.station.to_numpy(),
                                 "pred": pred, "config_id": config["config_id"]}))
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame(columns=["row", "origin_date", "station", "pred", "config_id"])


def climatology(train: pd.DataFrame, targets: pd.Series) -> np.ndarray:
    doy = pd.to_datetime(train.target_date).dt.dayofyear.to_numpy()
    vals = train.actual.to_numpy()
    out = []
    for d in pd.to_datetime(targets).dt.dayofyear:
        delta = np.abs(doy - d)
        idx = np.argsort(np.minimum(delta, 366 - delta), kind="stable")[:14]
        out.append(float(np.median(vals[idx])))
    return np.asarray(out)


def baselines(data, folds, station, h) -> pd.DataFrame:
    base = data[(data.h == h) & (data.station == station)]
    out = []
    for origin in folds[(folds.h == h) & folds.used & (folds.station == station)].origin_date:
        train, valid = fold_masks(base, pd.Timestamp(origin))
        va = base[valid]
        out.append(pd.DataFrame({"row": va.index, "origin_date": origin, "station": station,
                                 "pred": va.ec_last_published.to_numpy(), "config_id": "persistence"}))
        out.append(pd.DataFrame({"row": va.index, "origin_date": origin, "station": station,
                                 "pred": climatology(base[train], va.target_date), "config_id": "climatology"}))
    return pd.concat(out, ignore_index=True)


def summarize(preds: pd.DataFrame, data: pd.DataFrame, configs: dict) -> pd.DataFrame:
    preds = preds.merge(data[["actual"]], left_on="row", right_index=True)
    rows = []
    for (cid, station, h), part in preds.groupby(["config_id", "station", "h"]):
        fold_mae = part.assign(err=(part.pred - part.actual).abs()).groupby("origin_date").err.mean()
        se = float(fold_mae.std(ddof=1) / np.sqrt(len(fold_mae))) if len(fold_mae) > 1 else np.nan
        meta = configs.get(cid, {"scope": "baseline", "group": "", "target": "", "family": cid, "alpha": 0,
                                 "max_depth": 0, "min_samples_leaf": 0, "max_features": 0, "live": False})
        rows.append({"config_id": cid, "station": station, "h": h, **{k: meta[k] for k in
                     ("scope", "group", "target", "family", "alpha", "max_depth", "min_samples_leaf", "max_features", "live")},
                     **grade(part.actual, part.pred), "n_folds": len(fold_mae), "mae_se": se})
    return pd.DataFrame(rows)


def committed_declaration_ok() -> bool:
    path = OUT / "search_space.json"
    rel = path.relative_to(WORKTREE).as_posix()
    try:
        committed = subprocess.check_output(["git", "show", f"HEAD:{rel}"], cwd=WORKTREE)
    except subprocess.CalledProcessError:
        return False
    return committed.replace(b"\r\n", b"\n") == path.read_bytes().replace(b"\r\n", b"\n")


def run() -> None:
    from joblib import Parallel, delayed
    import joblib
    import sklearn

    if not committed_declaration_ok():
        raise SystemExit("search_space.json must be committed and unchanged before the first fit")
    declared = json.loads((OUT / "search_space.json").read_text(encoding="utf-8"))
    start = time.time()
    data, usable_counts, _, inputs_sha = build_dataset()
    if inputs_sha != declared["input_sha256"]:
        raise SystemExit("inputs changed since declaration")
    folds = pd.read_csv(OUT / "folds.csv")
    configs = {c["config_id"]: c for c in grid()}
    if len(configs) != declared["n_configs_per_station_h"]:
        raise SystemExit("grid differs from declaration")
    tuned = [tuple(k.split("|")) for k in declared["tuned_station_h"]]
    tuned = [(s, int(h)) for s, h in tuned]
    jobs = []
    for station, h in tuned:
        jobs += [(c, [station], h) for c in configs.values() if c["scope"] == "station"]
    for h in sorted({h for _, h in tuned}):
        stations = [s for s, hh in tuned if hh == h]
        jobs += [(c, stations, h) for c in configs.values() if c["scope"] == "POOLED"]
    if len(jobs) != declared["n_model_fit_jobs"]:
        raise SystemExit("job count differs from declaration")
    results = []
    batch = 64
    for i in range(0, len(jobs), batch):
        if time.time() - start > TIME_LIMIT_S:
            (OUT / "ABORTED_TIME_LIMIT.txt").write_text(f"stopped after {i} of {len(jobs)} jobs\n", encoding="utf-8")
            raise SystemExit("time limit reached")
        part = Parallel(n_jobs=11)(delayed(run_job)(c, data, folds, s, h) for c, s, h in jobs[i:i + batch])
        for (c, s, h), r in zip(jobs[i:i + batch], part):
            results.append(r.assign(h=h))
        print(f"{min(i + batch, len(jobs))}/{len(jobs)} jobs, {time.time() - start:.0f}s", flush=True)
    for station, h in tuned:
        results.append(baselines(data, folds, station, h).assign(h=h))
    preds = pd.concat(results, ignore_index=True)
    preds = preds[[(s, h) in set(tuned) for s, h in zip(preds.station, preds.h)]]
    table = summarize(preds, data, configs)
    table.to_csv(OUT / "cv_results.csv", index=False, lineterminator="\n")
    elapsed = time.time() - start
    selected = {}
    for station, h in itertools.product(STATIONS, HORIZONS):
        key = f"{station}|{h}"
        info = declared["station_h_status"][key]
        if info["status"] != "TUNED":
            selected[key] = {"config_id": "persistence", "status": "INSUFFICIENT_DATA", **info}
            continue
        part = table[(table.station == station) & (table.h == h)]
        pers = part[part.config_id == "persistence"].iloc[0].to_dict()
        choice = select(part[part.scope.isin(SCOPES)], pers)
        best_any = part[part.scope.isin(SCOPES)].sort_values("mae").iloc[0]
        best_live = part[part.scope.isin(SCOPES) & part.live].sort_values("mae").iloc[0]
        v2 = part[part.config_id == "station|F3|LEVEL|ridge|a1.0|d0|l0|m0.0"]
        selected[key] = {"status": "TUNED", **info, "config_id": choice["config_id"], "reason": choice["reason"],
                         "runner_up": choice.get("runner_up"),
                         "persistence": {k: pers[k] for k in ("n", "mae", "rmse", "bias", "miss_ge_625", "false_alarm_ge_625", "n_folds")},
                         "selected_metrics": None if choice["config_id"] == "persistence" else
                         {k: choice[k] for k in ("mae", "rmse", "bias", "miss_ge_625", "false_alarm_ge_625", "mae_se")},
                         "best_live": {"config_id": best_live.config_id, "mae": best_live.mae, "miss_ge_625": int(best_live.miss_ge_625)},
                         "best_any_group": {"config_id": best_any.config_id, "mae": best_any.mae, "miss_ge_625": int(best_any.miss_ge_625)},
                         "v2_ridge_config_on_same_folds": None if v2.empty else {"mae": float(v2.mae.iloc[0]),
                                                                                  "miss_ge_625": int(v2.miss_ge_625.iloc[0])}}
    (OUT / "selected.json").write_text(json.dumps({"elapsed_seconds": elapsed, "selected": selected}, indent=2,
                                                  ensure_ascii=False, default=float) + "\n", encoding="utf-8")
    package(data, selected, configs, inputs_sha, sklearn.__version__, joblib)
    print(json.dumps({k: (v["config_id"], v.get("status")) for k, v in selected.items()}, indent=2))
    print(f"elapsed {elapsed:.0f}s")


def package(data, selected, configs, inputs_sha, sklearn_version, joblib) -> None:
    created = datetime.now(timezone.utc).isoformat()
    model_hashes = {}
    for station in STATIONS:
        folder = RUNS / station.lower() / VERSION
        folder.mkdir(parents=True, exist_ok=True)
        models, spec = {}, {}
        for h in HORIZONS:
            choice = selected[f"{station}|{h}"]
            cid = choice["config_id"]
            if cid == "persistence":
                models[h] = None
                spec[str(h)] = {"model": "persistence", "feature_order": ["ec_last_published", "ec_age_days"],
                                "status": choice["status"]}
                continue
            c = configs[cid]
            feats = GROUPS[c["group"]] + ([f"is_{s}" for s in STATIONS] if c["scope"] == "POOLED" else [])
            base = data[data.h == h] if c["scope"] == "POOLED" else data[(data.h == h) & (data.station == station)]
            y = base.actual.to_numpy() - (base.ec_last_published.to_numpy() if c["target"] == "DELTA" else 0)
            models[h] = fit_model(c, base[feats].to_numpy(float), y)
            spec[str(h)] = {"model": cid, "config": c, "feature_order": feats, "feature_group": c["group"],
                            "target": c["target"], "n_fit_rows": len(base), "cv_metrics": choice["selected_metrics"],
                            "status": choice["status"]}
        path = folder / "model.joblib"
        joblib.dump(models, path, compress=3)
        model_hashes[station] = sha(path)
        manifest = {"version": VERSION, "station": station, "role": "shadow_candidate",
                    "evaluation_status": "exploratory_after_holdout", "created_at_utc": created,
                    "sklearn_version": sklearn_version, "horizons": list(HORIZONS), "by_h": spec,
                    "selection": {str(h): selected[f"{station}|{h}"] for h in HORIZONS},
                    "max_ec_age_days": 7, "fallback": "persistence when EC age <= 7 and a feature is missing",
                    "hydrology_lag_days": HYDRO_LAG_DAYS, "feature_windows": FEATURE_WINDOWS,
                    "input_sha256": inputs_sha, "model_sha256": model_hashes[station],
                    "limitation": "Tuned on two dry seasons with many configurations after the V2 holdout was seen; CV is optimistic."}
        (folder / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False, default=float) + "\n",
                                              encoding="utf-8")
    write_shadow_protocol(model_hashes, selected)


def write_shadow_protocol(model_hashes, selected) -> None:
    v2 = json.loads((common.SOURCE / "data/holdout/prospective_2026_27_protocol_v2.json").read_text(encoding="utf-8"))
    SHADOW.mkdir(parents=True, exist_ok=True)
    proto = {
        "protocol_id": "SHADOW_DAILY_2026_27_V3", "status": "draft_until_committed",
        "season": v2["season"], "stations": list(STATIONS), "horizons": list(HORIZONS),
        "model_root": f"runs/daily_ec_v3_candidates/<station_lower>/{VERSION}",
        "model_sha256": model_hashes,
        "manifest_sha256": {s: sha(RUNS / s.lower() / VERSION / "manifest.json") for s in STATIONS},
        "selected_model": {s: {str(h): selected[f"{s}|{h}"]["config_id"] for h in HORIZONS} for s in STATIONS},
        "serving_rule": "Reject EC age > 7 days; if a selected feature is missing as of issue, fallback to persistence (EC age <= 7).",
        "label": v2["label"], "label_deadline": v2["label_deadline"], "eligible_if": v2["eligible_if"],
        "revision_policy": v2["revision_policy"], "live_feature_policy": v2["live_feature_policy"],
        "metrics": v2["metrics"], "baseline": v2["baseline"],
        "comparison": "Score V3 and V2 on identical issue dates/station/h and the same V2 labels.",
        "interim_reports": v2["interim_reports"], "final_report": v2["final_report"],
        "no_mid_season_change": True,
        "shadow_issue_log": "data/archive/prospective_v3/shadow_issue_log.csv (separate from data/prospective/daily_issue_log.csv)",
        "shadow_start_date": "set at commit time: the day after the commit date (Asia/Ho_Chi_Minh)",
        "v2_protocol_sha256": sha(common.SOURCE / "data/holdout/prospective_2026_27_protocol_v2.json"),
        "evaluation_status": "exploratory_after_holdout",
    }
    (SHADOW / "shadow_protocol_v3.json").write_text(json.dumps(proto, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main() -> None:
    common.utf8_stdout()
    parser = argparse.ArgumentParser()
    parser.add_argument("--declare", action="store_true")
    parser.add_argument("--run", action="store_true")
    args = parser.parse_args()
    if args.declare:
        space = declare()
        print(json.dumps({k: space[k] for k in ("n_configs_per_station_h", "tuned_station_h", "n_model_fit_jobs",
                                                "station_h_status", "origins")}, indent=2))
    elif args.run:
        run()
    else:
        parser.error("choose --declare or --run")


if __name__ == "__main__":
    main()
