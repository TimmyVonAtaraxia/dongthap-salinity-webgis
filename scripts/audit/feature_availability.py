"""Task 4: publication lag and feature availability (leakage) audit.

Outputs (outputs/data_quality/data_readiness_audit/):
  publication_lag.csv            bulletin and live-store lags by aggregation; MRC live lags by series
  mrc_live_latest.csv            latest date per MRC live snapshot x station x variable x series_label
  feature_availability_audit.csv one row per daily-model feature
  feature_window_check.csv       window_end vs issue day for each feature (training code path)
"""
from __future__ import annotations

import json
from datetime import date, timedelta

import numpy as np
import pandas as pd

if __package__ in (None, ""):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.audit import common

VN = "Asia/Ho_Chi_Minh"
AGG_MAP = {"tidal_peak_sáng": "tidal_peak_am", "tidal_peak_chiều": "tidal_peak_pm", "spot_07h": "at_07h",
           "tidal_peak_unknown": "tidal_peak_unknown"}

# Offsets (days relative to issue day t) read from backend/domain/daily_ec.DailyFeatures.row (training/holdout)
# and scripts/live/features.build_live_features (live serving).
TRAINING_WINDOWS = {
    "ec_last_published": (None, 0, "latest obs day <= t with source available_at day <= t"),
    "ec_age_days": (None, 0, "t - obs day of ec_last_published"),
    "tide_range_target": ("h", "h", "FES range on target day t+h"),
    "kratie_q_7d": (-7, -1, "mean of t-7..t-1, all 7 days required"),
    "tanchau_wl_t1": (-1, -1, "daily mean on t-1"),
    "wind_max_t": (0, 0, "daily max on t"),
    "msl_t": (0, 0, "daily mean on t"),
    "vamkenh_wl_t1": (-1, -1, "daily mean on t-1"),
    "so_offshore_t1": (-1, -1, "daily value on t-1"),
}

FEATURES = [
    # feature, source_dataset, source_product, availability_class(training), live product, imputation, note
    ("ec_last_published", "data/external/tiengiang_dry_bulletins_20261129/observed_salinity.csv (via ec_unified_20261129)",
     "Tien Giang irrigation bulletins (salinity g/L / 0.0064)", "PUBLISHED_WITH_LAG",
     "data/live/ec_live_2026_27.csv (first_seen_utc) or frozen bulletins", "none; no age cap in training, serving rejects age > 7",
     "Training uses site createdDate (time zone unknown) as publication day."),
    ("ec_age_days", "same as ec_last_published", "derived", "PUBLISHED_WITH_LAG", "derived", "none", "Derived from publication rule."),
    ("tide_range_target", "data/external/fes2022b_mouths_20261129/cua_tieu_daily_range.csv", "FES2022b astronomical tide at Cua Tieu",
     "DETERMINISTIC_FUTURE_OK", "same file", "none (24 hourly values required)",
     "Atlas vintage FES2022b; offshore proxy, unvalidated at stations."),
    ("kratie_q_7d", "data/external/mrc_kratie_discharge_20261029/014901_Discharge_Calculated daily discharge_22a8130e.csv",
     "MRC Kratie calculated daily discharge, archive retrieved 2026-10-29", "PUBLISHED_WITH_LAG",
     "data/live/mrc/*/features.csv (Calculated daily discharge)", "none (7 of 7 days required)",
     "Training window ends t-1 but measured live lag is several days; see publication_lag.csv."),
    ("tanchau_wl_t1", "data/external/tien_manual_2024_2026_20261029/019803_Water_Level_Manual_3bd17f3a_daily.csv",
     "MRC Tan Chau water level, Manual series", "PUBLISHED_WITH_LAG",
     "data/live/mrc/*/features.csv (series Manual)", "none",
     "Training window t-1; Manual series lag measured in live snapshots."),
    ("wind_max_t", "data/external/openmeteo_cuatieu_daily_20261129/daily.csv", "Open-Meteo archive API (reanalysis-based)",
     "HINDCAST_ONLY", "data/live/openmeteo/* (forecast API)", "none",
     "Training/holdout use archive values; live uses forecast product, a different product."),
    ("msl_t", "data/external/openmeteo_cuatieu_daily_20261129/daily.csv", "Open-Meteo archive API (reanalysis-based)",
     "HINDCAST_ONLY", "data/live/openmeteo/* (forecast API)", "none", "As wind_max_t."),
    ("vamkenh_wl_t1", "data/external/mrc_vamkenh_wl_2024_2026_20261129/water_level_daily.csv",
     "MRC Vam Kenh water level, telemetry corrected series (timeSeriesCorrectedData)", "PUBLISHED_WITH_LAG",
     "data/live/mrc/*/features.csv (series Telemetry)", "none",
     "Training file is the corrected archive; live uses Telemetry label."),
    ("so_offshore_t1", "data/external/copernicus_marine_cuatieu_20261129/daily.csv",
     "CMEMS GLOBAL_MULTIYEAR_PHY_001_030 (GLORYS12) to 2025-12-31, analysis-forecast afterwards", "HINDCAST_ONLY",
     "data/live/cmems/* (cmems_mod_glo_phy-so_anfc)", "none",
     "Training seasons 2025 use the multiyear reanalysis; holdout 2026 partly analysis."),
]


def window_violations(issue: date, window_days: list[date], deterministic: bool = False) -> list[str]:
    """Return ISO days in the window later than the issue day (allowed only for deterministic features)."""
    if deterministic:
        return []
    return [d.isoformat() for d in window_days if d > issue]


def bulletin_lags() -> pd.DataFrame:
    path = common.SOURCE / "data/external/tiengiang_dry_bulletins_20261129/observed_salinity.csv"
    b = pd.read_csv(path, dtype=str, encoding="utf-8-sig", keep_default_na=False)
    b["aggregation"] = b.aggregation_type.map(AGG_MAP).fillna(b.aggregation_type)
    obs = pd.to_datetime(b.observation_time.str[:10], errors="coerce")
    b["lag_available_at"] = (pd.to_datetime(b.available_at.str[:10], errors="coerce") - obs).dt.days
    b["lag_bulletin_date"] = (pd.to_datetime(b.bulletin_date.str[:10], errors="coerce") - obs).dt.days
    rows = []
    for basis in ("lag_available_at", "lag_bulletin_date"):
        for agg, part in b.groupby("aggregation"):
            # First appearance per station-day-aggregation (re-publications in later bulletins excluded).
            first = part.groupby(["station_id", "observation_time", "aggregation"])[basis].min().dropna()
            rows.append(stats("tiengiang_bulletin_archive", agg, basis + "_first_appearance", first))
    return pd.DataFrame(rows)


def stats(source, key, basis, values: pd.Series, extra=None) -> dict:
    values = pd.Series(values).dropna().astype(float)
    record = {"source": source, "key": key, "basis": basis, "n": len(values),
              "lag_median_days": values.median() if len(values) else np.nan,
              "lag_p90_days": values.quantile(0.9) if len(values) else np.nan,
              "lag_min_days": values.min() if len(values) else np.nan,
              "lag_max_days": values.max() if len(values) else np.nan,
              "share_lag_le_1": float((values <= 1).mean()) if len(values) else np.nan}
    record.update(extra or {})
    return record


def live_ec_lags() -> pd.DataFrame:
    live = pd.read_csv(common.SOURCE / "data/live/ec_live_2026_27.csv")
    first_seen_day = pd.to_datetime(live.first_seen_utc, utc=True).dt.tz_convert(VN).dt.tz_localize(None).dt.normalize()
    live["lag"] = (first_seen_day - pd.to_datetime(live.observation_date)).dt.days
    start = first_seen_day.min()
    rows = []
    for agg, part in live.groupby("aggregation"):
        rows.append(stats("live_store_ec_live_2026_27", agg, "first_seen_vn_day_minus_obs_all", part.lag))
        # Rows observed after the first collection day are not back-filled history.
        fresh = part[pd.to_datetime(part.observation_date) >= start]
        rows.append(stats("live_store_ec_live_2026_27", agg, "first_seen_vn_day_minus_obs_after_first_collection", fresh.lag))
    return pd.DataFrame(rows)


def mrc_series_labels() -> dict:
    inventory = json.loads((common.SOURCE / "scripts/live/mrc_series.json").read_text(encoding="utf-8"))
    return {r["uniqueId"]: r.get("label", "UNKNOWN") for r in inventory}


def mrc_live_latest() -> pd.DataFrame:
    labels = mrc_series_labels()
    rows = []
    for features in sorted((common.SOURCE / "data/live/mrc").glob("*/features.csv")):
        frame = pd.read_csv(features, dtype=str)
        if "series_label" not in frame:
            manifest = json.loads((features.parent / "manifest.json").read_text(encoding="utf-8"))
            urls = {e["file"]: e.get("url", "") for e in manifest.get("files", [])}
            def label(source_file):
                rel = source_file.split(features.parent.name + "/", 1)[-1]
                sid = urls.get(rel, "").split("?")[0].rsplit("/", 1)[-1]
                return labels.get(sid, "UNKNOWN")
            frame["series_label"] = frame.source_file.map(label)
        for (station, variable, series), part in frame.groupby(["station", "variable", "series_label"]):
            retrieved = pd.to_datetime(part.retrieved_at_utc, utc=True).max()
            retrieved_day = retrieved.tz_convert(VN).tz_localize(None).normalize()
            latest = pd.to_datetime(part.date_local).max()
            rows.append({"snapshot": features.parent.name, "station": station, "variable": variable,
                         "series_label": series, "latest_date_local": latest.date().isoformat(),
                         "retrieved_at_utc": retrieved.isoformat(), "retrieved_day_vn": retrieved_day.date().isoformat(),
                         "lag_days": int((retrieved_day - latest).days), "n_days": len(part)})
    return pd.DataFrame(rows)


def window_table() -> pd.DataFrame:
    issue = date(2026, 1, 15)
    rows = []
    for feature, (start, end, rule) in TRAINING_WINDOWS.items():
        cls = next(f[3] for f in FEATURES if f[0] == feature)
        if start == "h":
            days = [issue + timedelta(days=h) for h in common.HORIZONS]
            end_text = "+h"
        elif start is None:
            days, end_text = [issue], "0 (publication-filtered)"
        else:
            days = [issue + timedelta(days=k) for k in range(start, end + 1)]
            end_text = f"{end:+d}"
        bad = window_violations(issue, days, deterministic=cls == "DETERMINISTIC_FUTURE_OK")
        rows.append({"feature": feature, "window_end_relative_to_issue": end_text, "rule": rule,
                     "availability_class": cls, "future_day_violation": bool(bad)})
    return pd.DataFrame(rows)


def audit_table(mrc: pd.DataFrame) -> pd.DataFrame:
    def lag_for(station, variable, series):
        sel = mrc[(mrc.station == station) & (mrc.variable == variable) & (mrc.series_label == series)]
        return None if sel.empty else int(sel.lag_days.max())
    measured = {"kratie_q_7d": lag_for("KRATIE", "discharge_m3s", "Calculated daily discharge"),
                "tanchau_wl_t1": lag_for("TAN_CHAU", "level_m", "Manual"),
                "vamkenh_wl_t1": lag_for("VAM_KENH", "level_m", "Telemetry")}
    windows = window_table().set_index("feature")
    rows = []
    for feature, dataset, product, cls, live, imputation, note in FEATURES:
        lag = measured.get(feature)
        extra = ""
        if lag is not None:
            end = TRAINING_WINDOWS[feature][1]
            extra = (f" Measured live lag max {lag} d; training window end t{end:+d} assumes lag {-end} d"
                     f" -> {'LAG_VIOLATION' if lag > -end else 'ok'}.")
        rows.append({"feature": feature, "source_dataset": dataset, "source_product": product,
                     "availability_class": cls, "used_in_training": True, "used_in_holdout_eval": True,
                     "used_in_live_serving": "only if selected model needs it (see daily_registry serving manifests)",
                     "live_source": live,
                     "window_end_relative_to_issue": windows.loc[feature, "window_end_relative_to_issue"],
                     "imputation": imputation, "note": note + extra})
    return pd.DataFrame(rows)


def serving_requirements() -> list[dict]:
    registry = json.loads((common.SOURCE / "data/models/daily_registry.json").read_text(encoding="utf-8"))
    out = []
    for station, entry in registry["models"].items():
        manifest = json.loads((common.SOURCE / entry["manifest_path"]).read_text(encoding="utf-8"))
        for h, model in manifest.get("selected_model", {}).items():
            out.append({"station": station, "h": int(h), "selected_model": model,
                        "required_features": ";".join(manifest.get("required_features_by_h", {}).get(h, []))})
    return out


def issue_log_missing() -> pd.DataFrame:
    log = pd.read_csv(common.SOURCE / "data/prospective/daily_issue_log.csv")
    rows = []
    for item in log.itertuples(index=False):
        sources = json.loads(item.feature_sources_json)
        for feature, src in sources.items():
            rows.append({"issue_id": item.issue_id, "issue_date": item.issue_date, "station": item.station, "h": item.h,
                         "model": item.model, "feature": feature, "status": src.get("status", "PRESENT")})
    return pd.DataFrame(rows)


def main() -> None:
    common.utf8_stdout()
    mrc = mrc_live_latest()
    mrc.to_csv(common.OUT / "mrc_live_latest.csv", index=False, lineterminator="\n")
    mrc_rows = [stats("mrc_live_snapshots", f"{s}|{v}|{l}", "retrieved_vn_day_minus_latest_date_local",
                      part.lag_days) for (s, v, l), part in mrc.groupby(["station", "variable", "series_label"])]
    lag = pd.concat([bulletin_lags(), live_ec_lags(), pd.DataFrame(mrc_rows)], ignore_index=True)
    lag.to_csv(common.OUT / "publication_lag.csv", index=False, lineterminator="\n")
    audit = audit_table(mrc)
    audit.to_csv(common.OUT / "feature_availability_audit.csv", index=False, lineterminator="\n")
    window_table().to_csv(common.OUT / "feature_window_check.csv", index=False, lineterminator="\n")
    serving = pd.DataFrame(serving_requirements())
    serving.to_csv(common.OUT / "serving_required_features.csv", index=False, lineterminator="\n")
    missing = issue_log_missing()
    summary = (missing.groupby(["feature", "status"]).size().unstack(fill_value=0))
    summary.to_csv(common.OUT / "issue_log_feature_status.csv", lineterminator="\n")
    print(lag.to_string(index=False))
    print(mrc.to_string(index=False))
    print(serving.to_string(index=False))
    print(summary.to_string())
    print(missing[missing.station.eq("VAM_GIONG")][["issue_date", "h", "model"]].drop_duplicates().to_string(index=False))


if __name__ == "__main__":
    main()
