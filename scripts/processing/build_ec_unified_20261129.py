"""Build the unified EC table without modifying any source file."""

from collections import Counter
import csv
from datetime import date, datetime, timezone
from hashlib import file_digest
import json
import math
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfo

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
# Frozen version: provenance columns keep the pre-refactor paths (backend/paths.py recorded_path).
from backend.paths import recorded_path, resolve, source_dir  # noqa: E402

from scripts.processing.build_enrichment_metadata_20261129 import station_key
from scripts.utilities.salinity_ec import convert_frame, pss78_ec25

OUT = ROOT / "data/derived/ec_unified_20261129"
EXTERNAL = ROOT / "data/external"
STATIONS = ROOT / "data/metadata/station_master_v2.csv"
AUDIT = ROOT / "outputs/data_quality/enrichment_time_audit_20261129/time_audit.csv"
TZ = ZoneInfo("Asia/Ho_Chi_Minh")
DRY_BULLETINS = "tiengiang_dry_bulletins_20261129"
DRY_NOTICES = "tiengiang_dry_notices_20261129"
WET = "new_data_search_20261029"
SOURCES = {
    DRY_BULLETINS: "observed_salinity.csv",
    DRY_NOTICES: "observed_salinity.csv",
    "odm_salinity_20261129": "period_maxima.csv",
    "nchmf_salinity_20261129": "observed_salinity.csv",
}
AGGREGATIONS = {
    "source_unspecified": "sample",
    "tidal_peak_sáng": "tidal_peak_am",
    "tidal_peak_chiều": "tidal_peak_pm",
    "spot_07h": "at_07h",
    "reported_max_to_morning": "max_to_morning",
    "period_max": "period_max",
    "PEAK_MORNING_TIDE": "tidal_peak_am",
    "PEAK_AFTERNOON_TIDE": "tidal_peak_pm",
    "PEAK_EVENING_TIDE": "tidal_peak_pm",
    "AT_0700": "at_07h",
    "FIXED_07H00": "at_07h",
    "MORNING_0700": "at_07h",
}
FIELDS = ("station", "observation_date", "observation_time_local", "aggregation",
          "ec_mS_m", "source_id", "source_file", "source_row")
DEDUP = ["station", "observation_date", "aggregation", "_rounded"]
CLOCK = re.compile(r"(?<!\d)(\d{1,2})(?:[hH:](\d{2})|[hH]\b)(?!\d)")
CELL = re.compile(r"[+-]?\d+(?:[.,]\d+)?(?:\s*\([^)]*\))?")


def sha(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def read_rows(path: Path):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        yield from enumerate(csv.DictReader(stream), 2)


def parse_clock(text: str) -> str:
    match = CLOCK.search(text)
    if match is None:
        return ""
    hour, minute = int(match[1]), int(match[2] or 0)
    return f"{hour:02}:{minute:02}" if 0 <= hour < 24 and 0 <= minute < 60 else ""


def observation_date(timestamp: str, audit: dict | None = None) -> tuple[str, str]:
    if audit:
        flag = audit["audit_flag"]
        if flag == "YEAR_SUSPECT":
            timestamp = audit["corrected_observation_date"]
            if not timestamp:
                return "", flag
        if flag == "AVAILABLE_BEFORE_OBSERVATION":
            return "", flag
    try:
        return date.fromisoformat(timestamp[:10]).isoformat(), ""
    except ValueError:
        return "", "OBSERVATION_TIME_MISSING"


def input_files() -> list[tuple[str, Path]]:
    raw = ROOT / "data/raw/observations/mrc_conductivity"
    sources = [("mrc_raw", path) for path in sorted(raw.glob("Conductivity.Water Quality@*.csv"))]
    sources += [("mrc_inventory_20261129", source_dir("mrc_inventory_20261129") / "observations.csv")]
    sources += [(source, source_dir(source) / name) for source, name in SOURCES.items()
                if source != "nchmf_salinity_20261129" or (source_dir(source) / name).is_file()]
    wet_manifest = source_dir(WET) / "official_tiengiang_salinity_manifest.json"
    wet = resolve(json.loads(wet_manifest.read_text(encoding="utf-8"))["output"]).resolve()
    if wet.parent != wet_manifest.parent:
        raise ValueError("Unexpected wet season source path")
    return sources + [(WET, wet)]


def read_source(source: str, path: Path, aliases: dict, audits: dict) -> list:
    entries = []
    for line, row in read_rows(path):
        raw_mrc = source == "mrc_raw"
        inventory_mrc = source == "mrc_inventory_20261129"
        if inventory_mrc and row["parameter"] != "Conductivity":
            continue
        if raw_mrc:
            station_id = "MRC_" + row["Station Code"]
            observed, value, unit = row["Timestamp (UTC+07:00)"], row["Value"], row["Unit"]
            clock, aggregation = "", "sample"
            if len(observed) > 10:
                local = datetime.fromisoformat(observed).astimezone(TZ)
                observed = local.date().isoformat()
                if local.hour or local.minute:
                    clock = local.strftime("%H:%M")
        elif source == WET:
            station_id = row["station_code"]
            observed = row["local_datetime_assumed"]
            value, unit = row["salinity_observed_g_l"], row["salinity_unit"]
            clock = parse_clock(observed[10:])
            aggregation = AGGREGATIONS.get(row["measurement_regime"], "at_07h" if clock == "07:00" else "")
        else:
            station_id = row["station_id"]
            observed, value, unit = row["observation_time"], row["value"], row["unit"]
            clock = parse_clock(row.get("source_time_text") or row.get("raw_cell", ""))
            if inventory_mrc:
                if "T" in observed:
                    local = datetime.fromisoformat(observed).astimezone(TZ)
                    observed = local.date().isoformat()
                    if local.hour or local.minute:
                        clock = local.strftime("%H:%M")
            aggregation = AGGREGATIONS.get(row["aggregation_type"], "")
            if aggregation == "at_07h" and not clock:
                clock = "07:00"
        observed, reason = observation_date(observed, audits.get((source, line)))
        raw_cell = row.get("raw_cell", "")
        if (row.get("parameter") == "salinity" and raw_cell
                and source != "bulletins_2016_2020_20261129"
                and CELL.fullmatch(raw_cell.strip()) is None):
            reason = reason or "MISSING_VALUE"
        reason = reason or ("" if aggregation else "AGGREGATION_UNKNOWN")
        station = aliases.get(station_id, "TAN_CHAU" if station_id == "MRC_019803" else station_key(station_id))
        entries.append({
            "station": station, "observation_date": observed, "observation_time_local": clock,
            "aggregation": aggregation, "source_id": source, "source_file": recorded_path(path),
            "source_row": line, "value": value, "unit": unit, "raw_cell": raw_cell,
            "reject_reason": reason, "is_mrc": raw_mrc or inventory_mrc,
            "available_at": row.get("available_at", "unknown"),
        })
    return entries


def build(out_dir: Path, inputs: list[tuple[str, Path]] | None = None,
          source_id: str = "ec_unified_20261129", use_role: str | None = None) -> dict:
    out_dir.mkdir(parents=True, exist_ok=True)
    aliases = {r["source_station_id"]: r["canonical_station"] for _, r in read_rows(STATIONS)}
    audits = {(r["input_dataset"], int(r["source_row"])): r for _, r in read_rows(AUDIT)}
    inputs = input_files() if inputs is None else inputs
    all_rows = pd.DataFrame([row for source, path in inputs for row in read_source(source, path, aliases, audits)])
    accepted_candidates = all_rows[all_rows.reject_reason.eq("")]
    dropped = all_rows[all_rows.reject_reason.ne("")]
    reported, bad_salinity = convert_frame(accepted_candidates[~accepted_candidates.is_mrc])
    conductivity = accepted_candidates[accepted_candidates.is_mrc].copy()
    values = pd.to_numeric(conductivity.value, errors="coerce")
    supported = conductivity.unit.isin(["mS/m", "µS/cm", "μS/cm"])
    valid = supported & values.ge(0) & ~values.isin([math.inf, -math.inf])
    conductivity["ec_mS_m"] = values.where(conductivity.unit.eq("mS/m"), values / 10)
    invalid = conductivity.loc[~valid].copy()
    invalid["reject_reason"] = "MISSING_VALUE"
    invalid.loc[values.lt(0) & supported, "reject_reason"] = "NEGATIVE"
    invalid.loc[~supported, "reject_reason"] = "UNIT_NOT_CONVERTIBLE"
    rejected = pd.concat([dropped, bad_salinity, invalid]).sort_index()
    accepted = pd.concat([reported, conductivity.loc[valid]]).sort_index()
    accepted["_rounded"] = accepted.ec_mS_m.round(1)
    accepted = accepted.sort_values("available_at", kind="stable")
    # Input order provides source priority, availability breaks ties within a source.
    priority = {source: index for index, source in enumerate(dict.fromkeys(s for s, _ in inputs))}
    accepted["_priority"] = accepted.source_id.map(priority)
    accepted = accepted.sort_values("_priority", kind="stable")
    kept = accepted.drop_duplicates(DEDUP)
    duplicates = accepted[accepted.duplicated(DEDUP)].merge(
        kept[DEDUP + ["source_id"]].rename(columns={"source_id": "kept_source_id"}),
        on=DEDUP, how="left", validate="many_to_one",
    )
    assert len(all_rows) == len(kept) + len(rejected) + len(duplicates)
    kept = kept.sort_values(["station", "observation_date", "aggregation", "source_row"])
    kept.to_csv(out_dir / "ec_unified.csv", columns=FIELDS, index=False, lineterminator="\n")
    rejected.to_csv(out_dir / "rejected.csv", index=False, lineterminator="\n")
    duplicates.to_csv(out_dir / "duplicates.csv", columns=[*FIELDS, "kept_source_id"],
                      index=False, lineterminator="\n")
    sensitivity = []
    reported_stations = kept[~kept.is_mrc].station.unique()
    for station in sorted(reported_stations):
        for level in (1, 4, 10, 19):
            sensitivity.append({"station": station, "reference_salinity_g_L": level,
                                "linear_ec_mS_m": level / 0.0064, "pss78_ec25_mS_m": pss78_ec25(level)})
    pd.DataFrame(sensitivity).to_csv(out_dir / "sensitivity_pss78.csv", index=False, lineterminator="\n")
    cover = {name: {"rows": len(part), "first": part.observation_date.min(), "last": part.observation_date.max()}
             for name, part in kept.groupby("station")}
    output_names = ("ec_unified.csv", "rejected.csv", "duplicates.csv", "sensitivity_pss78.csv")
    manifest = {
        "source_id": source_id, "source_url": "project MRC and normalized salinity sources",
        "retrieved_at_utc": datetime.now(timezone.utc).isoformat(), "retrieved_by": "automated ETL script",
        "files": [{"file": name, "url": None, "bytes": (out_dir / name).stat().st_size,
                   "sha256": sha(out_dir / name)} for name in output_names],
        "errors": [], "qa_status": "ROW_ACCOUNTING_PASSED", "available_at": "see source rows",
        "time_zone": "Asia/Ho_Chi_Minh", "license": "subject to each upstream source",
        "unit_evidence": "MRC conductivity as supplied. Reported salinity divided by 0.0064 per plan v2.",
        "source_rows": len(all_rows), "normalized_rows": len(kept), "rejected_rows": len(rejected),
        "separate_sources": {
            "data/external/zenodo_salinity_sections_20261129/sections_long.csv":
                "Interpolated transects indexed by depth and distance, not station time series."
        },
        "duplicate_rows": len(duplicates), "source_counts": dict(Counter(all_rows.source_id)),
        "sha256_inputs": {recorded_path(path): sha(path) for path in
                          dict.fromkeys([STATIONS, AUDIT, *(p for _, p in inputs)])},
        "source_example_rows": kept[list(FIELDS)].head(3).to_dict("records"), "coverage": cover,
    }
    if use_role is not None:
        manifest["use_role"] = use_role
    (out_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


if __name__ == "__main__":
    result = build(OUT)
    print(f"{result['source_rows']} source rows: {result['normalized_rows']} kept, "
          f"{result['rejected_rows']} rejected, {result['duplicate_rows']} duplicates")
