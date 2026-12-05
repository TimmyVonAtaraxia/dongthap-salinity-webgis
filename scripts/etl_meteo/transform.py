"""Silver transformation, physical QA, wind vector projection, and Gold ML feature mart."""
from __future__ import annotations

from datetime import date, datetime, timedelta
import math
from typing import Iterable

import numpy as np
import pandas as pd

from scripts.etl_meteo.config import (
    CORE_HOURLY_VARS,
    CORE_METEO_FIELDS,
    METEO_VALUE_COLUMNS,
    QA_BOUNDS,
)


def _finite_float(val) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def compute_wind_components(
    speeds: Iterable[float | None],
    directions_deg: Iterable[float | None],
    onshore_axis_deg: float = 115.0,
) -> tuple[float | None, float | None, float | None, float | None]:
    """Compute mean u, v, onshore wind component (m/s), and dominant meteorological direction [0, 360).

    Meteorological wind direction theta is the direction wind blows FROM (0=N, 90=E, 180=S, 270=W).
    - u = -speed * sin(theta) (positive = blowing eastward; negative = westward / inland at Cua Tieu)
    - v = -speed * cos(theta) (positive = blowing northward)
    - onshore = speed * cos(theta - onshore_axis_deg) (positive = blowing from sea toward estuary)
    """
    u_vals: list[float] = []
    v_vals: list[float] = []
    onshore_vals: list[float] = []
    axis_rad = math.radians(onshore_axis_deg)

    for spd_raw, dir_raw in zip(speeds, directions_deg):
        spd = _finite_float(spd_raw)
        deg = _finite_float(dir_raw)
        if spd is None or deg is None or spd < 0:
            continue
        rad = math.radians(deg)
        u_vals.append(-spd * math.sin(rad))
        v_vals.append(-spd * math.cos(rad))
        onshore_vals.append(spd * math.cos(rad - axis_rad))

    if not u_vals:
        return None, None, None, None

    u_mean = sum(u_vals) / len(u_vals)
    v_mean = sum(v_vals) / len(v_vals)
    onshore_mean = sum(onshore_vals) / len(onshore_vals)

    if math.hypot(u_mean, v_mean) < 1e-12:
        dom_deg = None
    else:
        dom_deg = math.degrees(math.atan2(-u_mean, -v_mean)) % 360.0
        if dom_deg >= 360.0 or math.isclose(dom_deg, 360.0, abs_tol=1e-12):
            dom_deg = 0.0

    return u_mean, v_mean, onshore_mean, dom_deg


def _check_bounds_and_consistency(row: dict) -> tuple[dict, str | None, list[str]]:
    """Validate daily aggregates against QA_BOUNDS and cross-field physical constraints."""
    cleaned = dict(row)
    violations: list[str] = []

    for col in METEO_VALUE_COLUMNS:
        val = _finite_float(cleaned.get(col))
        if val is None:
            cleaned[col] = None
            continue
        low, high, high_inclusive = QA_BOUNDS[col]
        in_range = (low <= val <= high) if high_inclusive else (low <= val < high)
        if not in_range:
            violations.append(f"{col}={val} outside [{low}, {high}{']' if high_inclusive else ')'}")
            cleaned[col] = None
        else:
            cleaned[col] = val

    # Cross-field checks matching PostgreSQL CHECK constraints
    tmin, tmean, tmax = cleaned["temp_min_c"], cleaned["temp_mean_c"], cleaned["temp_max_c"]
    if tmin is not None and tmean is not None and tmin > tmean:
        violations.append(f"temp_min_c({tmin}) > temp_mean_c({tmean})")
        cleaned["temp_min_c"] = cleaned["temp_mean_c"] = cleaned["temp_max_c"] = None
    elif tmean is not None and tmax is not None and tmean > tmax:
        violations.append(f"temp_mean_c({tmean}) > temp_max_c({tmax})")
        cleaned["temp_min_c"] = cleaned["temp_mean_c"] = cleaned["temp_max_c"] = None

    pmin, pmean = cleaned["msl_pressure_min_hpa"], cleaned["msl_pressure_mean_hpa"]
    if pmin is not None and pmean is not None and pmin > pmean:
        violations.append(f"msl_pressure_min_hpa({pmin}) > msl_pressure_mean_hpa({pmean})")
        cleaned["msl_pressure_min_hpa"] = cleaned["msl_pressure_mean_hpa"] = None

    wmean, wmax = cleaned["wind_speed_mean_ms"], cleaned["wind_speed_max_ms"]
    if wmean is not None and wmax is not None and wmean > wmax:
        violations.append(f"wind_speed_mean_ms({wmean}) > wind_speed_max_ms({wmax})")
        cleaned["wind_speed_mean_ms"] = cleaned["wind_speed_max_ms"] = None

    if not violations:
        return cleaned, None, []

    core_missing = any(cleaned[f] is None for f in CORE_METEO_FIELDS)
    flag = "INVALID" if core_missing else "SUSPECT"
    return cleaned, flag, violations


def aggregate_hourly_payload(
    payload: dict,
    *,
    station_code: str,
    onshore_axis_deg: float,
    retrieved_at_utc: datetime,
    server_today_vn: date,
    mode: str,
) -> dict:
    """Transform an Open-Meteo hourly JSON payload into validated daily observed & forecast rows."""
    hourly = payload.get("hourly") or {}
    times = hourly.get("time") or []
    if not times:
        return {"observed": [], "forecasts": [], "quarantined": 0, "warnings": []}

    # Group indices by local date YYYY-MM-DD
    by_day: dict[str, list[int]] = {}
    for idx, ts in enumerate(times):
        by_day.setdefault(str(ts)[:10], []).append(idx)

    def series(var_name: str, idxs: list[int]) -> list[float | None]:
        arr = hourly.get(var_name)
        if not arr:
            return []
        return [_finite_float(arr[i]) for i in idxs if i < len(arr)]

    observed_rows: list[dict] = []
    forecast_rows: list[dict] = []
    quarantined = 0
    warnings: list[dict] = []

    for day_str in sorted(by_day):
        idxs = by_day[day_str]
        cov_counts = [sum(1 for v in series(var, idxs) if v is not None) for var in CORE_HOURLY_VARS]
        hourly_cov = min(cov_counts) if cov_counts else 0
        if hourly_cov == 0:
            continue

        precip = [v for v in series("precipitation", idxs) if v is not None]
        temp = [v for v in series("temperature_2m", idxs) if v is not None]
        rh = [v for v in series("relative_humidity_2m", idxs) if v is not None]
        et0 = [v for v in series("et0_fao_evapotranspiration", idxs) if v is not None]
        sw = [v for v in series("shortwave_radiation", idxs) if v is not None]
        msl = [v for v in series("pressure_msl", idxs) if v is not None]
        wspd = series("wind_speed_10m", idxs)
        wspd_clean = [v for v in wspd if v is not None]
        wgust = [v for v in series("wind_gusts_10m", idxs) if v is not None]
        wdir = series("wind_direction_10m", idxs)
        vpd = [v for v in series("vapour_pressure_deficit", idxs) if v is not None]

        u_mean, v_mean, onshore_mean, dom_deg = compute_wind_components(wspd, wdir, onshore_axis_deg)

        raw_row = {
            "precip_sum_mm": sum(precip) if precip else None,
            "temp_mean_c": (sum(temp) / len(temp)) if temp else None,
            "temp_max_c": max(temp) if temp else None,
            "temp_min_c": min(temp) if temp else None,
            "rh_mean_pct": (sum(rh) / len(rh)) if rh else None,
            "et0_sum_mm": sum(et0) if et0 else None,
            "shortwave_rad_mj_m2": (sum(sw) * 0.0036) if sw else None,
            "msl_pressure_mean_hpa": (sum(msl) / len(msl)) if msl else None,
            "msl_pressure_min_hpa": min(msl) if msl else None,
            "wind_speed_mean_ms": (sum(wspd_clean) / len(wspd_clean)) if wspd_clean else None,
            "wind_speed_max_ms": max(wspd_clean) if wspd_clean else None,
            "wind_gust_max_ms": max(wgust) if wgust else None,
            "wind_dir_dominant_deg": dom_deg,
            "wind_u_mean_ms": u_mean,
            "wind_v_mean_ms": v_mean,
            "onshore_wind_mean_ms": onshore_mean,
            "vpd_mean_kpa": (sum(vpd) / len(vpd)) if vpd else None,
        }

        cleaned, qa_flag, violations = _check_bounds_and_consistency(raw_row)
        if qa_flag is not None:
            quality_flag = qa_flag
            quarantined += 1
            warnings.append({"station_code": station_code, "date": day_str, "flag": qa_flag, "reasons": violations})
        else:
            quality_flag = "VALID" if hourly_cov == 24 else "PARTIAL_HOURS"

        day_obj = date.fromisoformat(day_str)

        if mode == "era5":
            observed_rows.append(
                {
                    "station_code": station_code,
                    "source_code": "OPENMETEO_ERA5",
                    "obs_date": day_obj,
                    "data_kind": "REANALYSIS",
                    **cleaned,
                    "hourly_coverage_count": hourly_cov,
                    "quality_flag": quality_flag,
                    "available_at_utc": retrieved_at_utc,
                    "retrieved_at_utc": retrieved_at_utc,
                }
            )
        elif mode == "forecast":
            issue_date = server_today_vn
            if day_obj < issue_date:
                observed_rows.append(
                    {
                        "station_code": station_code,
                        "source_code": "OPENMETEO_FORECAST_PAST",
                        "obs_date": day_obj,
                        "data_kind": "PAST_DAYS_ANALYSIS",
                        **cleaned,
                        "hourly_coverage_count": hourly_cov,
                        "quality_flag": quality_flag,
                        "available_at_utc": retrieved_at_utc,
                        "retrieved_at_utc": retrieved_at_utc,
                    }
                )
            elif issue_date <= day_obj <= issue_date + timedelta(days=16):
                forecast_rows.append(
                    {
                        "station_code": station_code,
                        "source_code": "OPENMETEO_FORECAST",
                        "model_name": "best_match",
                        "issue_date": issue_date,
                        "target_date": day_obj,
                        **cleaned,
                        "hourly_coverage_count": hourly_cov,
                        "quality_flag": quality_flag,
                        "retrieved_at_utc": retrieved_at_utc,
                    }
                )
        else:
            raise ValueError(f"Unsupported transform mode: {mode}")

    return {
        "observed": observed_rows,
        "forecasts": forecast_rows,
        "quarantined": quarantined,
        "warnings": warnings,
    }


def _compute_dry_spell(precip_series: pd.Series) -> pd.Series:
    """Count consecutive calendar days ending at each date with precip_sum_mm < 1.0."""
    result: list[float | None] = []
    streak = 0
    for val in precip_series.tolist():
        if val is None or (isinstance(val, float) and math.isnan(val)):
            streak = 0
            result.append(None)
        elif float(val) < 1.0:
            streak += 1
            result.append(streak)
        else:
            streak = 0
            result.append(0)
    return pd.Series(result, index=precip_series.index, dtype="object")


def _doy_sin_cos(target_day: date) -> tuple[float, float]:
    doy = target_day.timetuple().tm_yday
    angle = 2.0 * math.pi * doy / 365.25
    return float(math.sin(angle)), float(math.cos(angle))


def _sanitized_float(val) -> float | None:
    f = _finite_float(val)
    return f


def _sanitized_nonneg(val) -> float | None:
    f = _finite_float(val)
    if f is None or f < 0.0:
        return None
    return f


def _sanitized_int(val) -> int | None:
    f = _finite_float(val)
    if f is None:
        return None
    i = int(round(f))
    return i if i >= 0 else None


def build_feature_mart(observed_df: pd.DataFrame, forecast_df: pd.DataFrame) -> list[dict]:
    """Build OBSERVED_HISTORY and ASOF_FORECAST rows from best observed and forecast snapshots.

    Zero-leakage guarantee:
    - OBSERVED_HISTORY at ref_date=obs_date uses observed values in [obs_date - 29d .. obs_date].
    - ASOF_FORECAST at ref_date=issue_date uses observed history STRICTLY BEFORE issue_date
      (anchor = issue_date - 1 day) plus forecasted values from the snapshot issued on issue_date.
    """
    if observed_df is None or observed_df.empty:
        return []

    obs = observed_df.copy()
    obs["obs_date"] = pd.to_datetime(obs["obs_date"]).dt.date
    obs = obs.sort_values(["station_code", "obs_date"]).drop_duplicates(["station_code", "obs_date"])

    fc_by_station: dict[str, pd.DataFrame] = {}
    if forecast_df is not None and not forecast_df.empty:
        fc = forecast_df.copy()
        fc["issue_date"] = pd.to_datetime(fc["issue_date"]).dt.date
        fc["target_date"] = pd.to_datetime(fc["target_date"]).dt.date
        for st, part in fc.groupby("station_code"):
            fc_by_station[str(st)] = part.sort_values(["issue_date", "target_date"])

    rows: list[dict] = []

    for station_code, st_obs in obs.groupby("station_code"):
        st_obs = st_obs.sort_values("obs_date")
        min_d = st_obs["obs_date"].min()
        max_d = st_obs["obs_date"].max()
        full_idx = pd.date_range(min_d, max_d, freq="D")

        st_cal = st_obs.set_index(pd.to_datetime(st_obs["obs_date"])).reindex(full_idx)
        precip = pd.to_numeric(st_cal["precip_sum_mm"], errors="coerce")
        et0 = pd.to_numeric(st_cal["et0_sum_mm"], errors="coerce")
        onshore = pd.to_numeric(st_cal["onshore_wind_mean_ms"], errors="coerce")
        wmax = pd.to_numeric(st_cal["wind_speed_max_ms"], errors="coerce")
        msl = pd.to_numeric(st_cal["msl_pressure_mean_hpa"], errors="coerce")
        tmax = pd.to_numeric(st_cal["temp_max_c"], errors="coerce")
        vpd = pd.to_numeric(st_cal["vpd_mean_kpa"], errors="coerce")

        wb = precip - et0
        has_obs = st_cal["source_code"].notna().astype(int)

        feat = pd.DataFrame(index=full_idx)
        feat["observed_source_used"] = st_cal["source_code"]
        feat["precip_sum_1d"] = precip
        feat["precip_sum_3d"] = precip.rolling(3, min_periods=3).sum()
        feat["precip_sum_7d"] = precip.rolling(7, min_periods=7).sum()
        feat["precip_sum_14d"] = precip.rolling(14, min_periods=14).sum()
        feat["precip_sum_30d"] = precip.rolling(30, min_periods=30).sum()
        feat["dry_spell_days"] = _compute_dry_spell(precip)
        feat["water_balance_1d"] = wb
        feat["water_balance_7d"] = wb.rolling(7, min_periods=7).sum()
        feat["water_balance_14d"] = wb.rolling(14, min_periods=14).sum()
        feat["onshore_wind_mean_3d"] = onshore.rolling(3, min_periods=3).mean()
        feat["onshore_wind_mean_7d"] = onshore.rolling(7, min_periods=7).mean()
        feat["wind_max_3d"] = wmax.rolling(3, min_periods=3).max()
        # Mean over previous 7 days [t-7 .. t-1] subtracted from day t
        prev_7_msl = msl.shift(1).rolling(7, min_periods=7).mean()
        feat["msl_anomaly_7d"] = msl - prev_7_msl
        feat["temp_max_7d_mean"] = tmax.rolling(7, min_periods=7).mean()
        feat["vpd_mean_7d"] = vpd.rolling(7, min_periods=7).mean()
        feat["is_complete_14d"] = has_obs.rolling(14, min_periods=14).sum() == 14

        # Emit OBSERVED_HISTORY rows for dates that actually exist in st_obs
        for ts, rec in feat.iterrows():
            src = rec["observed_source_used"]
            if not isinstance(src, str) or not src:
                continue
            ref_d = ts.date()
            d_sin, d_cos = _doy_sin_cos(ref_d)
            rows.append(
                {
                    "station_code": str(station_code),
                    "feature_mode": "OBSERVED_HISTORY",
                    "ref_date": ref_d,
                    "target_date": ref_d,
                    "observed_source_used": src,
                    "precip_sum_1d": _sanitized_nonneg(rec["precip_sum_1d"]),
                    "precip_sum_3d": _sanitized_nonneg(rec["precip_sum_3d"]),
                    "precip_sum_7d": _sanitized_nonneg(rec["precip_sum_7d"]),
                    "precip_sum_14d": _sanitized_nonneg(rec["precip_sum_14d"]),
                    "precip_sum_30d": _sanitized_nonneg(rec["precip_sum_30d"]),
                    "dry_spell_days": _sanitized_int(rec["dry_spell_days"]),
                    "water_balance_1d": _sanitized_float(rec["water_balance_1d"]),
                    "water_balance_7d": _sanitized_float(rec["water_balance_7d"]),
                    "water_balance_14d": _sanitized_float(rec["water_balance_14d"]),
                    "onshore_wind_mean_3d": _sanitized_float(rec["onshore_wind_mean_3d"]),
                    "onshore_wind_mean_7d": _sanitized_float(rec["onshore_wind_mean_7d"]),
                    "wind_max_3d": _sanitized_nonneg(rec["wind_max_3d"]),
                    "msl_anomaly_7d": _sanitized_float(rec["msl_anomaly_7d"]),
                    "temp_max_7d_mean": _sanitized_float(rec["temp_max_7d_mean"]),
                    "vpd_mean_7d": _sanitized_nonneg(rec["vpd_mean_7d"]),
                    "fc_precip_sum_mm": None,
                    "fc_precip_sum_to_target_mm": None,
                    "fc_temp_max_c": None,
                    "fc_et0_sum_mm": None,
                    "fc_wind_speed_max_ms": None,
                    "fc_onshore_wind_mean_ms": None,
                    "fc_msl_pressure_mean_hpa": None,
                    "doy_sin": d_sin,
                    "doy_cos": d_cos,
                    "is_complete_14d": bool(rec["is_complete_14d"]),
                }
            )

        # Emit ASOF_FORECAST rows using observed history strictly <= issue_date - 1d
        st_fc = fc_by_station.get(str(station_code))
        if st_fc is None or st_fc.empty:
            continue

        for issue_d, grp in st_fc.groupby("issue_date"):
            anchor_ts = pd.Timestamp(issue_d - timedelta(days=1))
            if anchor_ts in feat.index and isinstance(feat.loc[anchor_ts, "observed_source_used"], str):
                hist = feat.loc[anchor_ts]
                obs_src = str(hist["observed_source_used"])
                is_14 = bool(hist["is_complete_14d"])
            else:
                hist = None
                # Fallback to most recent observed source strictly before issue_d if anchor day missing
                prior = st_obs[st_obs["obs_date"] < issue_d]
                obs_src = str(prior.iloc[-1]["source_code"]) if not prior.empty else "OPENMETEO_FORECAST_PAST"
                is_14 = False

            grp = grp.sort_values("target_date")
            # Cumulative forecast rainfall from issue_date up to each target_date
            cum_fc_precip = 0.0
            cum_valid = True
            for _, frow in grp.iterrows():
                tgt_d = frow["target_date"]
                lead = (tgt_d - issue_d).days
                if lead < 0 or lead > 16:
                    continue
                fp = _sanitized_nonneg(frow.get("precip_sum_mm"))
                if fp is None:
                    cum_valid = False
                else:
                    cum_fc_precip += fp
                d_sin, d_cos = _doy_sin_cos(tgt_d)
                rows.append(
                    {
                        "station_code": str(station_code),
                        "feature_mode": "ASOF_FORECAST",
                        "ref_date": issue_d,
                        "target_date": tgt_d,
                        "observed_source_used": obs_src,
                        "precip_sum_1d": _sanitized_nonneg(hist["precip_sum_1d"]) if hist is not None else None,
                        "precip_sum_3d": _sanitized_nonneg(hist["precip_sum_3d"]) if hist is not None else None,
                        "precip_sum_7d": _sanitized_nonneg(hist["precip_sum_7d"]) if hist is not None else None,
                        "precip_sum_14d": _sanitized_nonneg(hist["precip_sum_14d"]) if hist is not None else None,
                        "precip_sum_30d": _sanitized_nonneg(hist["precip_sum_30d"]) if hist is not None else None,
                        "dry_spell_days": _sanitized_int(hist["dry_spell_days"]) if hist is not None else None,
                        "water_balance_1d": _sanitized_float(hist["water_balance_1d"]) if hist is not None else None,
                        "water_balance_7d": _sanitized_float(hist["water_balance_7d"]) if hist is not None else None,
                        "water_balance_14d": _sanitized_float(hist["water_balance_14d"]) if hist is not None else None,
                        "onshore_wind_mean_3d": _sanitized_float(hist["onshore_wind_mean_3d"]) if hist is not None else None,
                        "onshore_wind_mean_7d": _sanitized_float(hist["onshore_wind_mean_7d"]) if hist is not None else None,
                        "wind_max_3d": _sanitized_nonneg(hist["wind_max_3d"]) if hist is not None else None,
                        "msl_anomaly_7d": _sanitized_float(hist["msl_anomaly_7d"]) if hist is not None else None,
                        "temp_max_7d_mean": _sanitized_float(hist["temp_max_7d_mean"]) if hist is not None else None,
                        "vpd_mean_7d": _sanitized_nonneg(hist["vpd_mean_7d"]) if hist is not None else None,
                        "fc_precip_sum_mm": fp,
                        "fc_precip_sum_to_target_mm": cum_fc_precip if cum_valid else None,
                        "fc_temp_max_c": _sanitized_float(frow.get("temp_max_c")),
                        "fc_et0_sum_mm": _sanitized_nonneg(frow.get("et0_sum_mm")),
                        "fc_wind_speed_max_ms": _sanitized_nonneg(frow.get("wind_speed_max_ms")),
                        "fc_onshore_wind_mean_ms": _sanitized_float(frow.get("onshore_wind_mean_ms")),
                        "fc_msl_pressure_mean_hpa": _sanitized_float(frow.get("msl_pressure_mean_hpa")),
                        "doy_sin": d_sin,
                        "doy_cos": d_cos,
                        "is_complete_14d": is_14,
                    }
                )

    return rows
