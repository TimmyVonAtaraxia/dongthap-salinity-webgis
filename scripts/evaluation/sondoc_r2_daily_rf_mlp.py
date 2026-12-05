"""Run the locked Son Doc R2-daily retrospective experiment in three stages."""

import argparse
import hashlib
import itertools
import json
import platform
import warnings
from datetime import datetime, timedelta, timezone
from pathlib import Path

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import RandomForestRegressor
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import Ridge
from sklearn.neural_network import MLPRegressor
from sklearn.preprocessing import StandardScaler
from threadpoolctl import threadpool_limits

ROOT = Path(__file__).resolve().parents[2]
PROTOCOL = ROOT / "docs/research/sondoc_lag_protocol_2026-12-04.md"
STAGING = ROOT / "data/staging/sondoc_research_20261204"
GFZ = ROOT / ("data/research/source_discovery/new_data_search_20261029/gfz_apel_2024/"
              "2024-004_Apel_salinity_SONDOC_1996-2016.csv")
HORIZONS = (1, 3, 7)
ASSUMPTIONS = {"utc7": 0, "utc": 7}
TARGETS = ("mean", "max")
SEEDS = (11, 23, 37, 53, 71)
SPLITS = {**dict.fromkeys(range(1996, 2010), "train"),
          **dict.fromkeys(range(2010, 2013), "validation"),
          **dict.fromkeys(range(2013, 2017), "test")}
THRESHOLD = 4
CONFIGS = {"E1": "HD", "E2": "HDT", "E3": "HDQ", "E4": "HDM", "E5": "HDTQ",
           "E6": "HDTQWM", "E4c": "HDC", "E6c": "HDTQWMC", "E7": "DTQWMC"}
COAST = ("wind_onshore_ms", "wind_alongshore_ms", "msl_hpa", "msl_anomaly_hpa")
FEATURES = {
    "H": ("sal_mean", "sal_max", "sal_min", "sal_range", "sal_previous_mean", "sal_previous_gap",
          "sal_mean_trend"),
    "D": ("target_doy_sin", "target_doy_cos", "horizon"),
    "T": ("tide_range_issue_cm", "tide_range_target_cm", "tide_high_target_cm",
          "spring_neap_sin", "spring_neap_cos"),
    "Q": ("q_m3s", "q_7d_m3s", "q_30d_m3s"),
    "W": ("wl_m", "wl_7d_m"),
    "M": ("rain_mm", "rain_7d_mm", "temp_c", "wind_max_ms"),
    "C": (*COAST, *(f"{column}_3d" for column in COAST), "msl_end_change24h_hpa"),
}
ALL_FEATURES = [name for block in FEATURES.values() for name in block]
TARGET_TIDE = ("tide_range_target_cm", "tide_high_target_cm")
GRIDS = {
    "ridge": [{"alpha": alpha} for alpha in (0.1, 1, 10, 100)],
    "rf": [{"max_depth": depth, "min_samples_leaf": leaf}
           for depth, leaf in itertools.product((6, 10, None), (5, 20))],
    "mlp": [{"hidden_layer_sizes": widths, "alpha": alpha, "max_iter": epochs}
            for widths, alpha, epochs in itertools.product(
                ((16, 8), (32, 16), (64, 32)), (0.001, 0.01), (100, 250))],
}


def now():
    return datetime.now(timezone(timedelta(hours=7))).isoformat(timespec="seconds")


def sha256(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def write_json(path, content, mode="x"):
    with path.open(mode, encoding="utf-8") as handle:
        json.dump(content, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def read_salinity(path, adjustment):
    raw = pd.read_csv(path, sep=";", comment="#", encoding="utf-8-sig", skip_blank_lines=True)
    raw.columns = ["timestamp", "salinity"]
    raw.timestamp = pd.to_datetime(raw.timestamp)
    raw.salinity = pd.to_numeric(raw.salinity.str.strip().replace("", np.nan))
    keep = raw.salinity.notna() & raw.timestamp.dt.normalize().ne(pd.Timestamp("2008-02-02"))
    raw = raw.loc[keep]
    raw = raw.loc[~raw.timestamp.duplicated(keep=False)]
    sal = raw.set_index("timestamp").salinity.sort_index()
    if not np.isfinite(sal).all():
        raise ValueError("Non-finite GFZ salinity")
    sal.index += pd.Timedelta(hours=adjustment)
    return sal


def observation_days(sal, adjustment):
    expected_hours = set(range((1 + adjustment) % 2, 24, 2))
    time = sal.index
    if not (set(time.hour) <= expected_hours and (time == time.floor("h")).all()
            and time.is_unique and time.is_monotonic_increasing):
        raise ValueError("GFZ readings are off the verified two-hour sampling grid")
    days = sal.groupby(time.normalize()).agg(["size", "mean", "max", "min"])
    gaps = days.index.to_series().diff().dt.days.ne(1)
    days["block"] = days.index[gaps].to_series().reindex(days.index).ffill().dt.strftime("%Y-%m-%d")
    return days


def read_timeseries(path, timestamp, columns):
    data = pd.read_csv(path, usecols=[timestamp, *columns], parse_dates=[timestamp]).set_index(timestamp)
    if not data.index.is_unique or not data.index.is_monotonic_increasing or data.index.hasnans:
        raise ValueError(f"Invalid timestamp index in {path.name}")
    return data.replace([np.inf, -np.inf], np.nan)


def timed_day_aggregates(series):
    if not (series.index.floor("h") == series.index).all():
        raise ValueError("Expected whole-hour timestamps")
    days = series.resample("D")
    return days.agg(["count", "mean", "min", "max"]).where(lambda d: d["count"].eq(24), axis=0)


def driver_tables(daily_file, tide_file, era_file):
    sources = {"q_m3s": "q_tanchau_daily_mean_m3s", "wl_m": "wl_mythuan_daily_mean_m",
               "rain_mm": "rain_mytho_mm", "temp_c": "temp_mytho_c", "wind_max_ms": "wind_max_mytho_ms"}
    daily = read_timeseries(daily_file, "date_local", sources.values()).rename(
        columns={source: name for name, source in sources.items()})
    if not daily.index.equals(daily.index.normalize()):
        raise ValueError("Expected date-only daily drivers")
    daily = daily.asfreq("D")
    daily["q_7d_m3s"] = daily.q_m3s.rolling(7).mean()
    daily["q_30d_m3s"] = daily.q_m3s.rolling(30).mean()
    daily["wl_7d_m"] = daily.wl_m.rolling(7).mean()
    daily["rain_7d_mm"] = daily.rain_mm.rolling(7).sum()

    tide_raw = read_timeseries(tide_file, "time_local_utc7", ["astronomical_tide_cm"])
    tide = timed_day_aggregates(tide_raw.astronomical_tide_cm)
    tide_days = pd.DataFrame({"range": tide["max"] - tide["min"], "high": tide["max"]})
    daily["tide_range_issue_cm"] = tide_days["range"]

    era = read_timeseries(era_file, "time_local_utc7", COAST)
    for name in COAST:
        daily[name] = timed_day_aggregates(era[name])["mean"]
        daily[f"{name}_3d"] = daily[name].rolling(3).mean()
    end_pressure = era.loc[era.index.hour == 23, "msl_hpa"].resample("D").asfreq()
    daily["msl_end_change24h_hpa"] = end_pressure.diff()
    return daily, tide_days


def issue_history(days):
    full = days.loc[days["size"].eq(12)]
    history = full.loc[:, ["mean", "max", "min"]].add_prefix("sal_")
    history["sal_range"] = history.sal_max - history.sal_min
    history["sal_previous_mean"] = history.sal_mean.shift()
    history["sal_previous_gap"] = history.index.to_series().diff().dt.days
    history["sal_mean_trend"] = history.sal_mean - history.sal_previous_mean
    return history


def timing_audit(frame):
    """Latest source timestamps, grouped by features sharing the same cutoff."""
    issue_end = frame.issue_day + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)
    target_end = frame.target_day + pd.Timedelta(days=1) - pd.Timedelta(seconds=1)
    result = pd.DataFrame({"issue_end": issue_end, "latest_H": frame.latest_sal_sample,
                           "latest_QWM": issue_end, "latest_C": frame.issue_day + pd.Timedelta(hours=23),
                           "latest_T_issue": frame.issue_day + pd.Timedelta(hours=23),
                           "latest_T_target": target_end - pd.Timedelta(minutes=59, seconds=59)})
    return result


def pair_rows(days, sal, daily, tide_days):
    history = issue_history(days).join(daily)
    latest_sal = sal.index.to_series().groupby(sal.index.normalize()).max()
    pairs = []
    for horizon in HORIZONS:
        frame = history.reset_index(names="issue_day")
        frame["target_day"] = frame.issue_day + pd.to_timedelta(horizon, unit="D")
        frame["horizon"] = horizon
        frame["season"] = frame.target_day.dt.year
        frame["split"] = frame.season.map(SPLITS).fillna("outside")
        frame["issue_split"] = frame.issue_day.dt.year.map(SPLITS).fillna("outside")
        target = days.reindex(frame.target_day).reset_index(drop=True)
        frame[["target_size", "target_mean", "target_max", "target_block"]] = target[
            ["size", "mean", "max", "block"]]
        frame["latest_sal_sample"] = frame.issue_day.map(latest_sal)
        frame["tide_range_target_cm"] = frame.target_day.map(tide_days["range"])
        frame["tide_high_target_cm"] = frame.target_day.map(tide_days.high)
        year_length = np.where(frame.target_day.dt.is_leap_year, 366, 365)
        angle = 2 * np.pi * (frame.target_day.dt.dayofyear - 1) / year_length
        frame["target_doy_sin"], frame["target_doy_cos"] = np.sin(angle), np.cos(angle)
        lunar_epoch = pd.Timestamp("2000-01-07 01:14")  # local UTC+7
        elapsed = (frame.target_day + pd.Timedelta(hours=12) - lunar_epoch) / pd.Timedelta(days=1)
        phase = 2 * np.pi * elapsed / 14.77
        frame["spring_neap_sin"], frame["spring_neap_cos"] = np.sin(phase), np.cos(phase)
        frame["candidate"] = frame.target_size.eq(12)
        frame["same_split"] = frame.split.eq(frame.issue_split) & frame.split.ne("outside")
        frame["kept"] = frame.candidate & frame.same_split & frame[ALL_FEATURES].notna().all(axis=1)
        timing = timing_audit(frame)
        if timing.filter(regex=r"^latest_(?!T_target)").gt(timing.issue_end, axis=0).any().any():
            raise ValueError("A non-target-tide feature extends past issue time")
        pairs.append(frame)
    return pd.concat(pairs, ignore_index=True)


def sample_audit(pairs):
    rows = []
    for (season, split, horizon), group in pairs.groupby(["season", "split", "horizon"]):
        eligible = group.loc[group.candidate & group.same_split]
        missing = eligible[ALL_FEATURES].isna()
        blocks = pd.DataFrame({block: missing[list(names)].any(axis=1) for block, names in FEATURES.items()})
        combinations = blocks.apply(lambda row: "+".join(row.index[row]) or "kept", axis=1).value_counts()
        counts = {"issue_days": len(group), "missing_target": int(group.target_size.isna().sum()),
                  "incomplete_target": int((group.target_size.notna() & ~group.candidate).sum()),
                  "candidates": int(group.candidate.sum()),
                  "cross_split": int((group.candidate & ~group.same_split).sum()),
                  "kept": int(group.kept.sum()), "lost_to_features": int((~eligible.kept).sum())}
        rows.append({"season": season, "split": split, "horizon": horizon, **counts,
                     **{f"missing_block_{block}": int(count) for block, count in blocks.sum().items()},
                     **{f"missing_feature_{name}": int(count) for name, count in missing.sum().items()},
                     "exclusive_block_combinations": json.dumps(combinations.to_dict(), sort_keys=True)})
    return pd.DataFrame(rows)


def experiment_sources(staging, gfz):
    return {"gfz": gfz, "drivers_daily": staging / "drivers_daily_1996_2016.csv",
            "fes_hourly": staging / "fes_ham_luong_hourly_1996_2016.csv.gz",
            "era5_hourly": staging / "era5/era5_primary_hourly_features.csv.gz",
            "fes_metadata": staging / "manifest.json", "drivers_metadata": staging / "prep_manifest.json",
            "era5_metadata": staging / "era5/metadata.json"}


def prepare(output, staging, gfz):
    files = experiment_sources(staging, gfz)
    recorded = {name: {"file": file.name, "bytes": file.stat().st_size, "sha256": sha256(file)}
                for name, file in files.items()}
    daily, tide = driver_tables(files["drivers_daily"], files["fes_hourly"], files["era5_hourly"])
    prepared = {}
    for assumption, adjustment in ASSUMPTIONS.items():
        sal = read_salinity(gfz, adjustment)
        days = observation_days(sal, adjustment)
        pairs = pair_rows(days, sal, daily, tide)
        prepared[assumption] = (days, pairs)
    expected = {
        "train": [673, 199, 576], "validation": [150, 13, 122], "test": [240, 75, 189],
    }
    primary = prepared["utc7"][1]
    actual = primary.loc[primary.candidate].groupby(["split", "horizon"]).size().unstack()
    for split, counts in expected.items():
        if actual.loc[split, list(HORIZONS)].tolist() != counts:
            raise ValueError(f"UTC+7 candidate counts differ from protocol: {actual.to_dict()}")
    if any(sha256(file) != recorded[name]["sha256"] for name, file in files.items()):
        raise ValueError("A source file changed during preparation")

    output.mkdir(parents=True, exist_ok=False)
    files_written = []
    for assumption, (days, pairs) in prepared.items():
        audit = sample_audit(pairs)
        rows = pairs.loc[pairs.kept].drop(columns=["candidate", "kept", "same_split", "target_size"])
        for name, table in (("sample_audit", audit), ("feature_table", rows),
                            ("observation_days", days.reset_index(names="day"))):
            path = output / f"{name}_{assumption}.csv"
            table.to_csv(path, index=False)
            files_written.append(path)
        print(assumption, audit.groupby(["split", "horizon"])[["candidates", "kept"]].sum().to_string())

    protocol_file = output / "protocol.locked.md"
    protocol_file.write_bytes(PROTOCOL.read_bytes())
    (output / "protocol.sha256").write_text(f"{sha256(protocol_file)}  protocol.locked.md\n", encoding="ascii")
    write_json(output / "input_manifest.json",
               {"locked_at": now(), "protocol_sha256": sha256(protocol_file),
                "code_sha256": sha256(Path(__file__)), "sources": recorded,
                "derived": {p.name: sha256(p) for p in files_written},
                "python": platform.python_version(), "numpy": np.__version__,
                "pandas": pd.__version__, "sklearn": sklearn.__version__,
                "gfz_timezone": "unverified", "gfz_sampling_depth": "unverified"})
    print(f"Protocol locked: {sha256(protocol_file)}", flush=True)


def verify_inputs(output):
    manifest = read_json(output / "input_manifest.json")
    expected = {output / name: digest for name, digest in manifest["derived"].items()}
    expected.update({output / "protocol.locked.md": manifest["protocol_sha256"],
                     PROTOCOL: manifest["protocol_sha256"], Path(__file__): manifest["code_sha256"]})
    for path, digest in expected.items():
        if sha256(path) != digest:
            raise ValueError(f"Locked content changed: {path.name}")
    for name, version in {"python": platform.python_version(), "numpy": np.__version__,
                          "pandas": pd.__version__, "sklearn": sklearn.__version__}.items():
        if manifest[name] != version:
            raise ValueError(f"Runtime version changed: {name}")


def season_position(day):
    date = pd.DatetimeIndex(day)
    return pd.to_datetime({"year": 2000, "month": date.month, "day": date.day}).dt.dayofyear.to_numpy()


def climatology(days, target):
    fit = days.loc[days.day.dt.year.map(SPLITS).eq("train") & days["size"].eq(12)]
    day = season_position(fit.day)
    distance = np.abs(np.arange(1, 367)[:, None] - day)
    mask = np.minimum(distance, 366 - distance) <= 15
    values = fit[target].to_numpy()
    return np.divide(mask @ values, mask.sum(axis=1), out=np.full(366, values.mean()), where=mask.any(axis=1))


def fit_scaler(train, columns):
    if set(train.split) != {"train"}:
        raise ValueError("Scaler may only fit the training split")
    return StandardScaler().fit(train[columns].to_numpy())


def horizon_score(error, horizons):
    return float(np.mean([error[horizons == h].mean() for h in HORIZONS]))


def parameters_columns(config):
    return [column for block in CONFIGS[config] for column in FEATURES[block]]


def build_model(family, params, seed):
    if family == "ridge":
        return Ridge(**params)
    if family == "rf":
        return RandomForestRegressor(n_estimators=500, criterion="squared_error", random_state=seed,
                                     n_jobs=1, **params)
    return MLPRegressor(activation="relu", solver="adam", batch_size=200, learning_rate_init=0.001,
                        random_state=seed, early_stopping=False, n_iter_no_change=251, tol=0, **params)


def tune(train, validation, family, config, target):
    columns = parameters_columns(config)
    scaler = fit_scaler(train, columns) if family in ("ridge", "mlp") else None
    x_train, x_validation = (part[columns].to_numpy() for part in (train, validation))
    if scaler is not None:
        x_train, x_validation = scaler.transform(x_train), scaler.transform(x_validation)
    anchor = f"sal_{target}"
    label = f"target_{target}"
    y_train = train[label].to_numpy()
    offset = 0
    if config != "E7":
        y_train = y_train - train[anchor].to_numpy()
        offset = validation[anchor].to_numpy()
    truth = validation[label].to_numpy()
    horizons = validation.horizon.to_numpy()
    seeds = SEEDS if family == "mlp" else (42,)
    trials, training_log = [], []
    best_score = np.inf
    for index, params in enumerate(GRIDS[family]):
        models, predictions, scores = [], [], []
        for seed in seeds:
            with warnings.catch_warnings(record=True) as emitted:
                warnings.simplefilter("always", ConvergenceWarning)
                model = build_model(family, params, seed).fit(x_train, y_train)
            prediction = model.predict(x_validation) + offset
            score = horizon_score(np.abs(prediction - truth), horizons)
            convergence = [str(w.message) for w in emitted if issubclass(w.category, ConvergenceWarning)]
            for warning in emitted:
                if not issubclass(warning.category, ConvergenceWarning):
                    warnings.warn_explicit(warning.message, warning.category, warning.filename, warning.lineno)
            training_log.append({"trial": index, "seed": seed, "validation_mae_equal_horizon": score,
                                 "iterations": getattr(model, "n_iter_", None),
                                 "convergence_warnings": json.dumps(convergence)})
            predictions.append(prediction)
            scores.append(score)
            models.append(model)
        error = np.abs(np.mean(predictions, axis=0) - truth)
        score = horizon_score(error, horizons)
        trials.append({"trial": index, "parameters": json.dumps(params),
                       "validation_mae_equal_horizon": score, "validation_seed_mae_sd": np.std(scores),
                       **{f"validation_mae_d{h}": error[horizons == h].mean() for h in HORIZONS}})
        if score < best_score:
            best_score = score
            best = {"trial": index, "params": params, "columns": columns,
                    "scaler": scaler, "models": models, "seeds": seeds, "validation_score": score}
    return best, trials, training_log


def read_tables(output, assumption):
    pairs = pd.read_csv(output / f"feature_table_{assumption}.csv", parse_dates=["issue_day", "target_day"])
    days = pd.read_csv(output / f"observation_days_{assumption}.csv", parse_dates=["day"])
    return pairs, days


def baseline_predictions(frame, target, climate):
    current = frame[f"sal_{target}"].to_numpy()
    return {"E0_persistence": current, "E0b_previous_target_day": np.where(frame.horizon.eq(1), current, np.nan),
            "E0c_climatology": climate[season_position(frame.target_day) - 1]}


def select(output):
    verify_inputs(output)
    with (output / "selection_started.json").open("x", encoding="utf-8") as handle:
        json.dump({"started_at": now()}, handle)
    selections, trials, training_log, baseline_scores = [], [], [], []
    datasets = {}
    for assumption in ASSUMPTIONS:
        table, days = read_tables(output, assumption)
        train, validation = (table.loc[table.split.eq(split)] for split in ("train", "validation"))
        for part in (train, validation):
            if set(part.horizon) != set(HORIZONS):
                raise ValueError("Each fitting or validation split must contain all horizons")
        datasets[assumption] = (train, validation, days)

    for assumption, (train, validation, days) in datasets.items():
        for target in TARGETS:
            identity = {"assumption": assumption, "target": target}
            climate = climatology(days, target)
            baseline = baseline_predictions(validation, target, climate)
            for model, pred in baseline.items():
                for horizon in HORIZONS:
                    use = validation.horizon.eq(horizon).to_numpy() & np.isfinite(pred)
                    if use.any():
                        mae = np.abs(pred[use] - validation[f"target_{target}"].to_numpy()[use]).mean()
                        baseline_scores.append({**identity, "model": model, "horizon": horizon, "mae": mae})
            path = output / f"climatology_{assumption}_{target}.npy"
            np.save(path, climate)
            best, scores, log = tune(train, validation, "ridge", "E1", target)
            record_selection(output, {**identity, "model": "E1_ridge", "family": "ridge", "config": "E1"},
                             best, scores, log, selections, trials, training_log)
    pd.DataFrame(baseline_scores).to_csv(output / "validation_baselines.csv", index=False)

    for assumption, (train, validation, _) in datasets.items():
        for target, config, family in itertools.product(TARGETS, CONFIGS, ("rf", "mlp")):
            identity = {"assumption": assumption, "target": target, "model": f"{config}_{family}",
                        "family": family, "config": config}
            best, scores, log = tune(train, validation, family, config, target)
            record_selection(output, identity, best, scores, log, selections, trials, training_log)
            print(assumption, target, identity["model"], f"validation MAE {best['validation_score']:.4f}",
                  flush=True)
    pd.DataFrame(trials).to_csv(output / "validation_grid.csv", index=False)
    pd.DataFrame(training_log).to_csv(output / "training_seed_log.csv", index=False)
    locked_files = [*output.glob("climatology_*.npy"), *output.glob("fit_*.joblib"),
                    *(output / name for name in ("validation_grid.csv", "training_seed_log.csv",
                                                 "validation_baselines.csv"))]
    write_json(output / "model_lock.json",
               {"locked_at": now(), "input_manifest_sha256": sha256(output / "input_manifest.json"),
                "files": {p.name: sha256(p) for p in sorted(locked_files)}, "models": selections})


def record_selection(output, identity, best, scores, log, selections, trials, training_log):
    artifact = "fit_{assumption}_{target}_{model}.joblib".format(**identity)
    joblib.dump(best, output / artifact, compress=3)
    selections.append({**identity, "file": artifact, "parameters": best["params"], "seeds": best["seeds"],
                       "columns": best["columns"], "validation_mae_equal_horizon": best["validation_score"]})
    trials.extend({**identity, **score} for score in scores)
    training_log.extend({**identity, **entry} for entry in log)


def predict_members(artifact, features, offset):
    if artifact["scaler"] is not None:
        features = artifact["scaler"].transform(features)
    return np.vstack([model.predict(features) + offset for model in artifact["models"]])


def predict(frame, artifact, config, target):
    offset = 0 if config == "E7" else frame[f"sal_{target}"].to_numpy()
    return predict_members(artifact, frame[artifact["columns"]].to_numpy(), offset)


def safe_ratio(numerator, denominator):
    return numerator / denominator if denominator else np.nan


def confusion(truth, predicted):
    actual, forecast = truth >= THRESHOLD, predicted >= THRESHOLD
    return (int((actual & forecast).sum()), int((~actual & forecast).sum()),
            int((~actual & ~forecast).sum()), int((actual & ~forecast).sum()))


def metric_rows(frame, predictions, target):
    truth = frame[f"target_{target}"].to_numpy()
    horizon = frame.horizon.to_numpy()
    season = frame.season.to_numpy()
    all_rows = np.ones(len(frame), dtype=bool)
    by_season = [("all", all_rows), *((int(year), season == year) for year in sorted(set(season)))]
    by_horizon = [("pooled", all_rows), *((h, horizon == h) for h in HORIZONS)]
    rows = []
    for model, predicted in predictions.items():
        for (year, m_season), (h, m_horizon) in itertools.product(by_season, by_horizon):
            if model == "E0b_previous_target_day" and h == "pooled":
                continue
            use = m_season & m_horizon & np.isfinite(predicted)
            if not use.any():
                continue
            error = predicted[use] - truth[use]
            tp, fp, tn, fn = confusion(truth[use], predicted[use])
            weights = np.ones(use.sum())
            present = set(horizon[use])
            if h == "pooled":
                counts = pd.Series(horizon[use]).value_counts()
                weights = 1 / counts.loc[horizon[use]].to_numpy()
            mae = np.average(np.abs(error), weights=weights)
            row = {"model": model, "season": year, "horizon": h, "n": use.sum(),
                   "blocks": frame.loc[use, "target_block"].nunique(),
                   "horizons_present": len(present),
                   "mae": mae, "mae_by_row": np.abs(error).mean(),
                   "rmse": np.sqrt(np.average(error ** 2, weights=weights)),
                   "bias": np.average(error, weights=weights),
                   "tp": tp, "fp": fp, "tn": tn, "fn": fn, "actual_positives": tp + fn,
                   "recall": safe_ratio(tp, tp + fn), "precision": safe_ratio(tp, tp + fp),
                   "specificity": safe_ratio(tn, tn + fp), "fpr": safe_ratio(fp, tn + fp)}
            for reference, column in (("E0_persistence", "skill_e0"), ("E1_ridge", "skill_e1")):
                reference_mae = np.average(np.abs(predictions[reference][use] - truth[use]), weights=weights)
                row[column] = 1 - mae / reference_mae if reference_mae else np.nan
            rows.append(row)
    return rows


def draw_bootstrap(frame, replicates=2000):
    """Return observation-to-block codes and paired draws, stratified by target season."""
    rng = np.random.default_rng(20261204)
    labels = pd.MultiIndex.from_frame(frame[["season", "target_block"]])
    codes, blocks = pd.factorize(labels, sort=True)
    draws = np.zeros((replicates, len(blocks)), dtype=np.int16)
    block_seasons = blocks.get_level_values(0)
    for season in block_seasons.unique():
        which = np.flatnonzero(block_seasons == season)
        draws[:, which] = rng.multinomial(len(which), np.full(len(which), 1 / len(which)), size=replicates)
    return codes, draws


def paired_rows(frame, predictions, target):
    truth = frame[f"target_{target}"].to_numpy()
    codes, draws = draw_bootstrap(frame)
    horizon = frame.horizon.to_numpy()
    seasons = frame.season.to_numpy()
    h_masks = [horizon == h for h in HORIZONS]
    counts = np.column_stack([draws @ np.bincount(codes[use], minlength=draws.shape[1]) for use in h_masks])
    comparisons = [("E6c_rf", "E6c_mlp"), ("E6c_mlp", "E6c_rf")]
    for family in ("rf", "mlp"):
        comparisons.extend((f"{config}_{family}", "E1_ridge") for config in CONFIGS)
        comparisons.extend((f"{config}_{family}", f"{baseline}_{family}")
                           for config, baseline in (("E2", "E1"), ("E3", "E1"), ("E5", "E3"),
                                                    ("E5", "E2"), ("E6c", "E6")))
    scores = []
    for model, reference in comparisons:
        difference = np.abs(predictions[model] - truth) - np.abs(predictions[reference] - truth)
        sums = np.column_stack([draws @ np.bincount(codes[use], weights=difference[use],
                                                   minlength=draws.shape[1]) for use in h_masks])
        boot = np.divide(sums, counts, out=np.full_like(sums, np.nan), where=counts > 0)
        sample_masks = [np.ones(len(frame), dtype=bool), *h_masks]
        boot_scores = [boot.mean(axis=1), *boot.T]
        for h, use, resamples in zip(("pooled", *HORIZONS), sample_masks, boot_scores):
            seasonal = {}
            for year in range(2013, 2017):
                year_use = use & (seasons == year)
                year_h = set(horizon[year_use])
                seasonal[year] = (float(np.mean([difference[year_use & (horizon == k)].mean() for k in year_h]))
                                  if year_h else None)
            better_seasons = sum(value is not None and value < 0 for value in seasonal.values())
            eligible = resamples[np.isfinite(resamples)]
            lower, upper = np.quantile(eligible, [0.025, 0.975]) if len(eligible) else (np.nan, np.nan)
            fn_change = (confusion(truth[use], predictions[model][use])[3]
                         - confusion(truth[use], predictions[reference][use])[3])
            point = horizon_score(difference, horizon) if h == "pooled" else difference[use].mean()
            scores.append({"model": model, "reference": reference, "horizon": h, "n": use.sum(),
                           "target_blocks": len(set(codes[use])), "delta_mae": point,
                           "ci95_lower": lower, "ci95_upper": upper, "bootstrap_valid_draws": len(eligible),
                           "seasons_better": better_seasons, "season_delta_mae": json.dumps(seasonal),
                           "fn_change": fn_change,
                           "decision": "better" if better_seasons >= 3 and upper < 0 and fn_change <= 0
                           else "insufficient_evidence"})
    return scores


def permutation_scores(frame, artifact, target):
    columns = artifact["columns"]
    x = frame[columns].to_numpy()
    truth, offset = (frame[name].to_numpy() for name in (f"target_{target}", f"sal_{target}"))
    horizons = frame.horizon.to_numpy()
    baseline = np.abs(predict_members(artifact, x, offset).mean(axis=0) - truth)
    groups = frame.groupby(["season", "horizon"], sort=True).indices.values()
    rng = np.random.default_rng(20261205)
    orders = np.tile(np.arange(len(frame)), (20, 1))
    for order in orders:
        for group in groups:
            order[group] = rng.permutation(group)
    rows = []
    for name, names in itertools.chain(((c, (c,)) for c in columns), FEATURES.items()):
        indices = [columns.index(column) for column in names]
        shuffled = np.tile(x, (len(orders), 1))
        shuffled[:, indices] = x[orders.ravel()][:, indices]
        pred = predict_members(artifact, shuffled, np.tile(offset, len(orders))).mean(axis=0)
        change = np.abs(pred.reshape(orders.shape) - truth) - baseline
        for h in ("pooled", *HORIZONS):
            delta = (np.array([horizon_score(row, horizons) for row in change]) if h == "pooled"
                     else change[:, horizons == h].mean(axis=1))
            rows.append({"permuted": name, "kind": "block" if name in FEATURES else "feature",
                         "horizon": h, "delta_mae": delta.mean(), "repeat_sd": delta.std(ddof=1)})
    return rows


def plot_time_series(output, frame, predictions, assumption, target):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.dates import DateFormatter
    from matplotlib.figure import Figure
    from matplotlib.lines import Line2D

    traces = {"Thực đo": (frame[f"target_{target}"].to_numpy(), "#17232d"),
              "Persistence": (predictions["E0_persistence"], "#788fa1"),
              "Ridge": (predictions["E1_ridge"], "#7971a7"),
              "Random Forest": (predictions["E6c_rf"], "#006c69"),
              "MLP ensemble": (predictions["E6c_mlp"], "#b75420")}
    figure = Figure(figsize=(15, 8.2), layout="constrained")
    FigureCanvasAgg(figure)
    axes = figure.subplots(3, 4, sharey=True)
    label = "trung bình ngày" if target == "mean" else "cực đại quan trắc ngày"
    zone = "UTC+7" if assumption == "utc7" else "UTC"
    ymax = max(THRESHOLD, *(np.nanmax(values) for values, _ in traces.values()))
    ymin = min(0, *(np.nanmin(values) for values, _ in traces.values()))
    figure.suptitle(f"Sơn Đốc | Độ mặn {label} (g/L) | GFZ giả định {zone}", fontsize=15)
    for row, horizon in enumerate(HORIZONS):
        for col, season in enumerate(range(2013, 2017)):
            axis = axes[row, col]
            use = frame.horizon.eq(horizon) & frame.season.eq(season)
            dates = frame.loc[use, "target_day"]
            for name, (values, color) in traces.items():
                samples = pd.Series(values[use], index=dates).sort_index().asfreq("D")
                axis.plot(samples.index, samples, color=color, lw=0.8, marker=".", ms=2.2,
                          zorder=4 if name == "Thực đo" else 3)
            axis.axhline(THRESHOLD, color="#9c7b50", lw=0.7, ls="--", zorder=2)
            axis.set_title(f"{season} · D+{horizon} · n={use.sum()}", fontsize=10)
            start, end = frame.loc[frame.season.eq(season), "target_day"].agg(["min", "max"])
            axis.set(xlim=(start - pd.Timedelta(days=2), end + pd.Timedelta(days=2)), ylim=(ymin - 0.1, ymax + 0.6))
            axis.xaxis.set_major_formatter(DateFormatter("%d/%m"))
            axis.tick_params(labelsize=8)
            axis.spines[["top", "right"]].set_visible(False)
            axis.grid(axis="y", color="#dde4e9", linewidth=0.6)
    handles = [Line2D([0], [0], color=color, label=name) for name, (_, color) in traces.items()]
    handles.append(Line2D([0], [0], color="#9c7b50", ls="--", label="4 g/L"))
    figure.legend(handles=handles, loc="outside lower center", ncol=len(handles), frameon=False)
    figure.savefig(output / f"time_series_{assumption}_{target}.png", dpi=165)


def evaluate(output):
    verify_inputs(output)
    lock = read_json(output / "model_lock.json")
    if lock["input_manifest_sha256"] != sha256(output / "input_manifest.json"):
        raise ValueError("The input manifest differs from the model lock")
    for name, digest in lock["files"].items():
        if sha256(output / name) != digest:
            raise ValueError(f"Locked model selection file changed: {name}")
    write_json(output / "test_started.json", {"started_at": now(),
                                             "model_lock_sha256": sha256(output / "model_lock.json")})
    metrics, predictions_out, comparisons, importance, missed = [], [], [], [], []
    for assumption in ASSUMPTIONS:
        table, _ = read_tables(output, assumption)
        frame = table.loc[table.split.eq("test")].reset_index(drop=True)
        for target in TARGETS:
            identity = {"assumption": assumption, "target": target}
            climate = np.load(output / f"climatology_{assumption}_{target}.npy")
            predictions = baseline_predictions(frame, target, climate)
            truth = frame[f"target_{target}"].to_numpy()
            hand = {h: sum(abs(a - b) for a, b in zip(frame.loc[frame.horizon.eq(h), f"target_{target}"],
                                                     frame.loc[frame.horizon.eq(h), f"sal_{target}"]))
                    / int(frame.horizon.eq(h).sum()) for h in HORIZONS}
            vector = {h: np.abs(predictions["E0_persistence"] - truth)[frame.horizon.eq(h)].mean()
                      for h in HORIZONS}
            if not np.allclose(list(hand.values()), list(vector.values()), rtol=0, atol=1e-12):
                raise ValueError("Independent persistence check failed")
            for selection in (m for m in lock["models"] if all(m[k] == v for k, v in identity.items())):
                artifact = joblib.load(output / selection["file"])
                model, config = selection["model"], selection["config"]
                members = predict(frame, artifact, config, target)
                predictions[model] = members.mean(axis=0)
                if selection["family"] == "mlp":
                    for seed, values in zip(selection["seeds"], members):
                        predictions[f"{model}_seed{seed}"] = values
                if model in ("E6c_rf", "E6c_mlp"):
                    importance.extend({**identity, "model": model, **row}
                                      for row in permutation_scores(frame, artifact, target))
            metrics.extend({**identity, **row} for row in metric_rows(frame, predictions, target))
            comparisons.extend({**identity, **row} for row in paired_rows(frame, predictions, target))
            keys = frame[["issue_day", "target_day", "target_block", "season", "horizon"]].assign(
                observed=truth, **identity)
            for model, values in predictions.items():
                records = keys.assign(model=model, predicted=values).dropna(subset=["predicted"])
                predictions_out.append(records)
                if model in ("E0_persistence", "E1_ridge", "E6c_rf", "E6c_mlp", "E7_rf", "E7_mlp"):
                    cases = records.loc[records.observed.ge(THRESHOLD) & records.predicted.lt(THRESHOLD)]
                    missed.append(cases.assign(underprediction_g_l=cases.observed - cases.predicted,
                                               short_of_threshold_g_l=THRESHOLD - cases.predicted))
            plot_time_series(output, frame, predictions, assumption, target)
            write_json(output / f"persistence_check_{assumption}_{target}.json",
                       {"manual_mae": hand, "vectorized_mae": {h: float(v) for h, v in vector.items()}})
            print(assumption, target, "scored", flush=True)
    for filename, data in (("metrics", pd.DataFrame(metrics)), ("predictions", pd.concat(predictions_out)),
                           ("paired_bootstrap", pd.DataFrame(comparisons)),
                           ("permutation_importance", pd.DataFrame(importance)),
                           ("missed_peaks", pd.concat(missed).sort_values("observed", ascending=False))):
        data.to_csv(output / f"{filename}.csv", index=False, mode="x")
    evidence = [p for p in output.iterdir() if p.suffix in (".csv", ".json", ".md", ".png", ".sha256")]
    write_json(output / "manifest.json", {"completed_at": now(),
                                         "files": {path.name: sha256(path) for path in sorted(evidence)}})
    print(f"Result manifest SHA-256: {sha256(output / 'manifest.json')}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stage", choices=("prepare", "select", "evaluate"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--staging", type=Path, default=STAGING)
    parser.add_argument("--gfz", type=Path, default=GFZ)
    args = parser.parse_args()
    with threadpool_limits(limits=1):
        if args.stage == "prepare":
            prepare(args.output, args.staging, args.gfz)
        elif args.stage == "select":
            select(args.output)
        else:
            evaluate(args.output)


if __name__ == "__main__":
    main()
