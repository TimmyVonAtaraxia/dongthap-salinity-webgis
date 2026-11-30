"""Guard a surveyed-riverbed subset against wrong place or datum.

Metadata search is recorded separately.  No generic sea-floor grid is
silently treated as a surveyed Tien River bed.
"""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Iterable

BBOX = (106.0, 9.9, 107.1, 10.6)  # west, south, east, north
POINT_FIELDS = ("lon", "lat", "z_m", "vertical_datum", "survey_date", "source_file")


def clip_points(rows: Iterable[dict], bbox=BBOX) -> list[dict]:
    west, south, east, north = bbox
    return [row for row in rows if west <= float(row["lon"]) <= east and south <= float(row["lat"]) <= north]


def validate_vertical_reference(manifest: dict) -> bool:
    if manifest.get("depth_sign") not in {"positive_down", "positive_up"}:
        raise ValueError("A measured depth sign convention is required")
    if not manifest.get("vertical_datum") or manifest["vertical_datum"] == "unknown":
        raise ValueError("Vertical datum must be verified")
    if not manifest.get("z_definition"):
        raise ValueError("z_m definition must be recorded")
    return True


def write_survey_points(rows: Iterable[dict], path: Path, manifest: dict) -> int:
    validate_vertical_reference(manifest)
    clipped = clip_points(rows)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=POINT_FIELDS)
        writer.writeheader()
        writer.writerows({key: row.get(key, "") for key in POINT_FIELDS} for row in clipped)
    return len(clipped)
