"""Station label selection and frozen evaluation cohorts for daily EC."""

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
import hashlib
from io import BytesIO
import json
import math
from pathlib import Path

import pandas as pd

from backend.paths import DATA_ROOT

ROOT = DATA_ROOT
EC_FILE = ROOT / "data/derived/ec_unified_20261129/ec_unified.csv"
HOLDOUT_FILE = ROOT / "data/holdout/daily_ec_holdout_20261129.json"
VAM_GIONG_HOLDOUT_FILE = ROOT / "data/holdout/daily_ec_holdout_vam_giong_20261129.json"
PEAK_AGGREGATIONS = ("tidal_peak_am", "tidal_peak_pm")
LABEL_COLUMNS = ["station", "observation_date", "ec_mS_m"]
DAILY_REGISTRY = ROOT / "data/models/daily_registry.json"
HORIZONS = (1, 3, 7)
FEATURES = ("ec_t", "ec_mean_3d", "tide_range_target", "kratie_q_7d", "tanchau_wl_t1",
            "wind_max_t", "msl_t", "vamkenh_wl_t1", "so_offshore_t1")
V2_FEATURES = ("ec_last_published", "ec_age_days", *FEATURES[2:])
EXTERNAL = ROOT / "data/external"
TIDE_DAILY = EXTERNAL / "fes2022b_mouths_20261129/cua_tieu_daily_range.csv"
INPUTS = {
    "tide": EXTERNAL / "fes2022b_mouths_20261129/hourly_tide.csv",
    "kratie": EXTERNAL / "mrc_kratie_discharge_20261029/014901_Discharge_Calculated daily discharge_22a8130e.csv",
    "tanchau": EXTERNAL / "tien_manual_2024_2026_20261029/019803_Water_Level_Manual_3bd17f3a_daily.csv",
    "weather": EXTERNAL / "openmeteo_cuatieu_daily_20261129/daily.csv",
    "vamkenh": EXTERNAL / "mrc_vamkenh_wl_2024_2026_20261129/water_level_daily.csv",
    "sea": EXTERNAL / "copernicus_marine_cuatieu_20261129/daily.csv",
}


@dataclass(frozen=True)
class Split:
    train: tuple[str, str]
    evaluation: tuple[str, str]
    role: str
    gate_eligible: bool


STATION_SPLITS = {
    "RACH_MUONG": Split(("2025-02-01", "2025-05-31"), ("2025-11-01", "2026-05-31"), "primary", True),
    "VAM_KENH": Split(("2025-11-01", "2025-12-31"), ("2026-01-01", "2026-02-28"), "exploratory", False),
}
VAM_GIONG_SPLIT = {
    "VAM_GIONG": Split(("2025-02-01", "2025-05-31"), ("2025-11-01", "2026-05-31"), "exploratory", False),
}
DAILY_STATIONS = set(STATION_SPLITS) | set(VAM_GIONG_SPLIT)


def daily_labels(frame: pd.DataFrame) -> pd.DataFrame:
    chosen = frame[frame.aggregation.isin(PEAK_AGGREGATIONS) & frame.station.isin(DAILY_STATIONS)]
    return chosen.groupby(LABEL_COLUMNS[:2], as_index=False, sort=True).ec_mS_m.max()


def label_hash(part: pd.DataFrame) -> str:
    ordered = part.sort_values(LABEL_COLUMNS[:2])[LABEL_COLUMNS]
    canonical_csv = ordered.to_csv(index=False, float_format="%.17g", lineterminator="\n")
    return hashlib.sha256(canonical_csv.encode("utf-8")).hexdigest()


def snapshot(labels: pd.DataFrame, splits=STATION_SPLITS) -> dict:
    if labels.duplicated(LABEL_COLUMNS[:2]).any():
        raise ValueError("Duplicate station dates in holdout label table")
    cohorts = {}
    held = []
    for name, split in splits.items():
        station_labels = labels[labels.station.eq(name)]
        train = station_labels[station_labels.observation_date.between(*split.train)]
        evaluation = station_labels[station_labels.observation_date.between(*split.evaluation)]
        if evaluation.empty:
            raise ValueError(f"Empty holdout for {name}")
        held.append(evaluation)
        cohorts[name] = {"train_period": list(split.train), "evaluation_period": list(split.evaluation),
                         "role": split.role, "gate_eligible": split.gate_eligible, "n_train_days": len(train),
                         "n_evaluation_days": len(evaluation), "sha256": label_hash(evaluation)}
    return {"schema_version": 1,
            "target": "Maximum daily reported tidal peak from tidal_peak_am or tidal_peak_pm, converted to mS/m",
            "hash_schema": "UTF-8 CSV, LF, header, station then observation_date, float %.17g",
            "stations": cohorts, "sha256_all_evaluation_rows": label_hash(pd.concat(held, ignore_index=True))}


def freeze_holdout(labels: pd.DataFrame, path: Path = HOLDOUT_FILE, splits=STATION_SPLITS) -> dict:
    manifest = {**snapshot(labels, splits), "frozen_at_utc": datetime.now(timezone.utc).isoformat()}
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(manifest, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    return manifest


def check_holdout(labels: pd.DataFrame, path: Path = HOLDOUT_FILE, splits=STATION_SPLITS) -> dict:
    frozen = json.loads(path.read_text(encoding="utf-8"))
    current = snapshot(labels, splits)
    if any(frozen.get(key) != value for key, value in current.items()):
        raise ValueError("Daily EC holdout or split differs from the frozen manifest")
    return frozen


class PeakHistory:
    def __init__(self, source: pd.DataFrame):
        self.by_station_day = {key: tuple(zip(part.available_day, part.ec_mS_m))
                               for key, part in source.groupby(["station", "observation_date"])}

    def latest(self, station: str, issue: str) -> dict | None:
        for name, observed in sorted(self.by_station_day, reverse=True):
            if name == station and observed <= issue:
                candidates = [(value, available) for available, value in self.by_station_day[(name, observed)]
                              if available and available <= issue and math.isfinite(value)]
                if candidates:
                    value, available = max(candidates)
                    return {"ec_last_published": float(value), "observation_date": observed,
                            "available_day": available,
                            "ec_age_days": (date.fromisoformat(issue) - date.fromisoformat(observed)).days}
        return None

    def value(self, station: str, observed: str, issue: str) -> float | None:
        if observed > issue:
            return None
        candidates = self.by_station_day.get((station, observed), ())
        return max((float(value) for available, value in candidates if available and available <= issue), default=None)


def published_peaks(frame: pd.DataFrame):
    peaks = frame[frame.station.isin(DAILY_STATIONS) & frame.aggregation.isin(PEAK_AGGREGATIONS)].copy()
    peaks["available_day"] = ""
    paths = []
    for relative, part in peaks.groupby("source_file"):
        path = (ROOT / relative).resolve()
        if not path.is_relative_to(EXTERNAL):
            continue
        if not path.is_file():
            continue
        source = pd.read_csv(path, dtype=str, keep_default_na=False)
        if "available_at" not in source:
            continue
        paths.append(path)
        lookup = pd.to_datetime(source.available_at.str[:10], format="%Y-%m-%d", errors="coerce")
        days = lookup.dt.strftime("%Y-%m-%d").fillna("").to_dict()
        peaks.loc[part.index, "available_day"] = (part.source_row - 2).map(days).fillna("")
    return PeakHistory(peaks), paths


def indexed_values(frame: pd.DataFrame, date_col: str, value_col: str) -> dict:
    return frame.dropna(subset=[value_col]).groupby(date_col)[value_col].mean().astype(float).to_dict()


def tide_daily_ranges(path: Path) -> pd.Series:
    tide = pd.read_csv(path, usecols=["station_id", "observation_time", "value"])
    tide = tide[tide.station_id.eq("FES_CUA_TIEU")].assign(date_local=lambda f: f.observation_time.str[:10])
    extents = tide.groupby("date_local").value.agg(["max", "min", "count"])
    return (extents["max"] - extents["min"]).loc[extents["count"].eq(24)].rename("tide_range_cm")


class DailyFeatures:
    def __init__(self, ec: pd.DataFrame, version: str = "v1"):
        if version not in ("v1", "v2"):
            raise ValueError("Unsupported daily feature version")
        self.version = version
        self.peaks, publication_paths = published_peaks(ec)
        self.paths = list(dict.fromkeys([EC_FILE, *publication_paths, *(p for p in INPUTS.values() if p.is_file())]))
        if TIDE_DAILY.is_file():
            self.paths.append(TIDE_DAILY)
            tide = pd.read_csv(TIDE_DAILY, float_precision="round_trip").set_index("date_local")
            self.tide = tide.tide_range_cm.to_dict()
        else:
            self.tide = tide_daily_ranges(INPUTS["tide"]).to_dict()
        kratie = pd.read_csv(INPUTS["kratie"], usecols=["observed_at", "value"])
        self.kratie = indexed_values(kratie.assign(day=kratie.observed_at.str[:10]), "day", "value")
        levels = pd.read_csv(INPUTS["tanchau"])
        self.tanchau = indexed_values(levels, "date_local", "level_mean_m")
        weather = pd.read_csv(INPUTS["weather"])
        self.wind = indexed_values(weather, "date_local", "wind_speed_10m_max")
        self.pressure = indexed_values(weather, "date_local", "pressure_msl_mean")
        self.features = list((V2_FEATURES if version == "v2" else FEATURES)[:7])
        self.vamkenh, self.sea = {}, {}
        if INPUTS["vamkenh"].exists():
            data = pd.read_csv(INPUTS["vamkenh"])
            self.vamkenh = indexed_values(data, "date_local", "level_mean_m")
            self.features.append("vamkenh_wl_t1")
        if INPUTS["sea"].exists():
            data = pd.read_csv(INPUTS["sea"])
            data = data[data.point_id.eq("CUA_TIEU") & data.variable.eq("so")]
            if not data.empty:
                self.sea = indexed_values(data, "date_local", "value")
                self.features.append("so_offshore_t1")

    def row(self, station: str, issue: date, h: int) -> dict:
        day = issue.isoformat()
        previous = (issue - timedelta(days=1)).isoformat()
        recent = [self.peaks.value(station, (issue - timedelta(days=i)).isoformat(), day) for i in range(3)]
        flows = [self.kratie.get((issue - timedelta(days=i)).isoformat()) for i in range(1, 8)]
        features = {"ec_t": recent[0], "ec_mean_3d": mean_complete(recent),
                    "tide_range_target": self.tide.get((issue + timedelta(days=h)).isoformat()),
                    "kratie_q_7d": mean_complete(flows), "tanchau_wl_t1": self.tanchau.get(previous),
                    "wind_max_t": self.wind.get(day), "msl_t": self.pressure.get(day),
                    "vamkenh_wl_t1": self.vamkenh.get(previous), "so_offshore_t1": self.sea.get(previous)}
        if self.version == "v2":
            latest = self.peaks.latest(station, day) or {}
            features.update({name: latest.get(name) for name in V2_FEATURES[:2]})
        return {key: features[key] for key in self.features}


def mean_complete(values: list[float | None]) -> float | None:
    if any(x is None or not math.isfinite(x) for x in values):
        return None
    return sum(values) / len(values)


def climatology(train: pd.DataFrame, prediction_dates):
    import numpy as np

    day_of_year = pd.to_datetime(train.target_date).dt.dayofyear.to_numpy()
    values = train.actual.to_numpy()
    result = []
    for day in pd.to_datetime(prediction_dates).dt.dayofyear:
        delta = abs(day_of_year - day)
        indices = np.argsort(np.minimum(delta, 366 - delta), kind="stable")[:14]
        result.append(float(np.median(values[indices])))
    return np.asarray(result)


@lru_cache(maxsize=2)
def feature_table(version="v1") -> DailyFeatures:
    return DailyFeatures(pd.read_csv(EC_FILE), version)


def build_features(station: str, issue_date: str, h: int, version="v1", as_of_utc: datetime | None = None) -> dict:
    if station not in DAILY_STATIONS or h not in HORIZONS:
        raise ValueError("Unknown daily station or forecast horizon")
    if as_of_utc is not None:
        from scripts.live.features import build_live_features
        return build_live_features(station, issue_date, h, as_of_utc, version)[0]
    return feature_table(version).row(station, date.fromisoformat(issue_date), h)


def daily_registry(registry_path: Path = DAILY_REGISTRY) -> dict:
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    if registry.get("schema_version") != 1:
        raise ValueError("Unsupported daily model registry schema")
    return registry["models"]


def checked_artifact(path: Path, expected: str) -> bytes:
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != expected:
        raise ValueError("Daily artifact SHA-256 mismatch")
    return payload


def load_daily_model(station: str, registry_path: Path | None = None) -> tuple[dict, dict]:
    import joblib
    import sklearn

    entry = daily_registry(registry_path or DAILY_REGISTRY)[station]
    manifest = json.loads(checked_artifact(ROOT / entry["manifest_path"], entry["manifest_sha256"]))
    if manifest.get("station") != station or manifest.get("sklearn_version") != sklearn.__version__:
        raise ValueError("Daily model manifest station or scikit-learn version mismatch")
    allowed = V2_FEATURES if manifest.get("feature_version") == "v2" else FEATURES
    if not set(manifest.get("feature_order", ())) <= set(allowed):
        raise ValueError("Daily model feature mismatch")
    return joblib.load(BytesIO(checked_artifact(ROOT / entry["model_path"], entry["model_sha256"]))), manifest
