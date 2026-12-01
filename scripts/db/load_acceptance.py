"""Load the independent acceptance database dongthap_gis_acc (WP C).

Default is --dry-run: files are read, hashed and validated, the row accounting is written to
load_report.json, and (when a connection is configured) the target is only read inside a
READ ONLY transaction. --apply writes in one transaction and is idempotent: every insert uses
ON CONFLICT DO NOTHING, so a second run inserts 0 rows.

The script refuses any database other than dongthap_gis_acc, both before connecting (from the
DSN / PGDATABASE) and after connecting (current_database()). Connection settings come from
--dsn or the standard libpq variables (PGHOST, PGPORT, PGUSER, PGDATABASE, PGPASSFILE). It never
reads .env and never asks for a password.

Since migrations 45-48 it also loads station_location_v4 columns, the tide peak event dataset
(ec_peak_events_20261201, one frozen dataset version) and the route structure of routes_v1 plus
the topology review, on the same GRIT network version. A frozen dataset version that is already
complete is reported as ALREADY_LOADED (0 new rows); new data needs a new dataset version.

  python -I -B scripts/db/load_acceptance.py --target dongthap_gis_acc --location-file <csv>
  python -I -B scripts/db/load_acceptance.py --target dongthap_gis_acc --location-file <csv> --apply
"""
import argparse
import csv
from datetime import date, datetime, time, timedelta, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import struct
import sys

sys.dont_write_bytecode = True

ACC_DB = "dongthap_gis_acc"
G_PER_L_PER_MS_M = 0.0064
LOCAL_TZ = timezone(timedelta(hours=7))
WORKTREE = Path(__file__).resolve().parents[2]
# Every default input lives in this acceptance worktree (owner decision 01/12/2026: no implicit
# dependency on the main checkout D:\Study\TLCN or on another worktree).
sys.path.insert(0, str(WORKTREE / "scripts" / "ops"))
import access_guard  # noqa: E402
sys.path.insert(0, str(WORKTREE))
from backend.paths import locate  # noqa: E402
UNIFIED_CODE = "EC_UNIFIED_20261129"
MYTHUAN_CODE = "MRC_MYTHUAN_TIEN_MULTISITE_20261029"
MYTHUAN_SOURCE = "mrc_tien_multisite_20261029"
# Recorded source path (stored in dongthap_gis_acc as source_file); opened through locate().
MYTHUAN_FILE = "data/external/tien_multisite_20261029_verified/019804_Conductivity_Water Quality_4c105414.csv"
GRIT_FILE = "outputs/spatial/grit_delta_network_20261029/grit_lower_mekong_subset.gpkg"
GRIT_CODE = "GRIT_V1_LOWER_MEKONG_SUBSET_20261029"
SNAP_LIMIT_KM = 2.0
MRC_SOURCES = {"mrc_raw", "mrc_inventory_20261129", MYTHUAN_SOURCE}
SALINITY_UNITS = {"g/L", "‰", "PSU", "PSS", "ppt"}
SOURCES = {
    "mrc_raw": ("MRC Time Series Portal, raw conductivity export", "OBSERVED_MRC"),
    "mrc_inventory_20261129": ("MRC Time Series Portal inventory 2015-2023", "OBSERVED_MRC"),
    MYTHUAN_SOURCE: ("MRC conductivity My Thuan, tien_multisite verified export", "OBSERVED_MRC"),
    "tiengiang_dry_bulletins_20261129": ("Thuy loi Tien Giang dry-season bulletins", "REPORTED_BULLETIN"),
    "tiengiang_dry_notices_20261129": ("Thuy loi Tien Giang notices (max to morning)", "REPORTED_BULLETIN"),
    "new_data_search_20261029": ("Thuy loi Tien Giang 09-10/2026 preserved bulletin rows", "REPORTED_BULLETIN"),
    "odm_salinity_20261129": ("Open Development Mekong salinity period maxima", "REPORTED_PERIOD_MAX"),
    "nchmf_salinity_20261129": ("NCHMF southern region salinity bulletins", "REPORTED_PERIOD_MAX"),
}
AGGREGATIONS = {"sample", "at_07h", "tidal_peak_am", "tidal_peak_pm", "max_to_morning", "period_max"}
LOCATION_COLUMNS = ["location_id", "canonical_station", "scope_source_ids", "scope_station_ids",
                    "scope_aggregations", "lat", "lon", "location_kind", "coordinate_quality", "uncertainty_m",
                    "uncertainty_basis", "review_state", "link_status", "link_evidence", "anchor_eligibility",
                    "evidence", "reason", "constraints", "supersedes"]
V4_COLUMNS = ["research_use", "route_condition", "display_allowed", "owner_decision", "derived_from"]
RESEARCH_USE = {"DAILY_ANCHOR_RESEARCH", "PERIOD_MAX_ONLY", "DISPLAY_ONLY", "DISPLAY_ONLY_UNTIL_ROUTE_CONFIRMED",
                "MONTHLY_SAMPLE_ONLY", "NONE"}
PEAK_DIR = WORKTREE / "data/derived/ec_peak_events_20261201"
PEAK_CODE = "EC_PEAK_EVENTS_20261201"
PEAK_FILES = ["tide_peak_event.csv", "event_appearance.csv", "event_revision.csv", "daily_peak_corrected.csv"]
BULLETIN_SOURCE = "tiengiang_dry_bulletins_20261129"
BULLETIN_FILE = "data/external/tiengiang_dry_bulletins_20261129/observed_salinity.csv"
ROUTES_DIR = WORKTREE / "data/spatial/river_network/routes_v1"
TOPOLOGY_DIR = WORKTREE / "outputs/spatial/topology_review_20261201"
RIVER_SYSTEM = ("TIEN", "Tien river system (Song Tien)",
                "routes_v1 CUA_TIEU and CUA_DAI run from the My Thuan terminus to the sea; owner statement "
                "01/12/2026 that a braid station belongs to the Tien river system")
EVENT_FLAGS = {"LABEL_SWITCHED", "AM_PM_DOUBLE_COUNTED", "REVISED", "PARSER_HEADER_SHIFT", "TIME_DEV_GT_6H", "NO_TIME",
               "MALFORMED_CLOCK_TEXT", "BOUNDARY_07H"}
TIME_STATUS = {"INFERRED_HIGH", "INFERRED_LOW", "UNRESOLVED"}
APPEARANCE_KINDS = {"FIRST", "REPUBLISH", "REPUBLISH_COLUMN_SHIFT", "CORRECTION", "BLANK_CELL"}
REVISION_REASONS = {"FIRST_PUBLISHED", "SOURCE_REVISION", "REVISED_AFTER_WINDOW"}
DAILY_STATUS = {"COMPLETE", "INCOMPLETE", "INVALID_PAIR_SPACING", "UNDETERMINED", "NOT_EVENT_RESOLVED"}
REQUIRED_OBJECTS = ["station", "station_location", "station_observation", "river_segment", "v_daily_anchor_strict",
                    "tide_peak_event", "v_observation_analysis", "v_station_location_current_v4",
                    "station_river_association"]
COORDINATE_QUALITY = {"VERIFIED", "APPROXIMATE", "PENDING", "REJECTED", "UNKNOWN"}
REVIEW_STATE = {"APPROVED", "PENDING", "PROPOSED", "REJECTED"}
LINK_STATUS = {"VERIFIED", "PROVISIONAL", "UNVERIFIED", "REJECTED", "NOT_APPLICABLE"}
ANCHOR_ELIGIBILITY = {"STRICT", "RESEARCH_IF_APPROVED", "NONE"}
STATION_KIND = {"offshore_grid_proxy": "OFFSHORE_GRID", "coastal_observation_gauge": "TIDE_GAUGE"}


class GuardError(RuntimeError):
    """Raised when the target is not the acceptance database."""


# ---------------------------------------------------------------- pure helpers (unit tested)

def guard_target(dbname) -> None:
    if dbname != ACC_DB:
        raise GuardError(f"Refusing database {dbname!r}: only {ACC_DB!r} is allowed")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def parse_number(text):
    if text is None:
        return None
    token = str(text).strip().replace(",", ".")
    if token == "":
        return None
    value = float(token)
    if not math.isfinite(value):
        raise ValueError(f"Non-finite value {text!r}")
    return value


def recover_original(ec_ms_m: float) -> float:
    return round(ec_ms_m * G_PER_L_PER_MS_M, 10)


def conversion_fields(is_mrc: bool, source_value, source_unit, ec_ms_m: float) -> dict:
    """Original parameter/value/unit and the conversion rule for one unified row."""
    value = parse_number(source_value)
    if is_mrc:
        if value is None:
            raise ValueError("MRC row without source value cannot be traced")
        if (source_unit or "").strip() != "mS/m":
            raise ValueError(f"Unsupported MRC unit {source_unit!r}")
        if abs(value - ec_ms_m) > 1e-9 * max(1.0, abs(ec_ms_m)):
            raise ValueError(f"MRC source value {value} differs from unified {ec_ms_m}")
        return dict(original_parameter="conductivity", original_value=value, original_value_status="SOURCE_ROW",
                    original_unit="mS/m", conversion_rule="NONE", conversion_factor=None, is_converted=False)
    rule = dict(original_parameter="salinity", conversion_rule="EC_MS_M = SALINITY / 0.0064",
                conversion_factor=G_PER_L_PER_MS_M, is_converted=True)
    if value is None:
        return dict(rule, original_value=recover_original(ec_ms_m), original_value_status="RECOVERED_INVERSE_CONVERSION",
                    original_unit="g/L")
    unit = (source_unit or "").strip()
    if unit not in SALINITY_UNITS:
        raise ValueError(f"Unsupported salinity unit {source_unit!r}")
    if abs(value / G_PER_L_PER_MS_M - ec_ms_m) > 1e-9 * max(1.0, abs(ec_ms_m)):
        raise ValueError(f"Source salinity {value} does not reproduce unified EC {ec_ms_m}")
    return dict(rule, original_value=value, original_value_status="SOURCE_ROW", original_unit=unit)


def source_station_code(source_id: str, row: dict) -> str:
    if source_id == "mrc_raw":
        return "MRC_" + row["Station Code"]
    if source_id == "new_data_search_20261029":
        return row["station_code"]
    if source_id == MYTHUAN_SOURCE:
        return row["site_code"].replace("MRC_VN_", "MRC_")
    return row["station_id"]


def source_value_unit(source_id: str, row: dict):
    if source_id == "mrc_raw":
        return row.get("Value"), row.get("Unit")
    if source_id == "new_data_search_20261029":
        return row.get("salinity_observed_g_l"), row.get("salinity_unit")
    return row.get("value"), row.get("unit")


def source_window(row: dict):
    start, end = (row.get("period_start") or "").strip(), (row.get("period_end") or "").strip()
    return (date.fromisoformat(start) if start else None, date.fromisoformat(end) if end else None)


def time_fields(day: str, clock) -> dict:
    observation_date = date.fromisoformat(day)
    clock = (clock or "").strip() if isinstance(clock, str) else ""
    if not clock:
        return dict(observation_date=observation_date, observation_time=None, time_precision="date_only")
    instant = datetime.combine(observation_date, time.fromisoformat(clock), LOCAL_TZ)
    return dict(observation_date=observation_date, observation_time=instant, time_precision="local_clock_utc7")


def available_at_fields(raw, status):
    text = (raw or "").strip()
    if not text or text.lower() == "unknown":
        return None, "unknown", None
    value = datetime.fromisoformat(text)
    if value.tzinfo is None:
        return value.replace(tzinfo=LOCAL_TZ), "timezone_unknown", text
    return value, "known", text


def idempotency_key(dataset_version_id, row: dict) -> tuple:
    return dataset_version_id, row["source_file"], int(row["source_row"])


def duplicate_keys(dataset_version_id, rows) -> list:
    seen, duplicates = set(), []
    for row in rows:
        key = idempotency_key(dataset_version_id, row)
        if key in seen:
            duplicates.append(key)
        seen.add(key)
    return duplicates


def _split(text) -> list:
    return [part.strip() for part in re.split(r"[;|]", text or "") if part.strip()]


V3_REVIEW_STATE = {"OWNER_APPROVED": "APPROVED", "PROPOSED_FOR_OWNER": "PROPOSED", "NOT_PROPOSED": "PENDING"}
# NONE (no river link) maps to UNVERIFIED, never to NOT_APPLICABLE (which would let a row pass the STRICT test).
V3_LINK_STATUS = {"NONE": "UNVERIFIED"}


def normalise_v3_vocabulary(row: dict) -> dict:
    """Map the owner-decision vocabulary of station_location_v3 onto the acceptance DB vocabulary."""
    out = dict(row)
    out["review_state"] = V3_REVIEW_STATE.get(row.get("review_state", ""), row.get("review_state", ""))
    out["link_status"] = V3_LINK_STATUS.get(row.get("link_status", ""), row.get("link_status", ""))
    return out


def location_file_kind(path: Path) -> str:
    """V3 (contract columns only) or V4 (contract columns plus all five v4 columns)."""
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        header = next(csv.reader(stream), [])
    present = [c for c in V4_COLUMNS if c in header]
    if not present:
        return "V3"
    if len(present) != len(V4_COLUMNS):
        raise ValueError(f"Location file has only part of the v4 columns: {present}")
    return "V4"


def parse_location_csv(path: Path):
    """Validate the station_location_v3 contract (and the v4 columns when present).

    Returns (valid, invalid-with-reasons). The content hash covers the contract columns and, for a
    v4 file, the v4 columns; a v3 file therefore keeps the hash of commit 02f4492.
    """
    kind = location_file_kind(path)
    columns = LOCATION_COLUMNS + (V4_COLUMNS if kind == "V4" else [])
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        missing = [c for c in LOCATION_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"Location file lacks contract columns: {missing}")
        rows = list(enumerate(reader, 2))
    valid, invalid, seen = [], [], set()
    for line, raw in rows:
        reasons = []
        row = normalise_v3_vocabulary({key: (raw.get(key) or "").strip() for key in columns})
        for key, vocabulary in (("coordinate_quality", COORDINATE_QUALITY), ("review_state", REVIEW_STATE),
                                ("link_status", LINK_STATUS), ("anchor_eligibility", ANCHOR_ELIGIBILITY)):
            row[key] = row[key].upper()
            if row[key] not in vocabulary:
                reasons.append(f"BAD_{key.upper()}")
        if not row["location_id"] or not re.fullmatch(r"[A-Za-z0-9_.:-]+", row["location_id"]):
            reasons.append("BAD_LOCATION_ID")
        if not re.fullmatch(r"[A-Za-z0-9_]+", row["canonical_station"]):
            reasons.append("BAD_CANONICAL_STATION")
        if row["location_id"] in seen:
            reasons.append("DUPLICATE_LOCATION_ID")
        seen.add(row["location_id"])
        if not row["location_kind"]:
            reasons.append("MISSING_LOCATION_KIND")
        lat = lon = None
        if bool(row["lat"]) != bool(row["lon"]):
            reasons.append("LAT_LON_PAIR")
        elif row["lat"]:
            try:
                lat, lon = float(row["lat"]), float(row["lon"])
                if not (-90 <= lat <= 90 and -180 <= lon <= 180):
                    reasons.append("COORDINATE_RANGE")
            except ValueError:
                reasons.append("BAD_COORDINATE")
        uncertainty = None
        if row["uncertainty_m"]:
            try:
                uncertainty = float(row["uncertainty_m"])
                if uncertainty < 0:
                    reasons.append("BAD_UNCERTAINTY")
            except ValueError:
                reasons.append("BAD_UNCERTAINTY")
        has_coordinate = lat is not None and lon is not None
        if not has_coordinate and row["coordinate_quality"] in ("VERIFIED", "APPROXIMATE"):
            reasons.append("QUALITY_WITHOUT_COORDINATE")
        if row["anchor_eligibility"] in ("STRICT", "RESEARCH_IF_APPROVED"):
            if not has_coordinate:
                reasons.append("ELIGIBLE_WITHOUT_COORDINATE")
            if row["coordinate_quality"] not in ("VERIFIED", "APPROXIMATE"):
                reasons.append("ELIGIBLE_REQUIRES_VERIFIED_OR_APPROXIMATE")
        if row["anchor_eligibility"] == "STRICT" and row["coordinate_quality"] != "VERIFIED":
            reasons.append("STRICT_REQUIRES_VERIFIED")
        v4 = dict(research_use=None, route_condition=None, display_allowed=None, owner_decision=None,
                  derived_from=None)
        if kind == "V4":
            row["research_use"] = row["research_use"].upper()
            if row["research_use"] not in RESEARCH_USE:
                reasons.append("BAD_RESEARCH_USE")
            if row["display_allowed"].lower() not in ("true", "false"):
                reasons.append("BAD_DISPLAY_ALLOWED")
            if row["research_use"] == "DAILY_ANCHOR_RESEARCH":
                if row["anchor_eligibility"] == "NONE":
                    reasons.append("DAILY_ANCHOR_REQUIRES_ELIGIBILITY")
                if row["review_state"] != "APPROVED":
                    reasons.append("DAILY_ANCHOR_REQUIRES_APPROVAL")
                if not has_coordinate:
                    reasons.append("DAILY_ANCHOR_REQUIRES_COORDINATE")
            v4 = dict(research_use=row["research_use"], route_condition=row["route_condition"] or None,
                      display_allowed=row["display_allowed"].lower() == "true",
                      owner_decision=row["owner_decision"] or None, derived_from=row["derived_from"] or None)
        if reasons:
            invalid.append(dict(line=line, location_id=row["location_id"], reason=";".join(reasons)))
            continue
        content = json.dumps(row, sort_keys=True, ensure_ascii=False)
        valid.append(dict(row, **v4, line=line, lat=lat, lon=lon, uncertainty_m=uncertainty,
                          scope_source_ids=_split(row["scope_source_ids"]),
                          scope_station_ids=_split(row["scope_station_ids"]),
                          scope_aggregations=_split(row["scope_aggregations"]),
                          supersedes=_split(row["supersedes"]),
                          content_sha256=hashlib.sha256(content.encode("utf-8")).hexdigest()))
    return valid, invalid


def location_matches(location: dict, obs: dict) -> bool:
    return (location["canonical_station"] == obs["station"]
            and (not location["scope_source_ids"] or obs["source_id"] in location["scope_source_ids"])
            and (not location["scope_station_ids"] or obs["source_station_code"] in location["scope_station_ids"])
            and (not location["scope_aggregations"] or obs["aggregation"] in location["scope_aggregations"]))


def has_eligible_coordinate(location: dict) -> bool:
    return (location.get("lat") is not None and location.get("lon") is not None
            and location["anchor_eligibility"] != "NONE"
            and location["coordinate_quality"] in ("VERIFIED", "APPROXIMATE")
            and location["review_state"] == "APPROVED"
            and location.get("link_status") != "REJECTED")


def anchor_policies(location: dict, river_link_status) -> set:
    """Same rules as dss_reference.v_observation_eligibility."""
    policies = set()
    if not has_eligible_coordinate(location):
        return policies
    if river_link_status in ("VERIFIED", "PROVISIONAL"):
        policies.add("RESEARCH")
    if (river_link_status == "VERIFIED" and location["anchor_eligibility"] == "STRICT"
            and location["coordinate_quality"] == "VERIFIED"
            and location.get("link_status") in ("VERIFIED", "NOT_APPLICABLE")):
        policies.add("STRICT")
    return policies


def typed_value(values):
    """Single distinct value (rounded to 0.001) or (None, multi_value=True). Never MAX."""
    distinct = {round(v, 3) for v in values}
    if len(distinct) == 1:
        return min(values), False
    return None, len(distinct) > 1


def daily_max_2peaks(am_values, pm_values):
    if not am_values:
        return None, "MISSING_AM"
    if not pm_values:
        return None, "MISSING_PM"
    am, am_multi = typed_value(am_values)
    pm, pm_multi = typed_value(pm_values)
    if am_multi or pm_multi:
        return None, "MULTI_VALUE_PEAK"
    return max(am, pm), "COMPLETE"


def physical_groups(stations, proposals) -> dict:
    """Group stations through VERIFIED proposals only; returns station -> group root."""
    parent = {s: s for s in stations}

    def root(s):
        while parent[s] != s:
            parent[s] = parent[parent[s]]
            s = parent[s]
        return s

    for a, b, status in proposals:
        if status == "VERIFIED":
            ra, rb = root(a), root(b)
            if ra != rb:
                parent[max(ra, rb)] = min(ra, rb)
    return {s: root(s) for s in stations}


def build_aliases(pairs) -> dict:
    aliases = {}
    for code, station in pairs:
        if aliases.setdefault(code, station) != station:
            raise ValueError(f"Source code {code} maps to both {aliases[code]} and {station}")
    return aliases


def uncoordinated(rows, coordinated_stations):
    rows_out = [r for r in rows if r["station"] not in coordinated_stations]
    return len(rows_out), len({r["station"] for r in rows_out})


def reconcile_mythuan(multisite, unified) -> dict:
    """Multisite rows on or after the first unified date must match unified rows by date and value."""
    if not unified:
        return dict(ok=False, overlap_matched=0, overlap_mismatched=0, unmatched_multisite=0,
                    unmatched_unified=0, to_load=[], first_unified_date=None)
    first = min(r["date"] for r in unified)
    by_date = {}
    for r in unified:
        by_date.setdefault(r["date"], []).append(r["value"])
    matched = mismatched = unmatched = 0
    used = set()
    for r in multisite:
        if r["date"] < first:
            continue
        values = by_date.get(r["date"])
        if values is None:
            unmatched += 1
        elif any(abs(v - r["value"]) <= 0.005 for v in values):
            matched += 1
            used.add(r["date"])
        else:
            mismatched += 1
    unmatched_unified = sum(1 for d in by_date if d not in used and
                            not any(m["date"] == d for m in multisite))
    to_load = [r for r in multisite if r["date"] < first]
    ok = mismatched == 0 and unmatched == 0 and unmatched_unified == 0 and matched == len(unified)
    return dict(ok=ok, overlap_matched=matched, overlap_mismatched=mismatched, unmatched_multisite=unmatched,
                unmatched_unified=unmatched_unified, to_load=to_load, first_unified_date=first)


def gpkg_to_wkb(blob: bytes) -> bytes:
    if blob[:2] != b"GP":
        raise ValueError("Not a GeoPackage geometry blob")
    flags = blob[3]
    envelope = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}[(flags >> 1) & 0b111]
    return bytes(blob[8 + envelope:])


def dataset_action(frozen: bool, present: dict, expected: dict) -> str:
    """LOAD for a new or unfrozen version; ALREADY_LOADED for a complete frozen version.

    A frozen version cannot receive rows (migration 46), so an incomplete frozen version is an error
    that needs a new dataset version, never a top-up.
    """
    if not frozen:
        return "LOAD"
    if present == expected:
        return "ALREADY_LOADED"
    raise ValueError(f"Frozen dataset version is incomplete: present {present}, expected {expected}; "
                     "load the data as a new dataset version")


# ---------------------------------------------------------------- tide peak events (pure)

def _local_minute(text):
    text = (text or "").strip()
    return datetime.strptime(text, "%Y-%m-%d %H:%M").replace(tzinfo=LOCAL_TZ) if text else None


def _opt(text):
    text = (text or "").strip()
    return text or None


def _opt_decimal(text):
    from decimal import Decimal

    text = (text or "").strip()
    return Decimal(text) if text else None


def _opt_float(text):
    text = (text or "").strip()
    return float(text) if text else None


def _opt_int(text):
    text = (text or "").strip()
    return int(float(text)) if text else None


def _opt_date(text):
    text = (text or "").strip()
    return date.fromisoformat(text) if text else None


def _bool(text):
    value = (text or "").strip()
    if value not in ("True", "False", "true", "false"):
        raise ValueError(f"Not a boolean: {text!r}")
    return value.lower() == "true"


def _list(text):
    return [part for part in (text or "").split(";") if part]


def parse_event_row(raw: dict) -> dict:
    status = raw["time_status"]
    if status not in TIME_STATUS:
        raise ValueError(f"Unknown time_status {status!r}")
    peak, calendar = _local_minute(raw["peak_time_local"]), _opt_date(raw["calendar_date"])
    if (status == "UNRESOLVED") != (peak is None) or (peak is None) != (calendar is None):
        raise ValueError(f"Event {raw['event_id']}: time_status {status} inconsistent with peak time/date")
    if peak is not None and peak.date() != calendar:
        raise ValueError(f"Event {raw['event_id']}: calendar_date differs from peak time")
    flags = _list(raw["flags"])
    if not set(flags) <= EVENT_FLAGS:
        raise ValueError(f"Event {raw['event_id']}: unknown flags {set(flags) - EVENT_FLAGS}")
    if raw["time_zone"] != "Asia/Ho_Chi_Minh":
        raise ValueError(f"Event {raw['event_id']}: time zone {raw['time_zone']!r}")
    nominal = _local_minute(raw["nominal_time_local"])
    return dict(event_id=raw["event_id"], station=raw["station"], source_id=raw["source_id"], peak_time=peak,
                peak_time_local_text=_opt(raw["peak_time_local"]), nominal_time=nominal,
                nominal_time_local_text=_opt(raw["nominal_time_local"]), time_zone=raw["time_zone"],
                time_method=raw["time_method"], time_dev_h=_opt_decimal(raw["time_dev_h"]), time_status=status,
                calendar_date=calendar, nominal_date=_opt_date(raw["nominal_date"]),
                value_first_published_g_l=_opt_decimal(raw["value_first_published_g_L"]),
                ec_first_published_ms_m=float(raw["ec_first_published_mS_m"]),
                first_seen_article=raw["first_seen_article"],
                first_seen_created_local=datetime.fromisoformat(raw["first_seen_created_local"]),
                first_seen_created_raw=raw["first_seen_created_local"],
                value_latest_g_l=_opt_decimal(raw["value_latest_g_L"]), ec_latest_ms_m=float(raw["ec_latest_mS_m"]),
                latest_article=raw["latest_article"], n_appearances=int(raw["n_appearances"]),
                n_revisions=int(raw["n_revisions"]), n_label_variants=int(raw["n_label_variants"]), flags=flags)


def parse_appearance_row(raw: dict) -> dict:
    kind = raw["appearance_kind"]
    if kind not in APPEARANCE_KINDS:
        raise ValueError(f"Unknown appearance_kind {kind!r}")
    value = _opt_decimal(raw["value_g_L"])
    if (kind == "BLANK_CELL") != (value is None):
        raise ValueError(f"Appearance {raw['event_id']}/{raw['article_id']}: {kind} with value {raw['value_g_L']!r}")
    linked = _opt_int(raw["ec_unified_source_row"])
    return dict(event_id=raw["event_id"], article_id=raw["article_id"], bulletin_column=int(raw["column"]),
                dup_row=int(raw["dup_row"]), source_station_label=raw["station"], raw_cell=raw["raw_cell"],
                value_g_l=value, clock_min=_opt_decimal(raw["clock_min"]),
                created_local=datetime.fromisoformat(raw["created_local"]), created_local_raw=raw["created_local"],
                report_date=date.fromisoformat(raw["report_date"]), label_phase_reparsed=raw["label_phase_reparsed"],
                label_date_reparsed=_opt_date(raw["label_date_reparsed"]),
                parser_aggregation=_opt(raw["parser_aggregation"]),
                parser_label_mismatch=_bool(raw["parser_label_mismatch"]),
                observed_salinity_line=_opt_int(raw["observed_salinity_line"]), ec_unified_source_row=linked,
                ec_unified_aggregation=_opt(raw["ec_unified_aggregation"]),
                ec_unified_observation_date=_opt_date(raw["ec_unified_observation_date"]),
                link_kind=raw["link_kind"], appearance_kind=kind)


def parse_revision_row(raw: dict) -> dict:
    number = int(raw["revision_no"])
    reason = raw["reason"]
    correction_of = _opt(raw["correction_of_article"])
    if reason not in REVISION_REASONS or (number == 1) != (reason == "FIRST_PUBLISHED") \
            or (number == 1) != (correction_of is None):
        raise ValueError(f"Revision {raw['event_id']}#{number}: reason {reason!r}, correction_of {correction_of!r}")
    return dict(event_id=raw["event_id"], revision_no=number, article_id=raw["article_id"],
                created_local=datetime.fromisoformat(raw["created_local"]), created_local_raw=raw["created_local"],
                value_g_l=_opt_decimal(raw["value_g_L"]), ec_ms_m=float(raw["ec_mS_m"]), raw_cell=raw["raw_cell"],
                correction_of_article=correction_of, correction_of_revision_no=number - 1 if number > 1 else None,
                reason=reason)


def parse_label_row(raw: dict) -> dict:
    if raw["status"] not in DAILY_STATUS:
        raise ValueError(f"Unknown daily status {raw['status']!r}")
    return dict(station=raw["station"], label_date=date.fromisoformat(raw["date"]), season=raw["season"],
                status=raw["status"], n_events=int(raw["n_events"]),
                ec_max_first_published_ms_m=_opt_float(raw["ec_max_first_published"]),
                ec_max_latest_ms_m=_opt_float(raw["ec_max_latest"]), event_ids=_list(raw["event_ids"]),
                peak_times=_list(raw["peak_times"]), flags=_list(raw["flags"]))


def verify_manifest_outputs(directory: Path, manifest: dict, names) -> dict:
    """SHA-256 of each named file must equal the manifest output whose key ends with /<name>."""
    out = {}
    for name in names:
        keys = [k for k in manifest.get("outputs", {}) if k == name or k.endswith("/" + name)]
        if len(keys) != 1:
            raise ValueError(f"Manifest has no single output entry for {name}")
        actual = sha256_file(Path(directory) / name)
        if actual != manifest["outputs"][keys[0]]:
            raise ValueError(f"{name} does not match its manifest checksum")
        out[name] = actual
    return out


def _read_dicts(path: Path) -> list:
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def read_peak_events(directory: Path, unified_sha256) -> dict:
    """Read and validate ec_peak_events_20261201 (hashes, vocabularies and references)."""
    from collections import Counter

    directory = Path(directory)
    manifest_path = directory / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files = verify_manifest_outputs(directory, manifest, PEAK_FILES)
    built_on = manifest.get("inputs", {}).get("ec_unified", {}).get("sha256")
    if unified_sha256 and built_on != unified_sha256:
        raise ValueError("Peak events were built on a different ec_unified.csv")
    events = [parse_event_row(r) for r in _read_dicts(directory / "tide_peak_event.csv")]
    appearances = [parse_appearance_row(r) for r in _read_dicts(directory / "event_appearance.csv")]
    revisions = [parse_revision_row(r) for r in _read_dicts(directory / "event_revision.csv")]
    labels = [parse_label_row(r) for r in _read_dicts(directory / "daily_peak_corrected.csv")]
    by_id = {e["event_id"]: e for e in events}
    if len(by_id) != len(events):
        raise ValueError("Duplicate event_id")
    for a in appearances:
        if a["event_id"] not in by_id:
            raise ValueError(f"Appearance of unknown event {a['event_id']}")
        if a["source_station_label"] != by_id[a["event_id"]]["station"]:
            raise ValueError(f"Appearance station differs from event station: {a['event_id']}")
    keys = Counter((a["event_id"], a["article_id"], a["bulletin_column"], a["dup_row"]) for a in appearances)
    if max(keys.values()) > 1:
        raise ValueError("Duplicate appearance key")
    n_app, n_rev = Counter(a["event_id"] for a in appearances), Counter(r["event_id"] for r in revisions)
    numbers = {}
    for r in revisions:
        if r["event_id"] not in by_id:
            raise ValueError(f"Revision of unknown event {r['event_id']}")
        numbers.setdefault(r["event_id"], []).append(r["revision_no"])
    for event_id, event in by_id.items():
        if sorted(numbers.get(event_id, [])) != list(range(1, event["n_revisions"] + 1)):
            raise ValueError(f"Event {event_id}: revisions {numbers.get(event_id)} vs n_revisions {event['n_revisions']}")
        if n_app[event_id] != event["n_appearances"]:
            raise ValueError(f"Event {event_id}: {n_app[event_id]} appearances vs n_appearances {event['n_appearances']}")
    label_events, seen_days = [], set()
    for label in labels:
        key = (label["station"], label["label_date"])
        if key in seen_days:
            raise ValueError(f"Duplicate daily label {key}")
        seen_days.add(key)
        for ordinal, event_id in enumerate(label["event_ids"], 1):
            if event_id not in by_id:
                raise ValueError(f"Daily label {key} references unknown event {event_id}")
            label_events.append(dict(station=label["station"], label_date=label["label_date"], event_id=event_id,
                                     ordinal=ordinal))
    linked = [a["ec_unified_source_row"] for a in appearances if a["ec_unified_source_row"] is not None]
    stats = dict(events=len(events), appearances=len(appearances), revisions=len(revisions), daily_labels=len(labels),
                 label_events=len(label_events),
                 daily_status=dict(Counter(l["status"] for l in labels)),
                 event_flags=dict(Counter(f for e in events for f in e["flags"])),
                 time_status=dict(Counter(e["time_status"] for e in events)),
                 appearance_kinds=dict(Counter(a["appearance_kind"] for a in appearances)),
                 appearances_with_unified_row=len(linked), distinct_unified_rows=len(set(linked)),
                 revisions_after_first=sum(r["revision_no"] > 1 for r in revisions),
                 stations=len({e["station"] for e in events}))
    return dict(events=events, appearances=appearances, revisions=revisions, labels=labels, label_events=label_events,
                manifest=manifest, manifest_path=manifest_path, sha256=sha256_file(manifest_path), files=files,
                built_on_unified_sha256=built_on, stats=stats)


# ---------------------------------------------------------------- routes and river structure (pure)

def parse_membership(text: str) -> list:
    """'CUA_TIEU:MAIN;CUA_DAI:BRAID' -> [(route, membership)]; 'OFF_ROUTE' -> []."""
    text = (text or "").strip()
    if text == "OFF_ROUTE":
        return []
    out = []
    for part in text.split(";"):
        route, _, kind = part.partition(":")
        if not re.fullmatch(r"[A-Z0-9_]+", route) or kind not in ("MAIN", "BRAID"):
            raise ValueError(f"Bad membership token {part!r}")
        out.append((route, kind))
    return out


def resolve_association(memberships: list, within_snap: bool, route_systems: dict) -> dict:
    """Resolved route = MAIN memberships only; a BRAID station is in the river system but not on the route."""
    if not memberships:
        return dict(resolved_route_code="NONE", connectivity_status="OFF_ROUTE", river_system_code=None)
    if not within_snap:
        return dict(resolved_route_code="NONE", connectivity_status="NOT_SNAPPED", river_system_code=None)
    systems = {route_systems[route] for route, _ in memberships}
    if len(systems) != 1:
        raise ValueError(f"Memberships span several river systems: {systems}")
    main = sorted(route for route, kind in memberships if kind == "MAIN")
    if main:
        return dict(resolved_route_code=";".join(main), connectivity_status="ON_ROUTE_MAIN",
                    river_system_code=systems.pop())
    return dict(resolved_route_code="NONE", connectivity_status="ON_BRAID", river_system_code=systems.pop())


def route_review_status(route_code: str, location: dict) -> str:
    """OWNER_ROUTE_CONDITION only when an approved location's route_condition names the route."""
    if location.get("review_state") != "APPROVED":
        return "NOT_REVIEWED"
    condition = (location.get("route_condition") or "").strip()
    if condition == "PENDING_ROUTE_REVIEW":
        return "PENDING_OWNER"
    tokens = {re.sub(r"\(.*\)$", "", token).strip() for token in condition.split(";")}
    return "OWNER_ROUTE_CONDITION" if route_code in tokens else "NOT_REVIEWED"


ROUTE_DECISION_FILE = "data/spatial/river_network/route_decision_20261201/route_decision.csv"


def read_route_decisions(path, route_data: dict, locations: list) -> dict:
    """Owner route decisions (BRAID_PARALLEL research members) checked against the topology review.

    Each decision must name a location of the location file with research_use DAILY_ANCHOR_RESEARCH, a
    route on which the topology review lists the location as BRAID, the reviewed braid (nodes and GRIT
    lines), the GRIT line the location snaps to, and the same projected chainage (+/- 0.001 km)."""
    path = Path(path)
    by_location = {r["location_id"]: r for r in locations}
    membership = {m["location_id"]: m for m in route_data["memberships"]}
    braids = {(b["route"], b["from_node"], b["to_node"]): b for b in route_data["braids"]}
    out = []
    for r in _read_dicts(path):
        loc, m = by_location.get(r["location_id"]), membership.get(r["location_id"])
        where = f"route decision {r['decision_id']}"
        if loc is None or loc.get("research_use") != "DAILY_ANCHOR_RESEARCH":
            raise ValueError(f"{where}: location is not a DAILY_ANCHOR_RESEARCH row of the location file")
        if m is None or (r["route_id"], "BRAID") not in m["routes"]:
            raise ValueError(f"{where}: topology review does not list the location as BRAID on {r['route_id']}")
        braid = braids.get((r["route_id"], int(r["braid_from_node"]), int(r["braid_to_node"])))
        channel = [int(g) for g in r["channel_grit_ids"].split(";")]
        if braid is None or braid["gids"] != channel:
            raise ValueError(f"{where}: braid nodes or channel lines differ from the topology review")
        if m["grit_id"] not in channel:
            raise ValueError(f"{where}: the location snaps to GRIT {m['grit_id']}, not to the braid channel")
        chainage = float(r["projected_chainage_km"])
        if abs(chainage - (m["chainage"].get(r["route_id"]) or float("nan"))) > 0.001:
            raise ValueError(f"{where}: projected chainage differs from the topology review")
        if (r["membership"], r["status"]) != ("BRAID_PARALLEL", "OWNER_APPROVED_RESEARCH"):
            raise ValueError(f"{where}: unsupported membership or status")
        out.append(dict(r, braid_from_node=int(r["braid_from_node"]), braid_to_node=int(r["braid_to_node"]),
                        channel=channel, chainage=chainage, span_low=float(r["span_low_km"]),
                        span_high=float(r["span_high_km"])))
    keys = [(d["location_id"], d["route_id"]) for d in out]
    if len(keys) != len(set(keys)):
        raise ValueError("Duplicate route decision for one location and route")
    return dict(path=path, sha256=sha256_file(path), decisions=out)


def topology_location_ok(location_path: Path, location_sha: str, topology_location_sha: str) -> dict:
    """The topology review may be built on this file or on the file it was derived from without moving a point.

    A derived file is accepted only when its sibling manifest.json names its own checksum, the parent
    checksum the review used, and changes that do not touch lat, lon or the location scope."""
    if location_sha == topology_location_sha:
        return dict(ok=True, basis="SAME_FILE")
    manifest_path = Path(location_path).with_name("manifest.json")
    if not manifest_path.is_file():
        return dict(ok=False, basis="NO_MANIFEST")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    outputs = set(manifest.get("outputs", {}).values())
    parent = (manifest.get("derived_from") or {}).get("sha256")
    fields = {f for change in manifest.get("changes", []) for f in change.get("fields", {})}
    moved = fields & {"lat", "lon", "location_id", "canonical_station", "scope_source_ids", "scope_station_ids",
                      "scope_aggregations"}
    ok = location_sha in outputs and parent == topology_location_sha and bool(fields) and not moved
    return dict(ok=ok, basis="DERIVED_WITHOUT_MOVING_POINTS" if ok else "NOT_DERIVED_FROM_REVIEWED_FILE",
                parent_sha256=parent, changed_fields=sorted(fields))


def derive_branches(routes: dict, braids: list, system: str) -> list:
    """Partition the route segments into SHARED_TRUNK, <ROUTE>_ONLY and BRAID_<from>_<to> branches."""
    codes = sorted(routes)
    gids = {code: list(routes[code]["line_gids"]) for code in codes}
    shared = set.intersection(*(set(g) for g in gids.values())) if len(codes) > 1 else set()
    branches = []
    if shared:
        branches.append(dict(branch_code="SHARED_TRUNK", branch_kind="MAIN_CHANNEL", from_node=None, to_node=None,
                             gids=[g for g in gids[codes[0]] if g in shared], routes=codes, system=system,
                             evidence="segments on the path of every route in routes_v1"))
    for code in codes:
        only = [g for g in gids[code] if g not in shared]
        if only:
            branches.append(dict(branch_code=f"{code}_ONLY", branch_kind="DISTRIBUTARY", from_node=None, to_node=None,
                                 gids=only, routes=[code], system=system,
                                 evidence=f"segments on the path of route {code} only (routes_v1)"))
    seen = {}
    for braid in braids:
        key = (braid["from_node"], braid["to_node"])
        if key not in seen:
            seen[key] = dict(branch_code=f"BRAID_{key[0]}_{key[1]}", branch_kind="BRAID", from_node=key[0],
                             to_node=key[1], gids=list(braid["gids"]), routes=[], system=system,
                             evidence="parallel channel between two route nodes (topology_review braids.csv)")
            branches.append(seen[key])
        elif list(braid["gids"]) != seen[key]["gids"]:
            raise ValueError(f"Braid {key} has different segments on different routes")
        seen[key]["routes"].append(braid["route"])
    return branches


def read_routes(routes_dir: Path, topology_dir: Path, network_sha256, location_sha256, location_path=None) -> dict:
    """routes_v1 artifact + topology review; both must be built on the given network and location file."""
    routes_dir, topology_dir = Path(routes_dir), Path(topology_dir)
    manifest_path = routes_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    files = verify_manifest_outputs(routes_dir, manifest, ["routes.geojson", "network_lines.geojson"])
    if network_sha256 and manifest["source"]["sha256"] != network_sha256:
        raise ValueError("routes_v1 was built on a different GRIT network file")
    summary = json.loads((topology_dir / "summary.json").read_text(encoding="utf-8"))
    if network_sha256 and summary["gpkg_sha256"] != network_sha256:
        raise ValueError("Topology review was built on a different GRIT network file")
    if location_sha256 and not topology_location_ok(location_path, location_sha256,
                                                    summary["location_file_sha256"])["ok"]:
        raise ValueError("Topology review was built on a different station location file")
    geo = json.loads((routes_dir / "routes.geojson").read_text(encoding="utf-8"))
    routes = {}
    for feature in geo["features"]:
        p = feature["properties"]
        routes[p["route_id"]] = dict(route_code=p["route_id"], label=p.get("label"), outlet_node=p["outlet_node"],
                                     terminus_node=p["terminus_node"], length_km=p["length_km"],
                                     line_gids=[int(g) for g in p["line_gids_from_outlet"]])
    braids = [dict(route=r["route"], from_node=int(r["from_node"]), to_node=int(r["to_node"]),
                   gids=[int(g) for g in r["grit_ids"].split(";")]) for r in _read_dicts(topology_dir / "braids.csv")]
    memberships = []
    membership_path = topology_dir / "station_route_membership.csv"
    for r in _read_dicts(membership_path):
        routes_of = parse_membership(r["membership"])
        chainage = {code: _opt_float(r.get(code.lower() + "_km")) for code in routes}
        memberships.append(dict(location_id=r["location_id"], canonical_station=r["canonical_station"],
                                snap_km=float(r["snap_km"]), within_snap=_bool(r["within_snap"]),
                                grit_id=int(r["grit_id"]), routes=routes_of, chainage=chainage))
    return dict(routes=routes, braids=braids, memberships=memberships, definition=manifest["definition"],
                manifest_path=manifest_path, manifest_sha256=sha256_file(manifest_path),
                routes_path=routes_dir / "routes.geojson", routes_sha256=files["routes.geojson"],
                network_source_sha256=manifest["source"]["sha256"], summary=summary,
                membership_path=membership_path, membership_sha256=sha256_file(membership_path),
                braids_sha256=sha256_file(topology_dir / "braids.csv"))


# ---------------------------------------------------------------- file readers

def read_csv_rows(path: Path):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        return {line: row for line, row in enumerate(csv.DictReader(stream), 2)}


def read_unified(unified_dir: Path, data_root: Path) -> dict:
    manifest_path = unified_dir / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    csv_path = unified_dir / "ec_unified.csv"
    digest = sha256_file(csv_path)
    expected = next(item["sha256"] for item in manifest["files"] if item["file"] == "ec_unified.csv")
    if digest != expected:
        raise ValueError("ec_unified.csv does not match its manifest checksum")
    with csv_path.open(encoding="utf-8", newline="") as stream:
        rows = list(csv.DictReader(stream))
    files = {}
    for relative, expected_sha in manifest["sha256_inputs"].items():
        path = locate(data_root, relative)
        actual = sha256_file(path) if path.is_file() else None
        files[relative] = dict(exists=path.is_file(), sha256_ok=actual == expected_sha)
    return dict(rows=rows, manifest=manifest, manifest_path=manifest_path, csv_path=csv_path, sha256=digest,
                manifest_sha256=sha256_file(manifest_path), source_files=files)


def build_unified_rows(unified: dict, data_root: Path, master_aliases: dict):
    """Map unified rows to acceptance rows, reading the cited source rows for provenance."""
    cache, valid, invalid = {}, [], []
    for row in unified["rows"]:
        source_file, source_row = row["source_file"], int(row["source_row"])
        try:
            # Every row must resolve to its cited source row (owner decision 01/12/2026): a missing file,
            # a checksum mismatch or a file outside the manifest makes the row invalid, MRC or not.
            status = unified["source_files"].get(source_file)
            if status is None:
                raise ValueError("SOURCE_FILE_NOT_IN_MANIFEST")
            if not status.get("exists"):
                raise ValueError("SOURCE_FILE_MISSING")
            if not status.get("sha256_ok"):
                raise ValueError("SOURCE_CHECKSUM_MISMATCH")
            if source_file not in cache:
                cache[source_file] = read_csv_rows(locate(data_root, source_file))
            source = cache[source_file].get(source_row)
            if row["source_id"] not in SOURCES:
                raise ValueError(f"UNKNOWN_SOURCE {row['source_id']}")
            if row["aggregation"] not in AGGREGATIONS:
                raise ValueError(f"UNKNOWN_AGGREGATION {row['aggregation']}")
            ec = float(row["ec_mS_m"])
            if not math.isfinite(ec) or ec < 0:
                raise ValueError("BAD_EC")
            is_mrc = row["source_id"] in MRC_SOURCES
            if source is None:
                raise ValueError("SOURCE_ROW_UNAVAILABLE")
            code = source_station_code(row["source_id"], source)
            value, unit = source_value_unit(row["source_id"], source)
            window = source_window(source)
            available = available_at_fields(source.get("available_at"), source.get("available_at_status"))
            quality = source.get("quality_flag") or None
            conversion = conversion_fields(is_mrc, value, unit, ec)
            times = time_fields(row["observation_date"], row["observation_time_local"])
        except (ValueError, KeyError) as error:
            invalid.append(dict(source_file=source_file, source_row=source_row, reason=str(error)))
            continue
        valid.append(dict(source_file=source_file, source_row=source_row, source_id=row["source_id"],
                          source_station_code=code, station=row["station"], unified_station=row["station"],
                          ec_ms_m=ec, aggregation=row["aggregation"], aggregation_window_start=window[0],
                          aggregation_window_end=window[1], available_at=available[0],
                          available_at_status=available[1], available_at_raw=available[2],
                          source_quality_flag=quality, **conversion, **times))
    return valid, invalid


def read_mythuan(path: Path) -> list:
    rows = []
    for line, row in read_csv_rows(path).items():
        if row["parameter"] != "Conductivity":
            continue
        local = datetime.fromisoformat(row["observed_at"]).astimezone(LOCAL_TZ)
        clock = local.strftime("%H:%M") if (local.hour or local.minute) else ""
        rows.append(dict(date=local.date().isoformat(), clock=clock, value=float(row["value"]), unit=row["unit"],
                         source_row=line, site_code=row["site_code"], quality=row.get("quality_flag") or None))
    return rows


def mythuan_observation_rows(to_load: list, relative_file: str) -> list:
    out = []
    for r in to_load:
        conversion = conversion_fields(True, str(r["value"]), r["unit"], r["value"])
        out.append(dict(source_file=relative_file, source_row=r["source_row"], source_id=MYTHUAN_SOURCE,
                        source_station_code=source_station_code(MYTHUAN_SOURCE, dict(site_code=r["site_code"])),
                        station="MY_THUAN", unified_station="MY_THUAN", ec_ms_m=r["value"], aggregation="sample",
                        aggregation_window_start=None, aggregation_window_end=None, available_at=None,
                        available_at_status="unknown", available_at_raw=None, source_quality_flag=r["quality"],
                        **conversion, **time_fields(r["date"], r["clock"])))
    return out


def read_master(path: Path) -> list:
    return list(read_csv_rows(path).values())


def read_grit(path: Path) -> list:
    import sqlite3

    uri = "file:" + str(path).replace("\\", "/") + "?mode=ro"
    with sqlite3.connect(uri, uri=True) as conn:
        cursor = conn.execute(
            "SELECT fid, geom, global_id, upstream_node_id, downstream_node_id, name, name_local, width_adjusted, "
            "length_adjusted, is_mainstem, strahler_order, domain FROM lines ORDER BY fid")
        rows = []
        for fid, blob, gid, up, down, name, local, width, length, main, order, domain in cursor:
            rows.append(dict(grit_fid=fid, wkb=gpkg_to_wkb(blob), global_id=gid, upstream_node_id=up,
                             downstream_node_id=down, name=name, name_local=local, width_m=width,
                             length_km=None if length is None else length / 1000.0,
                             is_mainstem=None if main is None else bool(main), strahler_order=order, domain=domain))
    return rows


# ---------------------------------------------------------------- accounting

def location_accounting(observations: list, locations: list) -> dict:
    by_station = {}
    for loc in locations:
        by_station.setdefault(loc["canonical_station"], []).append(loc)
    superseded = {s for loc in locations for s in loc["supersedes"]}
    current = [loc for loc in locations if loc["location_id"] not in superseded]
    by_station = {}
    for loc in current:
        by_station.setdefault(loc["canonical_station"], []).append(loc)
    without, without_any = [], []
    for obs in observations:
        matching = [loc for loc in by_station.get(obs["station"], []) if location_matches(loc, obs)]
        if not any(has_eligible_coordinate(loc) for loc in matching):
            without.append(obs)
        if not any(loc["lat"] is not None for loc in matching):
            without_any.append(obs)
    return dict(rows_without_eligible_coordinate=len(without),
                stations_without_eligible_coordinate=len({o["station"] for o in without}),
                rows_without_any_coordinate=len(without_any),
                stations_without_any_coordinate=len({o["station"] for o in without_any}),
                stations_without_any_coordinate_list=sorted({o["station"] for o in without_any}))


# ---------------------------------------------------------------- database

def resolve_dbname(dsn: str | None):
    from psycopg.conninfo import conninfo_to_dict

    params = conninfo_to_dict(dsn or "")
    return params.get("dbname") or os.environ.get("PGDATABASE")


def connect(dsn: str | None):
    import psycopg

    planned = resolve_dbname(dsn)
    guard_target(planned)
    conn = psycopg.connect(dsn or "", autocommit=False, application_name="webgis_acc_loader",
                           options="-c statement_timeout=600000 -c lock_timeout=5000")
    row = conn.execute("SELECT current_database(), current_user, coalesce(inet_server_addr()::text, 'local socket'), "
                       "inet_server_port()").fetchone()
    target = dict(dbname=row[0], role=row[1], host=row[2], port=row[3])
    print(f"Target: host={target['host']} port={target['port']} dbname={target['dbname']} role={target['role']}")
    try:
        guard_target(target["dbname"])
    except GuardError:
        conn.close()
        raise
    conn.rollback()
    return conn, target


OBS_COLUMNS = ["dataset_version_id", "source_file", "source_row", "source_id", "source_station_code", "station_id",
               "unified_station", "original_parameter", "original_value", "original_value_status", "original_unit",
               "ec_ms_m", "conversion_rule", "conversion_factor", "is_converted", "aggregation_type",
               "aggregation_window_start", "aggregation_window_end", "observation_time", "observation_date",
               "time_precision", "available_at", "available_at_status", "available_at_raw", "source_quality_flag"]


def ensure_dataset(cur, code, kind, path, sha, row_count, manifest_path=None, manifest_sha=None, manifest=None,
                   note=None):
    cur.execute("""INSERT INTO dss_reference.dataset_version(dataset_code, source_kind, path, sha256, row_count,
                   manifest_path, manifest_sha256, manifest, frozen, note)
                   VALUES (%s,%s,%s,%s,%s,%s,%s,%s::jsonb,false,%s) ON CONFLICT DO NOTHING""",
                (code, kind, path, sha, row_count, manifest_path, manifest_sha, json.dumps(manifest or {}), note))
    created = cur.rowcount
    cur.execute("SELECT dataset_version_id, dataset_code, row_count, frozen FROM dss_reference.dataset_version "
                "WHERE sha256=%s", (sha,))
    found = cur.fetchone()
    if found is None or found[1] != code or found[2] != row_count:
        raise ValueError(f"dataset_version identity mismatch for {code}: {found}")
    return found[0], bool(created), found[3]


def insert_observations(cur, dataset_version_id, rows, station_ids) -> int:
    cur.execute(f"CREATE TEMP TABLE IF NOT EXISTS acc_obs_stage ON COMMIT DROP AS "
                f"SELECT {', '.join(OBS_COLUMNS)} FROM dss_reference.station_observation WITH NO DATA")
    cur.execute("TRUNCATE acc_obs_stage")
    with cur.copy(f"COPY acc_obs_stage ({', '.join(OBS_COLUMNS)}) FROM STDIN") as copy:
        for r in rows:
            copy.write_row([dataset_version_id, r["source_file"], r["source_row"], r["source_id"],
                            r["source_station_code"], station_ids[r["station"]], r["unified_station"],
                            r["original_parameter"], r["original_value"], r["original_value_status"],
                            r["original_unit"], r["ec_ms_m"], r["conversion_rule"], r["conversion_factor"],
                            r["is_converted"], r["aggregation"], r["aggregation_window_start"],
                            r["aggregation_window_end"], r["observation_time"], r["observation_date"],
                            r["time_precision"], r["available_at"], r["available_at_status"],
                            r["available_at_raw"], r["source_quality_flag"]])
    cols = ", ".join(OBS_COLUMNS)
    cur.execute(f"""INSERT INTO dss_reference.station_observation ({cols})
                    SELECT {cols} FROM acc_obs_stage ORDER BY source_file, source_row
                    ON CONFLICT (dataset_version_id, source_file, source_row) DO NOTHING""")
    return cur.rowcount


def freeze(cur, dataset_version_id, expected_rows):
    cur.execute("SELECT count(*) FROM dss_reference.station_observation WHERE dataset_version_id=%s",
                (dataset_version_id,))
    present = cur.fetchone()[0]
    if present != expected_rows:
        raise ValueError(f"dataset_version {dataset_version_id}: {present} rows present, expected {expected_rows}")
    cur.execute("UPDATE dss_reference.dataset_version SET frozen=true WHERE dataset_version_id=%s AND NOT frozen",
                (dataset_version_id,))
    return present


def load_observation_dataset(cur, dataset_version_id, frozen, rows, station_ids, expected_rows) -> dict:
    """Insert and freeze one observation version; a complete frozen version is reported, not reloaded."""
    cur.execute("SELECT count(*) FROM dss_reference.station_observation WHERE dataset_version_id=%s",
                (dataset_version_id,))
    present = cur.fetchone()[0]
    if dataset_action(frozen, {"rows": present}, {"rows": expected_rows}) == "ALREADY_LOADED":
        return dict(dataset_version_id=dataset_version_id, status="ALREADY_LOADED", inserted=0,
                    already_present=present, total=present, message="already loaded (frozen); 0 new rows")
    inserted = insert_observations(cur, dataset_version_id, rows, station_ids)
    total = freeze(cur, dataset_version_id, expected_rows)
    return dict(dataset_version_id=dataset_version_id, status="LOADED", inserted=inserted,
                already_present=total - inserted, total=total)


def copy_insert(cur, table: str, columns: list, rows) -> int:
    """COPY rows into a temporary stage, then INSERT ... ON CONFLICT DO NOTHING into dss_reference.<table>."""
    cols = ", ".join(columns)
    stage = f"acc_stage_{table}"
    cur.execute(f"DROP TABLE IF EXISTS {stage}")
    cur.execute(f"CREATE TEMP TABLE {stage} ON COMMIT DROP AS SELECT {cols} FROM dss_reference.{table} WITH NO DATA")
    with cur.copy(f"COPY {stage} ({cols}) FROM STDIN") as copy:
        for row in rows:
            copy.write_row([row[c] for c in columns])
    cur.execute(f"INSERT INTO dss_reference.{table} ({cols}) SELECT {cols} FROM {stage} ON CONFLICT DO NOTHING")
    inserted = cur.rowcount
    cur.execute(f"DROP TABLE {stage}")
    return inserted


EVENT_COLUMNS = ["dataset_version_id", "event_id", "station_id", "source_station_label", "source_id", "peak_time",
                 "peak_time_local_text", "nominal_time", "nominal_time_local_text", "time_zone", "time_method",
                 "time_dev_h", "time_status", "calendar_date", "nominal_date", "value_first_published_g_l",
                 "ec_first_published_ms_m", "first_seen_article", "first_seen_created_local", "first_seen_created_raw",
                 "value_latest_g_l", "ec_latest_ms_m", "latest_article", "n_appearances", "n_revisions",
                 "n_label_variants", "flags"]
APPEARANCE_COLUMNS = ["dataset_version_id", "event_id", "article_id", "bulletin_column", "dup_row",
                      "source_station_label", "raw_cell", "value_g_l", "clock_min", "created_local",
                      "created_local_raw", "report_date", "label_phase_reparsed", "label_date_reparsed",
                      "parser_aggregation", "parser_label_mismatch", "observed_salinity_line",
                      "ec_unified_source_row", "ec_unified_aggregation", "ec_unified_observation_date",
                      "observation_id", "link_kind", "appearance_kind"]
REVISION_COLUMNS = ["dataset_version_id", "event_id", "revision_no", "article_id", "created_local", "created_local_raw",
                    "value_g_l", "ec_ms_m", "raw_cell", "correction_of_article", "correction_of_revision_no", "reason"]
LABEL_COLUMNS = ["dataset_version_id", "station_id", "source_station_label", "label_date", "season", "status",
                 "n_events", "ec_max_first_published_ms_m", "ec_max_latest_ms_m", "event_ids", "peak_times", "flags"]
LABEL_EVENT_COLUMNS = ["dataset_version_id", "station_id", "label_date", "event_id", "ordinal"]
EVENT_TABLES = {"events": "tide_peak_event", "appearances": "event_appearance", "revisions": "event_revision",
                "labels": "daily_peak_label", "label_events": "daily_peak_label_event"}


def event_table_counts(cur, dataset_version_id) -> dict:
    out = {}
    for key, table in EVENT_TABLES.items():
        cur.execute(f"SELECT count(*) FROM dss_reference.{table} WHERE dataset_version_id=%s", (dataset_version_id,))
        out[key] = cur.fetchone()[0]
    return out


def load_peak_events(cur, peak: dict, station_ids: dict, unified_dataset_version_id) -> dict:
    expected = dict(events=len(peak["events"]), appearances=len(peak["appearances"]),
                    revisions=len(peak["revisions"]), labels=len(peak["labels"]),
                    label_events=len(peak["label_events"]))
    manifest = dict(version=peak["manifest"].get("version"), outputs=peak["files"],
                    built_on_unified_sha256=peak["built_on_unified_sha256"], table_counts=expected,
                    stats=peak["stats"])
    dv, created, frozen = ensure_dataset(cur, PEAK_CODE, "TIDE_PEAK_EVENTS", str(peak["manifest_path"].parent),
                                         peak["sha256"], expected["events"], str(peak["manifest_path"]),
                                         peak["sha256"], manifest,
                                         "ec_peak_events_20261201 (research; does not replace ec_unified)")
    present = event_table_counts(cur, dv)
    if dataset_action(frozen, present, expected) == "ALREADY_LOADED":
        return dict(dataset_version_id=dv, status="ALREADY_LOADED", inserted={k: 0 for k in expected},
                    total=present, message="already loaded (frozen); 0 new rows")
    cur.execute("""SELECT source_row, observation_id FROM dss_reference.station_observation
                   WHERE dataset_version_id=%s AND source_file=%s AND source_id=%s""",
                (unified_dataset_version_id, BULLETIN_FILE, BULLETIN_SOURCE))
    observation_of = dict(cur.fetchall())
    missing = sorted({a["ec_unified_source_row"] for a in peak["appearances"]
                      if a["ec_unified_source_row"] is not None and a["ec_unified_source_row"] not in observation_of})
    if missing:
        raise ValueError(f"{len(missing)} appearances cite ec_unified rows not loaded as station_observation: "
                         f"{missing[:5]}")
    inserted = {}
    inserted["events"] = copy_insert(cur, "tide_peak_event", EVENT_COLUMNS, (
        dict(e, dataset_version_id=dv, station_id=station_ids[e["station"]], source_station_label=e["station"])
        for e in peak["events"]))
    inserted["revisions"] = copy_insert(cur, "event_revision", REVISION_COLUMNS, (
        dict(r, dataset_version_id=dv) for r in peak["revisions"]))
    inserted["appearances"] = copy_insert(cur, "event_appearance", APPEARANCE_COLUMNS, (
        dict(a, dataset_version_id=dv, observation_id=observation_of.get(a["ec_unified_source_row"]))
        for a in peak["appearances"]))
    inserted["labels"] = copy_insert(cur, "daily_peak_label", LABEL_COLUMNS, (
        dict(l, dataset_version_id=dv, station_id=station_ids[l["station"]], source_station_label=l["station"])
        for l in peak["labels"]))
    inserted["label_events"] = copy_insert(cur, "daily_peak_label_event", LABEL_EVENT_COLUMNS, (
        dict(le, dataset_version_id=dv, station_id=station_ids[le["station"]]) for le in peak["label_events"]))
    present = event_table_counts(cur, dv)
    if present != expected:
        raise ValueError(f"Peak event load incomplete: {present} vs {expected}")
    cur.execute("UPDATE dss_reference.dataset_version SET frozen=true WHERE dataset_version_id=%s AND NOT frozen",
                (dv,))
    return dict(dataset_version_id=dv, status="LOADED", dataset_created=created, inserted=inserted, total=present)


def load_routes(cur, plan_routes: dict, net_id, declared: dict) -> dict:
    """River system, branches, routes, route segments, station route membership and association."""
    out = {}
    code, name, evidence = RIVER_SYSTEM
    cur.execute("""INSERT INTO dss_reference.river_system(river_system_code, name, evidence) VALUES (%s,%s,%s)
                   ON CONFLICT DO NOTHING""", (code, name, evidence))
    out["river_system"] = cur.rowcount
    cur.execute("SELECT global_id, segment_id FROM dss_reference.river_segment WHERE network_version_id=%s", (net_id,))
    segment_of = dict(cur.fetchall())
    data = plan_routes
    branches = derive_branches(data["routes"], data["braids"], code)
    inserted = segs = 0
    for b in branches:
        cur.execute("""INSERT INTO dss_reference.river_branch(network_version_id, branch_code, river_system_code,
                       branch_kind, from_node, to_node, evidence) VALUES (%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (network_version_id, branch_code) DO NOTHING""",
                    (net_id, b["branch_code"], b["system"], b["branch_kind"], b["from_node"], b["to_node"],
                     b["evidence"] + f"; routes {','.join(b['routes'])}; routes_v1 sha256 {data['routes_sha256']}"))
        inserted += cur.rowcount
        cur.execute("SELECT branch_id FROM dss_reference.river_branch WHERE network_version_id=%s AND branch_code=%s",
                    (net_id, b["branch_code"]))
        b["branch_id"] = cur.fetchone()[0]
        for gid in b["gids"]:
            cur.execute("""INSERT INTO dss_reference.river_branch_segment(branch_id, network_version_id, segment_id)
                           VALUES (%s,%s,%s) ON CONFLICT DO NOTHING""", (b["branch_id"], net_id, segment_of[gid]))
            segs += cur.rowcount
    out["river_branch"], out["river_branch_segment"] = inserted, segs
    branch_of = {gid: b["branch_id"] for b in branches for gid in b["gids"]}
    route_ids, inserted, segs = {}, 0, 0
    for route_code, r in sorted(data["routes"].items()):
        cur.execute("""INSERT INTO dss_reference.river_route(network_version_id, route_code, river_system_code, label,
                       outlet_node, terminus_node, length_km, definition, artifact_path, artifact_sha256,
                       manifest_sha256) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                       ON CONFLICT (network_version_id, route_code) DO NOTHING""",
                    (net_id, route_code, code, r["label"], r["outlet_node"], r["terminus_node"], r["length_km"],
                     data["definition"], str(data["routes_path"]), data["routes_sha256"], data["manifest_sha256"]))
        inserted += cur.rowcount
        cur.execute("""SELECT route_id, artifact_sha256 FROM dss_reference.river_route
                       WHERE network_version_id=%s AND route_code=%s""", (net_id, route_code))
        route_ids[route_code], sha = cur.fetchone()
        if sha != data["routes_sha256"]:
            raise ValueError(f"Route {route_code} already loaded from a different artifact")
        for seq, gid in enumerate(r["line_gids"], 1):
            cur.execute("""INSERT INTO dss_reference.river_route_segment(route_id, network_version_id, segment_id,
                           membership, seq_from_outlet, branch_id) VALUES (%s,%s,%s,'MAIN',%s,%s)
                           ON CONFLICT DO NOTHING""", (route_ids[route_code], net_id, segment_of[gid], seq,
                                                       branch_of.get(gid)))
            segs += cur.rowcount
    for braid in data["braids"]:
        for gid in braid["gids"]:
            cur.execute("""INSERT INTO dss_reference.river_route_segment(route_id, network_version_id, segment_id,
                           membership, seq_from_outlet, branch_id) VALUES (%s,%s,%s,'BRAID',NULL,%s)
                           ON CONFLICT DO NOTHING""", (route_ids[braid["route"]], net_id, segment_of[gid],
                                                       branch_of.get(gid)))
            segs += cur.rowcount
    out["river_route"], out["river_route_segment"] = inserted, segs
    cur.execute("""SELECT location_id, version, station_id, review_state, route_condition
                   FROM dss_reference.v_station_location_current_v4""")
    current = {r[0]: dict(version=r[1], station_id=r[2], review_state=r[3], route_condition=r[4])
               for r in cur.fetchall()}
    systems = {route_code: code for route_code in data["routes"]}
    member_rows = assoc_rows = decision_rows = 0
    evidence_file = f"{data['membership_path']} (sha256 {data['membership_sha256']})"
    decision_data = data.get("decisions") or dict(path=None, sha256=None, decisions=[])
    decision_file, decision_sha = decision_data["path"], decision_data["sha256"]
    decisions = {}
    for d in decision_data["decisions"]:
        decisions.setdefault(d["location_id"], []).append(d)
    for m in data["memberships"]:
        loc = current.get(m["location_id"])
        if loc is None:
            raise ValueError(f"Membership for unknown current location {m['location_id']}")
        segment_id = segment_of[m["grit_id"]]
        statuses = []
        for route_code, kind in (m["routes"] or [("NONE", "OFF_ROUTE")]):
            status = route_review_status(route_code, loc)  # 'NONE' never matches a route condition
            statuses.append((kind, status))
            cur.execute("""INSERT INTO dss_reference.station_route_membership(location_id, location_version, station_id,
                           network_version_id, route_id, route_code, membership, segment_id, snap_km, within_snap,
                           chainage_km, review_status, evidence, evidence_sha256)
                           VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                           ON CONFLICT (location_id, location_version, network_version_id, route_code) DO NOTHING""",
                        (m["location_id"], loc["version"], loc["station_id"], net_id, route_ids.get(route_code),
                         route_code, kind, segment_id, m["snap_km"], m["within_snap"],
                         m["chainage"].get(route_code) if kind != "OFF_ROUTE" else None, status,
                         f"topology review: GRIT {m['grit_id']} snap {m['snap_km']} km; {evidence_file}",
                         data["membership_sha256"]))
            member_rows += cur.rowcount
        resolved = resolve_association(m["routes"], m["within_snap"], systems)
        main_statuses = [s for k, s in statuses if k == "MAIN"]
        decided = decisions.get(m["location_id"], [])
        if decided:
            if resolved["connectivity_status"] != "ON_BRAID":
                raise ValueError(f"Route decision for {m['location_id']}, which is not only on a braid")
            resolved = dict(resolved, resolved_route_code=";".join(sorted(d["route_id"] for d in decided)),
                            connectivity_status="ON_BRAID_APPROVED")
            statuses = [(k, "OWNER_ROUTE_CONDITION") for k, _ in statuses]
            for d in decided:
                cur.execute("""INSERT INTO dss_reference.station_route_decision(decision_id, location_id,
                               location_version, station_id, network_version_id, route_id, route_code, membership,
                               braid_from_node, braid_to_node, span_low_km, span_high_km, projected_chainage_km,
                               projection_method, channel_grit_ids, connection_path, interpolation_rule,
                               hydraulic_connectivity, status, decided_by, decided_at, evidence, evidence_file,
                               evidence_sha256)
                               VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                               ON CONFLICT (decision_id) DO NOTHING""",
                            (d["decision_id"], m["location_id"], loc["version"], loc["station_id"], net_id,
                             route_ids[d["route_id"]], d["route_id"], d["membership"], d["braid_from_node"],
                             d["braid_to_node"], d["span_low"], d["span_high"], d["chainage"],
                             d["projection_method"], d["channel"], d["connection_path"], d["interpolation_rule"],
                             d["hydraulic_connectivity"], d["status"], d["decided_by"], d["decided_at_local"],
                             d["evidence"], str(decision_file), decision_sha))
                decision_rows += cur.rowcount
        if decided:
            route_review = "OWNER_ROUTE_CONDITION"
        elif any(s == "PENDING_OWNER" for _, s in statuses):
            route_review = "PENDING_OWNER"
        elif main_statuses and all(s == "OWNER_ROUTE_CONDITION" for s in main_statuses):
            route_review = "OWNER_ROUTE_CONDITION"
        else:
            route_review = "NOT_REVIEWED"
        axis = declared.get(m["canonical_station"])
        cur.execute("""INSERT INTO dss_reference.station_river_association(location_id, location_version, station_id,
                       network_version_id, river_system_code, declared_axis_class, declared_axis_source,
                       resolved_route_code, connectivity_status, hydrological_link_status, route_review_status,
                       evidence) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'NOT_REVIEWED',%s,%s)
                       ON CONFLICT (location_id, location_version, network_version_id) DO NOTHING""",
                    (m["location_id"], loc["version"], loc["station_id"], net_id, resolved["river_system_code"],
                     axis, "data/metadata/station_master_v2.csv axis_class" if axis else None,
                     resolved["resolved_route_code"], resolved["connectivity_status"], route_review,
                     (f"owner route decision {', '.join(d['decision_id'] for d in decided)} in {decision_file} "
                      f"(sha256 {decision_sha}); hydraulic connectivity NOT_CONFIRMED; {evidence_file}")
                     if decided else f"routes_v1 MAIN membership only resolves a route; {evidence_file}"))
        assoc_rows += cur.rowcount
    out["station_route_membership"], out["station_river_association"] = member_rows, assoc_rows
    out["station_route_decision"] = decision_rows
    return out


def reconcile_db(cur) -> dict:
    """Read-only reconciliation queries after a load (also used by the dry run when data is present)."""
    def one(sql, params=None):
        cur.execute(sql, params)
        return cur.fetchone()

    def rows(sql, params=None):
        cur.execute(sql, params)
        names = [d.name for d in cur.description]
        return [dict(zip(names, r)) for r in cur.fetchall()]

    out = {}
    out["datasets"] = rows("""SELECT dv.dataset_code, dv.source_kind, dv.row_count, dv.frozen,
                                     (SELECT count(*) FROM dss_reference.station_observation o
                                      WHERE o.dataset_version_id = dv.dataset_version_id) AS observation_rows
                              FROM dss_reference.dataset_version dv ORDER BY 1""")
    n, unified, supplement, mrc = one("""SELECT count(*), count(*) FILTER (WHERE source_kind='EC_UNIFIED'),
                                                count(*) FILTER (WHERE source_kind='MRC_SUPPLEMENT'),
                                                count(*) FILTER (WHERE data_type='OBSERVED_MRC')
                                         FROM dss_reference.v_observation_analysis""")
    out["analysis_view"] = dict(
        rows=n, ec_unified_rows=unified, mythuan_supplement_rows=supplement, mrc_rows=mrc,
        mrc_rows_by_kind=rows("""SELECT source_kind, canonical_station, count(*) AS n
                                 FROM dss_reference.v_observation_analysis WHERE data_type='OBSERVED_MRC'
                                 GROUP BY 1, 2 ORDER BY 1, 2"""),
        mrc_duplicate_groups_same_value=one("SELECT count(*) FROM dss_reference.v_observation_analysis_mrc_duplicates")[0],
        mrc_duplicate_groups_same_station_date=one("""SELECT count(*) FROM (SELECT 1 FROM dss_reference.v_observation_analysis
                                                     WHERE data_type='OBSERVED_MRC' GROUP BY canonical_station,
                                                     observation_date HAVING count(*) > 1) d""")[0],
        recovered_inverse_conversion_rows=one("""SELECT count(*) FROM dss_reference.v_observation_analysis
                                                 WHERE original_value_status='RECOVERED_INVERSE_CONVERSION'""")[0],
        recovered_shown_as_source=one("""SELECT count(*) FROM dss_reference.v_observation_analysis
                                         WHERE NOT value_is_verified_source AND source_value IS NOT NULL""")[0])
    out["mrc_reconciliation"] = rows("""SELECT scope, match_status, count(*) AS n FROM dss_reference.v_mrc_reconciliation
                                        GROUP BY 1, 2 ORDER BY 1, 2""")
    linked, with_obs, distinct_obs = one("""SELECT count(*) FILTER (WHERE ec_unified_source_row IS NOT NULL),
                                                   count(observation_id), count(DISTINCT observation_id)
                                            FROM dss_reference.event_appearance""")
    bad_links = one("""SELECT count(*) FROM dss_reference.event_appearance a
                       LEFT JOIN dss_reference.station_observation o USING (observation_id)
                       WHERE a.ec_unified_source_row IS NOT NULL
                         AND (o.observation_id IS NULL OR o.source_row <> a.ec_unified_source_row)""")[0]
    out["events"] = dict(
        events=one("SELECT count(*) FROM dss_reference.tide_peak_event")[0],
        appearances=one("SELECT count(*) FROM dss_reference.event_appearance")[0],
        appearance_kinds={r["appearance_kind"]: r["n"] for r in rows(
            "SELECT appearance_kind, count(*) AS n FROM dss_reference.event_appearance GROUP BY 1 ORDER BY 1")},
        revisions=one("SELECT count(*) FROM dss_reference.event_revision")[0],
        appearances_with_ec_unified_row=linked, linked_to_observation=with_obs,
        distinct_observations=distinct_obs, links_not_matching_source_row=bad_links,
        am_pm_double_counted_events=one("""SELECT count(*) FROM dss_reference.tide_peak_event
                                           WHERE 'AM_PM_DOUBLE_COUNTED' = ANY (flags)""")[0],
        am_pm_double_counted_events_linked_to_am_and_pm_rows=one("""
            SELECT count(*) FROM (SELECT a.dataset_version_id, a.event_id FROM dss_reference.event_appearance a
                                  JOIN dss_reference.tide_peak_event e USING (dataset_version_id, event_id)
                                  JOIN dss_reference.station_observation o USING (observation_id)
                                  WHERE 'AM_PM_DOUBLE_COUNTED' = ANY (e.flags)
                                  GROUP BY 1, 2 HAVING count(DISTINCT o.aggregation_type) = 2) x""")[0],
        am_pm_double_counted_observation_rows=one("""
            SELECT count(*) FROM dss_reference.event_appearance a
            JOIN dss_reference.tide_peak_event e USING (dataset_version_id, event_id)
            WHERE 'AM_PM_DOUBLE_COUNTED' = ANY (e.flags) AND a.observation_id IS NOT NULL""")[0])
    out["daily_labels"] = dict(
        by_status={r["status"]: r["n"] for r in rows("""SELECT status, count(*) AS n FROM dss_reference.v_daily_peak_label
                                                       GROUP BY 1 ORDER BY 1""")},
        complete_with_value=one("""SELECT count(*) FROM dss_reference.v_daily_peak_label
                                   WHERE status='COMPLETE' AND value_ec_ms_m IS NOT NULL""")[0],
        value_inconsistent_with_events=one("""SELECT count(*) FROM dss_reference.v_daily_peak_label
                                              WHERE NOT value_consistent_with_events""")[0],
        value_shown_for_non_complete=one("""SELECT count(*) FROM dss_reference.v_daily_peak_label
                                            WHERE status <> 'COMPLETE' AND value_ec_ms_m IS NOT NULL""")[0])
    out["locations_v4"] = dict(
        counts=rows("""SELECT count(*) AS current_locations,
                              count(*) FILTER (WHERE review_state='APPROVED') AS approved,
                              count(*) FILTER (WHERE review_state='APPROVED' AND coordinate_quality='VERIFIED')
                                  AS approved_verified,
                              count(*) FILTER (WHERE review_state='APPROVED' AND coordinate_quality='APPROXIMATE')
                                  AS approved_approximate,
                              count(*) FILTER (WHERE anchor_eligibility='STRICT') AS strict
                       FROM dss_reference.v_station_location_current_v4""")[0],
        daily_anchor_research=[r["location_id"] for r in rows(
            """SELECT location_id FROM dss_reference.v_station_location_current_v4
               WHERE research_use='DAILY_ANCHOR_RESEARCH' ORDER BY 1""")])
    out["route_decisions"] = dict(
        rows=one("SELECT count(*) FROM dss_reference.station_route_decision")[0],
        resolved_research_anchors={r["location_id"]: r["resolved_route_code"] for r in rows(
            """SELECT l.location_id, a.resolved_route_code
               FROM dss_reference.v_station_location_current_v4 l
               JOIN dss_reference.station_river_association a
                 ON a.location_id = l.location_id AND a.location_version = l.version
               WHERE l.research_use = 'DAILY_ANCHOR_RESEARCH' ORDER BY 1""")})
    out["river_structure"] = dict(
        network_versions_used=one("""SELECT count(DISTINCT network_version_id) FROM (
                                       SELECT network_version_id FROM dss_reference.river_route
                                       UNION ALL SELECT network_version_id FROM dss_reference.station_route_membership
                                       UNION ALL SELECT network_version_id FROM dss_reference.station_river_link
                                       UNION ALL SELECT network_version_id FROM dss_reference.river_branch) n""")[0],
        routes=rows("""SELECT r.route_code, count(*) FILTER (WHERE s.membership='MAIN') AS main_segments,
                              count(*) FILTER (WHERE s.membership='BRAID') AS braid_segments
                       FROM dss_reference.river_route r JOIN dss_reference.river_route_segment s USING (route_id)
                       GROUP BY 1 ORDER BY 1"""),
        branches=rows("""SELECT b.branch_code, b.branch_kind, count(bs.segment_id) AS segments
                         FROM dss_reference.river_branch b LEFT JOIN dss_reference.river_branch_segment bs USING (branch_id)
                         GROUP BY 1, 2 ORDER BY 1"""),
        membership_rows=one("SELECT count(*) FROM dss_reference.station_route_membership")[0],
        association_by_connectivity={r["connectivity_status"]: r["n"] for r in rows(
            """SELECT connectivity_status, count(*) AS n FROM dss_reference.station_river_association
               GROUP BY 1 ORDER BY 1""")},
        declared_vs_resolved=rows("""SELECT coalesce(declared_axis_class, 'NOT_DECLARED') AS declared_axis_class,
                                            resolved_route_code, connectivity_status, count(*) AS n
                                     FROM dss_reference.station_river_association GROUP BY 1, 2, 3 ORDER BY 1, 2, 3"""),
        cau_truong_chinh_tri=rows("""SELECT * FROM dss_reference.v_station_river_structure
                                     WHERE canonical_station='CAU_TRUONG_CHINH_TRI' ORDER BY location_id"""),
        daily_research_locations=rows("""SELECT location_id, resolved_route_code, connectivity_status,
                                                route_review_status, braid_route_codes, chainage_km_by_route
                                         FROM dss_reference.v_station_river_structure
                                         WHERE research_use='DAILY_ANCHOR_RESEARCH' ORDER BY 1"""))
    return out


EXPECTED = dict(analysis_rows=14112, ec_unified_rows=13769, mythuan_supplement_rows=343, mrc_rows=1378,
                linked_appearances=6462, am_pm_double_counted=309, daily_complete=2683, locations=103,
                approved=13, approved_verified=5, approved_approximate=8, strict=0,
                daily_anchor_research=sorted(["LV3_VAM_KENH__BULLETIN", "LV3_LONG_HAI__CAT", "LV3_VAM_GIONG__GATE",
                                              "LV3_TAN_MY_CHANH__CAT", "LV3_CAU_TRUONG_CHINH_TRI__CAT"]),
                route_decisions=2,
                resolved_research_anchors={"LV3_CAU_TRUONG_CHINH_TRI__CAT": "CUA_DAI;CUA_TIEU",
                                           "LV3_LONG_HAI__CAT": "CUA_TIEU",
                                           "LV3_TAN_MY_CHANH__CAT": "CUA_DAI;CUA_TIEU",
                                           "LV3_VAM_GIONG__GATE": "CUA_TIEU", "LV3_VAM_KENH__BULLETIN": "CUA_TIEU"})


def compare_expected(rec: dict) -> dict:
    a, e, d, loc = rec["analysis_view"], rec["events"], rec["daily_labels"], rec["locations_v4"]
    observed = dict(analysis_rows=a["rows"], ec_unified_rows=a["ec_unified_rows"],
                    mythuan_supplement_rows=a["mythuan_supplement_rows"], mrc_rows=a["mrc_rows"],
                    linked_appearances=e["linked_to_observation"],
                    am_pm_double_counted=e["am_pm_double_counted_events_linked_to_am_and_pm_rows"],
                    daily_complete=d["by_status"].get("COMPLETE", 0), locations=loc["counts"]["current_locations"],
                    approved=loc["counts"]["approved"], approved_verified=loc["counts"]["approved_verified"],
                    approved_approximate=loc["counts"]["approved_approximate"], strict=loc["counts"]["strict"],
                    daily_anchor_research=loc["daily_anchor_research"],
                    route_decisions=rec["route_decisions"]["rows"],
                    resolved_research_anchors=rec["route_decisions"]["resolved_research_anchors"])
    checks = {k: dict(expected=EXPECTED[k], observed=observed[k], ok=EXPECTED[k] == observed[k]) for k in EXPECTED}
    extra = dict(
        mrc_not_double_counted=a["mrc_duplicate_groups_same_value"] == 0 and a["mrc_duplicate_groups_same_station_date"] == 0,
        every_linked_appearance_has_exactly_one_observation=(e["appearances_with_ec_unified_row"]
                                                             == e["linked_to_observation"] == e["distinct_observations"]
                                                             and e["links_not_matching_source_row"] == 0),
        am_pm_events_are_single_events=e["am_pm_double_counted_events"] == EXPECTED["am_pm_double_counted"],
        recovered_never_shown_as_source=a["recovered_shown_as_source"] == 0,
        daily_values_consistent=d["value_inconsistent_with_events"] == 0 and d["value_shown_for_non_complete"] == 0,
        one_network_version=rec["river_structure"]["network_versions_used"] == 1)
    checks.update({k: dict(ok=v) for k, v in extra.items()})
    return dict(all_ok=all(c["ok"] for c in checks.values()), checks=checks)


SNAP_SQL = """
SELECT s.segment_id, s.grit_fid, s.name,
       ST_Distance(%(geom)s::geography, s.geom::geography) / 1000.0 AS offset_km,
       ST_LineLocatePoint(s.geom, %(geom)s) AS along_fraction
FROM (SELECT segment_id, grit_fid, name, geom FROM dss_reference.river_segment
      WHERE network_version_id = %(net)s ORDER BY geom <-> %(geom)s LIMIT 8) s
ORDER BY offset_km LIMIT 1
"""


def snap(cur, net, wkt):
    cur.execute(SNAP_SQL.replace("%(geom)s", "ST_GeomFromText(%(wkt)s, 4326)"), dict(wkt=wkt, net=net))
    return cur.fetchone()


def apply_load(conn, plan: dict, report: dict, apply: bool):
    cur = conn.cursor()
    if not apply:
        cur.execute("SET TRANSACTION READ ONLY")
    missing = [t for t in REQUIRED_OBJECTS if
               cur.execute("SELECT to_regclass(%s)", (f"dss_reference.{t}",)).fetchone()[0] is None]
    if missing:
        raise RuntimeError(f"Migrations 42-48 not applied; missing {missing}")
    if not apply:
        cur.execute("""SELECT dv.dataset_code, dv.frozen, count(o.*) FROM dss_reference.dataset_version dv
                       LEFT JOIN dss_reference.station_observation o USING (dataset_version_id)
                       WHERE dv.sha256 = ANY(%s) GROUP BY dv.dataset_code, dv.frozen""",
                    ([plan["unified"]["sha256"], plan["mythuan"]["sha256"]],))
        present = {code: dict(frozen=frozen, rows=n) for code, frozen, n in cur.fetchall()}
        cur.execute("SELECT dataset_version_id, frozen FROM dss_reference.dataset_version WHERE sha256=%s",
                    (plan["peak"]["sha256"],))
        found = cur.fetchone()
        if found:
            present[PEAK_CODE] = dict(frozen=found[1], **event_table_counts(cur, found[0]))
        report["database"] = dict(read_only=True, already_present=present)
        if present:
            report["database"]["reconciliation"] = reconcile_db(cur)
        conn.rollback()
        return
    out = report.setdefault("database", dict(read_only=False))
    for source_id, (name, data_type) in SOURCES.items():
        cur.execute("""INSERT INTO dss_reference.observation_source(source_id, source_name, data_type)
                       VALUES (%s,%s,%s) ON CONFLICT DO NOTHING""", (source_id, name, data_type))
    # Stations.
    names = plan["stations"]
    inserted = 0
    for canonical, info in sorted(names.items()):
        cur.execute("""INSERT INTO dss_reference.station(canonical_station, display_name, station_role, station_kind,
                       identity_basis) VALUES (%s,%s,%s,%s,%s) ON CONFLICT (canonical_station) DO NOTHING""",
                    (canonical, info.get("display_name"), info.get("station_role"),
                     STATION_KIND.get(info.get("station_role"), "UNKNOWN"), info["identity_basis"]))
        inserted += cur.rowcount
    cur.execute("SELECT canonical_station, station_id FROM dss_reference.station")
    station_ids = dict(cur.fetchall())
    out["stations"] = dict(planned=len(names), inserted=inserted, total_in_db=len(station_ids))
    # Aliases.
    inserted = conflicts = 0
    for code, info in sorted(plan["aliases"].items()):
        cur.execute("""INSERT INTO dss_reference.station_alias(source_station_code, station_id, source_ids,
                       original_name, match_method, review_status, evidence)
                       VALUES (%s,%s,%s,%s,%s,'UNVERIFIED',%s) ON CONFLICT (source_station_code) DO NOTHING""",
                    (code, station_ids[info["station"]], sorted(info["source_ids"]), info.get("original_name"),
                     info["match_method"], info["evidence"]))
        inserted += cur.rowcount
        cur.execute("SELECT station_id FROM dss_reference.station_alias WHERE source_station_code=%s", (code,))
        conflicts += cur.fetchone()[0] != station_ids[info["station"]]
    if conflicts:
        raise ValueError(f"{conflicts} alias codes already filed under a different station")
    out["aliases"] = dict(planned=len(plan["aliases"]), inserted=inserted)
    # Observation datasets.
    for key in ("unified", "mythuan"):
        part = plan[key]
        if not part.get("load"):
            continue
        dv, created, frozen = ensure_dataset(cur, part["code"], part["kind"], part["path"], part["sha256"],
                                             len(part["rows"]), part.get("manifest_path"), part.get("manifest_sha256"),
                                             part.get("manifest"), part.get("note"))
        out[key] = dict(load_observation_dataset(cur, dv, frozen, part["rows"], station_ids, len(part["rows"])),
                        dataset_created=created)
    # Locations (versioned by content hash).
    loc = plan["locations"]
    dv, created, _ = ensure_dataset(cur, loc["code"], "STATION_LOCATION_" + loc["kind"], loc["path"], loc["sha256"],
                                    loc["rows_read"], note=loc["note"])
    inserted = present = 0
    for row in loc["valid"]:
        cur.execute("SELECT 1 FROM dss_reference.station_location WHERE location_id=%s AND content_sha256=%s",
                    (row["location_id"], row["content_sha256"]))
        if cur.fetchone():
            present += 1
            continue
        cur.execute("""INSERT INTO dss_reference.station_location(location_id, version, station_id, scope_source_ids,
                       scope_station_ids, scope_aggregations, geom, location_kind, coordinate_quality, uncertainty_m,
                       uncertainty_basis, review_state, link_status, link_evidence, anchor_eligibility, evidence,
                       reason, constraints, supersedes, dataset_version_id, content_sha256, research_use,
                       route_condition, display_allowed, owner_decision, derived_from)
                       SELECT %(location_id)s,
                              coalesce((SELECT max(version) FROM dss_reference.station_location
                                        WHERE location_id=%(location_id)s), 0) + 1,
                              %(station_id)s, %(ss)s, %(st)s, %(sa)s,
                              CASE WHEN %(lat)s::float8 IS NULL THEN NULL
                                   ELSE ST_SetSRID(ST_MakePoint(%(lon)s::float8, %(lat)s::float8), 4326) END,
                              %(location_kind)s, %(coordinate_quality)s, %(uncertainty_m)s, %(uncertainty_basis)s,
                              %(review_state)s, %(link_status)s, %(link_evidence)s, %(anchor_eligibility)s,
                              %(evidence)s, %(reason)s, %(constraints)s, %(sup)s, %(dv)s, %(content_sha256)s,
                              %(research_use)s, %(route_condition)s, %(display_allowed)s, %(owner_decision)s,
                              %(derived_from)s""",
                    dict(row, station_id=station_ids[row["canonical_station"]], ss=row["scope_source_ids"],
                         st=row["scope_station_ids"], sa=row["scope_aggregations"], sup=row["supersedes"], dv=dv))
        inserted += 1
    out["locations"] = dict(dataset_version_id=dv, inserted=inserted, already_present=present)
    # River network.
    net = plan["network"]
    cur.execute("""INSERT INTO dss_reference.river_network_version(network_code, source_path, sha256, n_segments, note)
                   VALUES (%s,%s,%s,%s,%s) ON CONFLICT (network_code) DO NOTHING""",
                (GRIT_CODE, net["path"], net["sha256"], len(net["segments"]), net["note"]))
    cur.execute("SELECT network_version_id, sha256 FROM dss_reference.river_network_version WHERE network_code=%s",
                (GRIT_CODE,))
    net_id, net_sha = cur.fetchone()
    if net_sha != net["sha256"]:
        raise ValueError("River network code already used with a different file hash")
    inserted = 0
    for seg in net["segments"]:
        cur.execute("""INSERT INTO dss_reference.river_segment(network_version_id, grit_fid, global_id,
                       upstream_node_id, downstream_node_id, name, name_local, width_m, length_km, is_mainstem,
                       strahler_order, domain, geom)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s, ST_SetSRID(ST_GeomFromWKB(%s), 4326))
                       ON CONFLICT (network_version_id, grit_fid) DO NOTHING""",
                    (net_id, seg["grit_fid"], seg["global_id"], seg["upstream_node_id"], seg["downstream_node_id"],
                     seg["name"], seg["name_local"], seg["width_m"], seg["length_km"], seg["is_mainstem"],
                     seg["strahler_order"], seg["domain"], seg["wkb"]))
        inserted += cur.rowcount
    out["river_segments"] = dict(network_version_id=net_id, inserted=inserted, planned=len(net["segments"]))
    # Station river links: geometric snap only, never VERIFIED.
    cur.execute("""SELECT location_id, version, station_id, ST_AsText(geom), coordinate_quality
                   FROM dss_reference.v_station_location_current
                   WHERE geom IS NOT NULL AND coordinate_quality <> 'REJECTED' ORDER BY location_id""")
    inserted = 0
    routes = plan["routes"]
    for location_id, version, station_id, wkt, _ in cur.fetchall():
        segment_id, fid, seg_name, offset, along = snap(cur, net_id, wkt)
        status = "PROVISIONAL" if offset <= SNAP_LIMIT_KM else "REJECTED"
        canonical = next(name for name, sid in station_ids.items() if sid == station_id)
        evidence = (f"GEOMETRIC_SNAP to GRIT fid {fid} ({seg_name or 'unnamed'}), offset {offset:.3f} km; "
                    f"limit {SNAP_LIMIT_KM} km; not reviewed")
        cur.execute("""INSERT INTO dss_reference.station_river_link(location_id, location_version, station_id,
                       network_version_id, segment_id, route_code, along_fraction, offset_km, method, link_status,
                       evidence) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,'GEOMETRIC_SNAP',%s,%s)
                       ON CONFLICT (location_id, location_version, network_version_id, segment_id) DO NOTHING""",
                    (location_id, version, station_id, net_id, segment_id, routes.get(canonical, "UNASSIGNED"),
                     min(max(along, 0.0), 1.0), offset, status, evidence))
        inserted += cur.rowcount
    out["station_river_links"] = dict(inserted=inserted)
    # Optional owner review of station river links.
    reviewed = 0
    for review in plan.get("link_reviews", []):
        cur.execute("""UPDATE dss_reference.station_river_link k
                       SET link_status=%(status)s, method='OWNER_REVIEW', reviewed_by=%(by)s, reviewed_at=now(),
                           evidence = k.evidence || ' | review: ' || %(evidence)s
                       FROM dss_reference.v_station_location_current l
                       WHERE k.location_id = l.location_id AND k.location_version = l.version
                         AND k.location_id = %(location_id)s AND k.link_status <> 'REJECTED'
                         AND (k.link_status, k.reviewed_by) IS DISTINCT FROM (%(status)s, %(by)s)""",
                    dict(status=review["link_status"], by=review["reviewed_by"], evidence=review["evidence"],
                         location_id=review["location_id"]))
        reviewed += cur.rowcount
    out["station_river_link_reviews_applied"] = reviewed
    # Gate code crosswalk (name match only, UNVERIFIED) and gate river links.
    inserted = 0
    for item in plan["gates"]["crosswalk"]:
        cur.execute("""INSERT INTO dss_reference.gate_code_crosswalk(db_gate_code, catalogue_gate_code, match_method,
                       review_status, name_match_km, evidence) VALUES (%s,%s,'NAME_MATCH','UNVERIFIED',%s,%s)
                       ON CONFLICT (db_gate_code, catalogue_gate_code) DO NOTHING""",
                    (item["db_gate_code"], item["catalogue_gate_code"], item["name_match_km"], item["evidence"]))
        inserted += cur.rowcount
    out["gate_code_crosswalk"] = dict(inserted=inserted, planned=len(plan["gates"]["crosswalk"]))
    cur.execute("""SELECT gate_code, gate_name, ST_AsText(geom), is_active,
                          count(*) OVER (PARTITION BY ST_AsText(geom)) AS n_same
                   FROM public.irrigation_gate ORDER BY gate_code""")
    gates = [dict(source="DB_IRRIGATION_GATE", code=c, name=n, wkt=w, active=a, n_same=k)
             for c, n, w, a, k in cur.fetchall()]
    gates += [dict(source="CATALOGUE", code=g["gate_code"], name=g["gate_name"],
                   wkt=f"POINT({g['lon']} {g['lat']})", active=True, n_same=1) for g in plan["gates"]["catalogue"]]
    inserted = 0
    for g in gates:
        segment_id, fid, seg_name, offset, along = snap(cur, net_id, g["wkt"])
        if g["n_same"] > 1:
            status, why = "REJECTED", f"coordinate shared by {g['n_same']} DB gates (placeholder)"
        elif offset > SNAP_LIMIT_KM:
            status, why = "REJECTED", f"offset above {SNAP_LIMIT_KM} km"
        else:
            status, why = "PROVISIONAL", "within snap limit"
        evidence = (f"GEOMETRIC_SNAP to GRIT fid {fid} ({seg_name or 'unnamed'}), offset {offset:.3f} km; {why}; "
                    f"gate side unknown; not reviewed")
        cur.execute("""INSERT INTO dss_reference.gate_river_link(gate_source, gate_code, gate_name, gate_geom,
                       network_version_id, segment_id, along_fraction, offset_km, gate_side, method, link_status,
                       evidence) VALUES (%s,%s,%s,ST_GeomFromText(%s,4326),%s,%s,%s,%s,'unknown','GEOMETRIC_SNAP',%s,%s)
                       ON CONFLICT (gate_source, gate_code, network_version_id, segment_id) DO NOTHING""",
                    (g["source"], g["code"], g["name"], g["wkt"], net_id, segment_id, min(max(along, 0.0), 1.0),
                     offset, status, evidence))
        inserted += cur.rowcount
    out["gate_river_links"] = dict(inserted=inserted, planned=len(gates))
    # Tide peak events (frozen version; a re-run reports ALREADY_LOADED).
    out["peak_events"] = load_peak_events(cur, plan["peak"], station_ids, out["unified"]["dataset_version_id"])
    # Routes, branches and station route membership on the same network version.
    out["river_structure"] = load_routes(cur, plan["route_structure"], net_id, plan["declared_axis"])
    out["reconciliation"] = reconcile_db(cur)
    out["expected_checks"] = compare_expected(out["reconciliation"])
    conn.commit()


# ---------------------------------------------------------------- plan

def build_plan(args) -> tuple[dict, dict]:
    data_root = Path(args.data_root)
    unified = read_unified(Path(args.unified_dir), data_root)
    manifest = unified["manifest"]
    master = read_master(data_root / "data/metadata/station_master_v2.csv")
    master_aliases = {r["source_station_id"]: r["canonical_station"] for r in master}
    rows, invalid = build_unified_rows(unified, data_root, master_aliases)
    report = dict(generated_at_utc=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                  mode="apply" if args.apply else "dry-run", target=None)
    identity = manifest["source_rows"] == (manifest["normalized_rows"] + manifest["duplicate_rows"]
                                           + manifest["rejected_rows"])
    report["manifest_accounting"] = dict(source_rows=manifest["source_rows"],
                                         normalized_rows=manifest["normalized_rows"],
                                         duplicate_rows=manifest["duplicate_rows"],
                                         rejected_rows=manifest["rejected_rows"],
                                         identity_source_eq_normalized_plus_duplicates_plus_rejected=identity)
    statuses = {}
    for r in rows:
        statuses[r["original_value_status"]] = statuses.get(r["original_value_status"], 0) + 1
    max_diff = max((abs(r["original_value"] - recover_original(r["ec_ms_m"])) for r in rows if r["is_converted"]),
                   default=0.0)
    dups = duplicate_keys(0, rows)
    report["unified"] = dict(path=str(unified["csv_path"]), sha256=unified["sha256"],
                             manifest_sha256=unified["manifest_sha256"], source_files=unified["source_files"],
                             rows_read=len(unified["rows"]), valid=len(rows), invalid=len(invalid),
                             invalid_rows=invalid, duplicate_keys=len(dups),
                             converted=sum(r["is_converted"] for r in rows),
                             not_converted=sum(not r["is_converted"] for r in rows),
                             original_value_status=statuses,
                             max_abs_diff_source_value_vs_ec_times_0_0064=max_diff,
                             recovery_rule="original g/L = ec_ms_m x 0.0064 (inverse of the unified conversion)")
    if invalid or dups:
        raise SystemExit(f"Stop: {len(invalid)} invalid unified rows, {len(dups)} duplicate keys; see report")
    # Mỹ Thuận supplementary dataset.
    my_path = locate(data_root, MYTHUAN_FILE)
    multisite = read_mythuan(my_path)
    unified_mt = [dict(date=r["observation_date"].isoformat(), value=r["ec_ms_m"]) for r in rows
                  if r["station"] == "MY_THUAN" and r["source_id"] in MRC_SOURCES]
    rec = reconcile_mythuan(multisite, unified_mt)
    my_rows = mythuan_observation_rows(rec["to_load"], MYTHUAN_FILE) if rec["ok"] else []
    report["mythuan"] = dict(path=str(my_path), sha256=sha256_file(my_path), rows_read=len(multisite),
                             first_unified_date=rec["first_unified_date"], overlap_matched=rec["overlap_matched"],
                             overlap_mismatched=rec["overlap_mismatched"],
                             unmatched_multisite=rec["unmatched_multisite"],
                             unmatched_unified=rec["unmatched_unified"], reconciliation_ok=rec["ok"],
                             rows_to_load=len(my_rows),
                             rule="load only rows before the first unified My Thuan date; overlap must match")
    # Locations.
    loc_path = Path(args.location_file)
    loc_kind = location_file_kind(loc_path)
    loc_valid, loc_invalid = parse_location_csv(loc_path)
    loc_sha = sha256_file(loc_path)
    from collections import Counter

    report["locations"] = dict(
        path=str(loc_path), sha256=loc_sha, kind=loc_kind, rows_read=len(loc_valid) + len(loc_invalid),
        valid=len(loc_valid), invalid=len(loc_invalid), invalid_rows=loc_invalid,
        is_fixture=bool(args.location_is_fixture),
        review_state=dict(Counter(r["review_state"] for r in loc_valid)),
        approved_by_quality=dict(Counter(r["coordinate_quality"] for r in loc_valid if r["review_state"] == "APPROVED")),
        anchor_eligibility=dict(Counter(r["anchor_eligibility"] for r in loc_valid)),
        research_use=dict(Counter(r["research_use"] or "NULL" for r in loc_valid)),
        daily_anchor_research=sorted(r["location_id"] for r in loc_valid
                                     if r["research_use"] == "DAILY_ANCHOR_RESEARCH"))
    # Stations and aliases.
    stations = {}
    for r in master:
        stations.setdefault(r["canonical_station"], dict(display_name=r["canonical_name"] or r["original_name"],
                                                         station_role=r["station_role"],
                                                         identity_basis="STATION_MASTER_V2_CANONICAL"))
    for r in rows + my_rows:
        stations.setdefault(r["station"], dict(identity_basis="UNIFIED_BUILDER_LABEL"))
    for loc in loc_valid:
        stations.setdefault(loc["canonical_station"], dict(identity_basis="STATION_LOCATION_FILE"))
    aliases = {}
    for r in master:
        aliases[r["source_station_id"]] = dict(station=r["canonical_station"], source_ids=set(),
                                               original_name=r["original_name"], match_method="STATION_MASTER_V2",
                                               evidence="data/metadata/station_master_v2.csv source_station_id")
    build_aliases([(c, a["station"]) for c, a in aliases.items()] +
                  [(r["source_station_code"], r["station"]) for r in rows + my_rows])
    for r in rows + my_rows:
        entry = aliases.setdefault(r["source_station_code"], dict(
            station=r["station"], source_ids=set(), original_name=None, match_method="UNIFIED_BUILDER_RULE",
            evidence="station label assigned by scripts/processing/build_ec_unified_20261129.py (not in station_master_v2)"))
        entry["source_ids"].add(r["source_id"])
    codes_per_station = {}
    for code, a in aliases.items():
        codes_per_station.setdefault(a["station"], []).append(code)
    report["stations"] = dict(planned=len(stations), with_ec=len({r["station"] for r in rows + my_rows}),
                              aliases=len(aliases),
                              stations_with_several_codes={s: sorted(c) for s, c in codes_per_station.items()
                                                           if len(c) > 1})
    # Coordinates accounting.
    coordinated_v2 = {r["canonical_station"] for r in master if r["latitude"].strip()}
    n_rows, n_stations = uncoordinated(rows, coordinated_v2)
    report["uncoordinated"] = dict(
        under_station_master_v2=dict(rows=n_rows, stations=n_stations, expected_rows=7558, expected_stations=61,
                                     matches_expected=(n_rows, n_stations) == (7558, 61)),
        under_location_file=dict(unified=location_accounting(rows, loc_valid),
                                 all_loaded=location_accounting(rows + my_rows, loc_valid)),
        note="Rows are loaded regardless; anchor views exclude them.")
    # River network and gates.
    grit_path = data_root / GRIT_FILE
    segments = read_grit(grit_path)
    report["network"] = dict(path=str(grit_path), sha256=sha256_file(grit_path), segments=len(segments))
    crosswalk, catalogue = [], []
    with Path(args.gate_crosswalk).open(encoding="utf-8-sig", newline="") as stream:
        for r in csv.DictReader(stream):
            if r["name_match_catalog"].strip():
                crosswalk.append(dict(db_gate_code=r["db_gate_code"], catalogue_gate_code=r["name_match_catalog"],
                                      name_match_km=float(r["name_match_km"]) if r["name_match_km"] else None,
                                      evidence=f"name match '{r['db_gate_name']}' in {Path(args.gate_crosswalk).name};"
                                               f" coordinate distance {r['name_match_km']} km is not evidence"))
    with Path(args.gate_layer).open(encoding="utf-8-sig", newline="") as stream:
        catalogue = [r for r in csv.DictReader(stream) if r["layer_type"] == "SIMULATION_GIS_GATE"]
    report["gates"] = dict(crosswalk_file=str(args.gate_crosswalk), crosswalk_candidates=len(crosswalk),
                           catalogue_file=str(args.gate_layer), catalogue_gates=len(catalogue))
    reviews = []
    if args.link_review:
        with Path(args.link_review).open(encoding="utf-8-sig", newline="") as stream:
            reviews = list(csv.DictReader(stream))
        for review in reviews:
            if review["link_status"] not in ("VERIFIED", "PROVISIONAL", "REJECTED") or not review["reviewed_by"]:
                raise SystemExit(f"Bad link review row: {review}")
        report["link_reviews"] = dict(path=str(args.link_review), rows=len(reviews))
    routes = {r["canonical_station"]: (r["axis_class"] or "UNASSIGNED") for r in master}
    axes = {}
    for r in master:
        if r["axis_class"].strip():
            axes.setdefault(r["canonical_station"], set()).add(r["axis_class"].strip())
    declared_axis = {s: "|".join(sorted(v)) for s, v in axes.items()}
    # Tide peak events and route structure.
    peak = read_peak_events(Path(args.peak_events_dir), unified["sha256"])
    report["peak_events"] = dict(path=str(args.peak_events_dir), manifest_sha256=peak["sha256"], files=peak["files"],
                                 built_on_unified_sha256=peak["built_on_unified_sha256"], stats=peak["stats"])
    missing_rows = sorted({a["ec_unified_source_row"] for a in peak["appearances"]
                           if a["ec_unified_source_row"] is not None}
                          - {r["source_row"] for r in rows if r["source_file"] == BULLETIN_FILE})
    report["peak_events"]["appearance_rows_not_in_unified"] = len(missing_rows)
    unknown_stations = sorted({e["station"] for e in peak["events"]} - set(stations))
    if missing_rows or unknown_stations:
        raise SystemExit(f"Stop: {len(missing_rows)} appearance rows not in ec_unified; stations {unknown_stations}")
    route_data = read_routes(Path(args.routes_dir), Path(args.topology_dir), report["network"]["sha256"],
                             None if args.location_is_fixture else loc_sha, loc_path)
    route_data["decisions"] = (read_route_decisions(args.route_decision_file, route_data, loc_valid)
                               if args.route_decision_file else dict(path=None, sha256=None, decisions=[]))
    report["route_decisions"] = dict(path=str(route_data["decisions"]["path"]),
                                     sha256=route_data["decisions"]["sha256"],
                                     rows=len(route_data["decisions"]["decisions"]),
                                     topology_location=topology_location_ok(
                                         loc_path, loc_sha, route_data["summary"]["location_file_sha256"]))
    report["routes"] = dict(routes_dir=str(args.routes_dir), topology_dir=str(args.topology_dir),
                            routes_sha256=route_data["routes_sha256"], manifest_sha256=route_data["manifest_sha256"],
                            network_source_sha256=route_data["network_source_sha256"],
                            membership_sha256=route_data["membership_sha256"],
                            routes={k: len(v["line_gids"]) for k, v in route_data["routes"].items()},
                            braids=len(route_data["braids"]), memberships=len(route_data["memberships"]),
                            branches=[dict(branch_code=b["branch_code"], kind=b["branch_kind"], segments=len(b["gids"]))
                                      for b in derive_branches(route_data["routes"], route_data["braids"],
                                                               RIVER_SYSTEM[0])],
                            same_network_as_loader=route_data["network_source_sha256"] == report["network"]["sha256"])
    unknown_locations = sorted({m["location_id"] for m in route_data["memberships"]}
                               - {r["location_id"] for r in loc_valid})
    if unknown_locations:
        raise SystemExit(f"Stop: route membership for locations not in the location file: {unknown_locations[:5]}")
    report["expected_from_files"] = dict(
        integrated_rows=len(rows) + len(my_rows), ec_unified_rows=len(rows), mythuan_supplement_rows=len(my_rows),
        mrc_rows=sum(r["source_id"] in MRC_SOURCES for r in rows) + len(my_rows),
        locations_valid=len(loc_valid), approved=report["locations"]["review_state"].get("APPROVED", 0),
        strict=report["locations"]["anchor_eligibility"].get("STRICT", 0),
        daily_complete=peak["stats"]["daily_status"].get("COMPLETE", 0),
        am_pm_double_counted=peak["stats"]["event_flags"].get("AM_PM_DOUBLE_COUNTED", 0),
        linked_appearances=peak["stats"]["appearances_with_unified_row"])
    plan = dict(
        stations=stations, aliases=aliases, routes=routes, link_reviews=reviews,
        unified=dict(load=True, code=UNIFIED_CODE, kind="EC_UNIFIED", path=str(unified["csv_path"]),
                     sha256=unified["sha256"], rows=rows, manifest_path=str(unified["manifest_path"]),
                     manifest_sha256=unified["manifest_sha256"],
                     manifest={k: manifest[k] for k in ("source_id", "source_rows", "normalized_rows",
                                                        "duplicate_rows", "rejected_rows", "qa_status")}),
        mythuan=dict(load=rec["ok"], code=MYTHUAN_CODE, kind="MRC_SUPPLEMENT", path=str(my_path),
                     sha256=report["mythuan"]["sha256"], rows=my_rows,
                     note="343 My Thuan MRC samples before the first unified date; overlap rows not loaded"),
        locations=dict(code="STATION_LOCATION_" + loc_sha[:12].upper(), path=str(loc_path), sha256=loc_sha,
                       rows_read=report["locations"]["rows_read"], valid=loc_valid, kind=loc_kind,
                       note="FIXTURE, not owner-approved" if args.location_is_fixture
                       else f"station_location_{loc_kind.lower()}"),
        network=dict(path=str(grit_path), sha256=report["network"]["sha256"], segments=segments,
                     note="GRIT v1.0 lower Mekong subset (585 lines)"),
        gates=dict(crosswalk=crosswalk, catalogue=catalogue), peak=peak, route_structure=route_data,
        declared_axis=declared_axis)
    return plan, report


def input_paths(args) -> list:
    """Every path the loader reads or writes; none may resolve into the main checkout."""
    names = ("data_root", "unified_dir", "gate_crosswalk", "gate_layer", "peak_events_dir", "routes_dir",
             "topology_dir", "location_file", "link_review", "report", "route_decision_file")
    return [Path(getattr(args, name)) for name in names if getattr(args, name, None)]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--target", required=True, help=f"Must be {ACC_DB}.")
    parser.add_argument("--dsn", help="libpq connection string; default uses PG* environment variables.")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", default=True, help="Default. No database writes.")
    mode.add_argument("--apply", action="store_true", help="Write to the acceptance database.")
    parser.add_argument("--offline", action="store_true", help="Dry run without connecting.")
    parser.add_argument("--location-file", required=True, help="station_location_v3.csv (contract columns).")
    parser.add_argument("--location-is-fixture", action="store_true", help="Mark the location file as a test fixture.")
    parser.add_argument("--link-review", help="Optional CSV: location_id, link_status, reviewed_by, evidence.")
    parser.add_argument("--data-root", default=str(WORKTREE), help="Root that holds data/ (read only).")
    parser.add_argument("--unified-dir", default=str(WORKTREE / "data/derived/ec_unified_20261129"))
    parser.add_argument("--gate-crosswalk",
                        default=str(WORKTREE / "outputs/spatial/gate_reconciliation_20261201/gate_db_vs_catalog.csv"))
    parser.add_argument("--gate-layer", default=str(WORKTREE / "outputs/spatial/gate_reconciliation_20261201/app_gate_layer.csv"))
    parser.add_argument("--peak-events-dir", default=str(PEAK_DIR), help="ec_peak_events_20261201 directory.")
    parser.add_argument("--routes-dir", default=str(ROUTES_DIR), help="routes_v1 artifact directory (WebGIS).")
    parser.add_argument("--topology-dir", default=str(TOPOLOGY_DIR), help="topology_review_20261201 directory.")
    parser.add_argument("--route-decision-file", default=str(WORKTREE / ROUTE_DECISION_FILE),
                        help="route_decision_20261201 CSV (owner decisions for parallel-branch members); '' for none.")
    parser.add_argument("--report", default=str(WORKTREE / "outputs/acceptance/db_acceptance_20261201/load_report.json"))
    args = parser.parse_args(argv)
    guard_target(args.target)
    access_guard.check_paths(input_paths(args))
    if args.apply and args.offline:
        parser.error("--offline cannot be combined with --apply")
    plan, report = build_plan(args)
    conn = None
    try:
        if not args.offline:
            conn, report["target"] = connect(args.dsn)
            apply_load(conn, plan, report, apply=args.apply)
    finally:
        if conn is not None:
            conn.close()
        Path(args.report).parent.mkdir(parents=True, exist_ok=True)
        Path(args.report).write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n",
                                     encoding="utf-8")
    u = report["unified"]
    print(f"Mode: {report['mode']}. Unified: read {u['rows_read']}, valid {u['valid']}, invalid {u['invalid']}.")
    print(f"My Thuan supplement: reconciliation_ok={report['mythuan']['reconciliation_ok']}, "
          f"rows {report['mythuan']['rows_to_load']}.")
    print(f"Locations: {report['locations']['kind']}, valid {report['locations']['valid']}, "
          f"invalid {report['locations']['invalid']}. Peak events: {report['peak_events']['stats']['events']}.")
    if "database" in report:
        db = report["database"]
        brief = {k: v for k, v in db.items() if k not in ("reconciliation", "expected_checks")}
        print("Database:", json.dumps(brief, default=str))
        if "expected_checks" in db:
            print("Expected checks all_ok:", db["expected_checks"]["all_ok"])
    print(f"Report: {args.report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
