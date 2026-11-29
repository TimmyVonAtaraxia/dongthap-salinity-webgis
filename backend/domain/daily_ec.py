"""Station label selection and frozen evaluation cohorts for daily EC."""

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
EC_FILE = ROOT / "data/derived/ec_unified_20261129/ec_unified.csv"
HOLDOUT_FILE = ROOT / "data/holdout/daily_ec_holdout_20261129.json"
PEAK_AGGREGATIONS = ("tidal_peak_am", "tidal_peak_pm")
LABEL_COLUMNS = ["station", "observation_date", "ec_mS_m"]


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


def daily_labels(frame: pd.DataFrame) -> pd.DataFrame:
    chosen = frame[frame.aggregation.isin(PEAK_AGGREGATIONS) & frame.station.isin(STATION_SPLITS)]
    return chosen.groupby(LABEL_COLUMNS[:2], as_index=False, sort=True).ec_mS_m.max()


def label_hash(part: pd.DataFrame) -> str:
    ordered = part.sort_values(LABEL_COLUMNS[:2])[LABEL_COLUMNS]
    canonical_csv = ordered.to_csv(index=False, float_format="%.17g", lineterminator="\n")
    return hashlib.sha256(canonical_csv.encode("utf-8")).hexdigest()


def snapshot(labels: pd.DataFrame) -> dict:
    if labels.duplicated(LABEL_COLUMNS[:2]).any():
        raise ValueError("Duplicate station dates in holdout label table")
    cohorts = {}
    held = []
    for name, split in STATION_SPLITS.items():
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


def freeze_holdout(labels: pd.DataFrame, path: Path = HOLDOUT_FILE) -> dict:
    manifest = {**snapshot(labels), "frozen_at_utc": datetime.now(timezone.utc).isoformat()}
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(manifest, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    return manifest


def check_holdout(labels: pd.DataFrame, path: Path = HOLDOUT_FILE) -> dict:
    frozen = json.loads(path.read_text(encoding="utf-8"))
    current = snapshot(labels)
    if any(frozen.get(key) != value for key, value in current.items()):
        raise ValueError("Daily EC holdout or split differs from the frozen manifest")
    return frozen
