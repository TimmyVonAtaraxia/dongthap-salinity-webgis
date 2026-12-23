"""Shared read-only helpers for the scientific readiness audit.

All inputs are read from the main checkout by absolute path. Nothing here writes
outside the audit worktree.
"""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
import hashlib
import sys

import numpy as np
import pandas as pd

SOURCE = Path(__file__).resolve().parents[2]
WORKTREE = Path(__file__).resolve().parents[2]
OUT = WORKTREE / "outputs/data_quality/data_readiness_audit"
PEAKS = ("tidal_peak_am", "tidal_peak_pm")
THRESHOLD_1GL = 156.25  # 1 g/L / 0.0064
THRESHOLD_4GL = 625.0   # 4 g/L / 0.0064
MAX_AGE_DAYS = 7
HORIZONS = (1, 3, 7)


def utf8_stdout() -> None:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass


def sha256(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def ec_path(version: str = "20261129") -> Path:
    return SOURCE / f"data/derived/ec_unified_{version}/ec_unified.csv"


def load_ec(version: str = "20261129") -> pd.DataFrame:
    return pd.read_csv(ec_path(version))


def dry_season(day: str | date) -> str:
    """Dry season Dec Y .. May Y+1 -> 'Y-(Y+1)'; other months -> 'other_Y'."""
    d = pd.Timestamp(day)
    if d.month == 12:
        return f"{d.year}-{str(d.year + 1)[-2:]}"
    if d.month <= 5:
        return f"{d.year - 1}-{str(d.year)[-2:]}"
    return f"other_{d.year}"


def daily_label_status(ec: pd.DataFrame) -> pd.DataFrame:
    """One row per station-day with any tidal peak: label = max of peaks, status COMPLETE/AM_ONLY/PM_ONLY."""
    peaks = ec[ec.aggregation.isin(PEAKS)]
    grouped = peaks.groupby(["station", "observation_date"])
    out = grouped.agg(label=("ec_mS_m", "max"),
                      has_am=("aggregation", lambda s: "tidal_peak_am" in set(s)),
                      has_pm=("aggregation", lambda s: "tidal_peak_pm" in set(s))).reset_index()
    out["status"] = np.where(out.has_am & out.has_pm, "COMPLETE",
                             np.where(out.has_am, "AM_ONLY", "PM_ONLY"))
    return out


def source_available_days(ec: pd.DataFrame) -> pd.Series:
    """Map each EC row to the publication day (YYYY-MM-DD) recorded in its source file, if any.

    Uses the `available_at` column of the source file at row index source_row - 2 (same
    convention as backend/domain/daily_ec.published_peaks). Missing -> NaN.
    """
    result = pd.Series(np.nan, index=ec.index, dtype=object)
    for relative, part in ec.groupby("source_file"):
        path = SOURCE / relative
        if not path.is_file():
            continue
        try:
            header = pd.read_csv(path, nrows=0, encoding="utf-8-sig").columns
        except Exception:
            continue
        if "available_at" not in header:
            continue
        source = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig", usecols=["available_at"])
        days = pd.to_datetime(source.available_at.str[:10], format="%Y-%m-%d", errors="coerce")
        lookup = days.dt.strftime("%Y-%m-%d").to_dict()
        result.loc[part.index] = (part.source_row - 2).map(lookup).values
    return result


def lag_days(observed: pd.Series, available: pd.Series) -> pd.Series:
    return (pd.to_datetime(available, errors="coerce") - pd.to_datetime(observed, errors="coerce")).dt.days


def published_peaks(ec: pd.DataFrame, fallback_lag: dict[str, int]) -> pd.DataFrame:
    """Peak rows with an available_day: source available_at where present, else obs + fallback lag (p90)."""
    peaks = ec[ec.aggregation.isin(PEAKS)].copy()
    peaks["available_day"] = source_available_days(peaks)
    peaks["available_rule"] = np.where(peaks.available_day.notna(), "source_available_at", "fallback_p90_lag")
    missing = peaks.available_day.isna()
    if missing.any():
        shift = peaks.loc[missing, "aggregation"].map(fallback_lag).fillna(max(fallback_lag.values(), default=1))
        peaks.loc[missing, "available_day"] = (pd.to_datetime(peaks.loc[missing, "observation_date"])
                                               + pd.to_timedelta(shift, unit="D")).dt.strftime("%Y-%m-%d")
    # Same-day publication is legitimate for the AM peak (bulletin D reports AM D and PM D-1);
    # a publication before the observation day is impossible and is floored to the observation day.
    early = pd.to_datetime(peaks.available_day) < pd.to_datetime(peaks.observation_date)
    peaks.loc[early, "available_rule"] = peaks.loc[early, "available_rule"] + "+floor_obs_day"
    peaks.loc[early, "available_day"] = peaks.loc[early, "observation_date"]
    return peaks


class LatestPublished:
    """As-of lookup: latest observation day whose peak was published on or before the issue day."""

    def __init__(self, peaks: pd.DataFrame):
        self.by_station: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray]] = {}
        for station, part in peaks.groupby("station"):
            obs = pd.to_datetime(part.observation_date).values.astype("datetime64[D]")
            avail = pd.to_datetime(part.available_day).values.astype("datetime64[D]")
            self.by_station[station] = (obs, avail, part.ec_mS_m.to_numpy(float))

    def latest(self, station: str, issue: np.datetime64):
        data = self.by_station.get(station)
        if data is None:
            return None
        obs, avail, value = data
        ok = (avail <= issue) & (obs <= issue)
        if not ok.any():
            return None
        newest = obs[ok].max()
        mask = ok & (obs == newest)
        return float(value[mask].max()), int((issue - newest).astype(int))


def usable_pairs(labels: pd.DataFrame, latest: LatestPublished, h: int,
                 max_age: int = MAX_AGE_DAYS) -> pd.DataFrame:
    """Pairs (issue t, target t+h) with COMPLETE target and a published EC aged <= max_age at t."""
    complete = labels[labels.status.eq("COMPLETE")]
    rows = []
    for item in complete.itertuples(index=False):
        target = np.datetime64(item.observation_date, "D")
        issue = target - np.timedelta64(h, "D")
        found = latest.latest(item.station, issue)
        if found is None:
            continue
        value, age = found
        if age > max_age:
            continue
        rows.append({"station": item.station, "issue_date": str(issue), "target_date": item.observation_date,
                     "h": h, "actual": item.label, "ec_last_published": value, "ec_age_days": age})
    return pd.DataFrame(rows, columns=["station", "issue_date", "target_date", "h", "actual",
                                       "ec_last_published", "ec_age_days"])


def longest_gap_days(days: pd.Series) -> int:
    """Largest run of missing calendar days between consecutive present days."""
    values = sorted(pd.to_datetime(pd.Series(days).unique()))
    if len(values) < 2:
        return 0
    diffs = np.diff(np.array(values, dtype="datetime64[D]")).astype(int)
    return int(max(diffs.max() - 1, 0))


def date_add(day: str, n: int) -> str:
    return (date.fromisoformat(day) + timedelta(days=n)).isoformat()
