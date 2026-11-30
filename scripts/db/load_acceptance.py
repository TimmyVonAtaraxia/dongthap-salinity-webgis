"""Load the independent acceptance database dongthap_gis_acc (WP C).

Default is --dry-run: files are read, hashed and validated, the row accounting is written to
load_report.json, and (when a connection is configured) the target is only read inside a
READ ONLY transaction. --apply writes in one transaction and is idempotent: every insert uses
ON CONFLICT DO NOTHING, so a second run inserts 0 rows.

The script refuses any database other than dongthap_gis_acc, both before connecting (from the
DSN / PGDATABASE) and after connecting (current_database()). Connection settings come from
--dsn or the standard libpq variables (PGHOST, PGPORT, PGUSER, PGDATABASE, PGPASSFILE). It never
reads .env and never asks for a password.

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
MAIN = Path(r"D:\Study\TLCN")
SPATIAL = Path(r"D:\Study\TLCN-spatial")
UNIFIED_CODE = "EC_UNIFIED_20261129"
MYTHUAN_CODE = "MRC_MYTHUAN_TIEN_MULTISITE_20261029"
MYTHUAN_SOURCE = "mrc_tien_multisite_20261029"
MYTHUAN_FILE = "data/external/tien_multisite_20261029_verified/019804_Conductivity_Water Quality_4c105414.csv"
GRIT_FILE = "outputs/grit_delta_network_20261029/grit_lower_mekong_subset.gpkg"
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


def parse_location_csv(path: Path):
    """Validate the station_location_v3 contract. Returns (valid, invalid-with-reasons)."""
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        missing = [c for c in LOCATION_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f"Location file lacks contract columns: {missing}")
        rows = list(enumerate(reader, 2))
    valid, invalid, seen = [], [], set()
    for line, raw in rows:
        reasons = []
        row = normalise_v3_vocabulary({key: (raw.get(key) or "").strip() for key in LOCATION_COLUMNS})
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
        if reasons:
            invalid.append(dict(line=line, location_id=row["location_id"], reason=";".join(reasons)))
            continue
        content = json.dumps(row, sort_keys=True, ensure_ascii=False)
        valid.append(dict(row, line=line, lat=lat, lon=lon, uncertainty_m=uncertainty,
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
        path = data_root / relative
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
            status = unified["source_files"].get(source_file, {})
            source = None
            if status.get("sha256_ok"):
                if source_file not in cache:
                    cache[source_file] = read_csv_rows(data_root / source_file)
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
                if is_mrc:
                    raise ValueError("SOURCE_ROW_UNAVAILABLE")
                code = row["station"]
                value = unit = None
                window = (None, None)
                available = (None, "unknown", None)
                quality = None
            else:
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
    missing = [t for t in ("station", "station_location", "station_observation", "river_segment",
                           "v_daily_anchor_strict") if
               cur.execute("SELECT to_regclass(%s)", (f"dss_reference.{t}",)).fetchone()[0] is None]
    if missing:
        raise RuntimeError(f"Migrations 42-44 not applied; missing {missing}")
    if not apply:
        cur.execute("""SELECT dv.dataset_code, count(o.*) FROM dss_reference.dataset_version dv
                       LEFT JOIN dss_reference.station_observation o USING (dataset_version_id)
                       WHERE dv.sha256 = ANY(%s) GROUP BY dv.dataset_code""",
                    ([plan["unified"]["sha256"], plan["mythuan"]["sha256"]],))
        report["database"] = dict(read_only=True, already_present={code: n for code, n in cur.fetchall()})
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
        dv, created, _ = ensure_dataset(cur, part["code"], part["kind"], part["path"], part["sha256"],
                                        len(part["rows"]), part.get("manifest_path"), part.get("manifest_sha256"),
                                        part.get("manifest"), part.get("note"))
        n = insert_observations(cur, dv, part["rows"], station_ids)
        present = freeze(cur, dv, len(part["rows"]))
        out[key] = dict(dataset_version_id=dv, dataset_created=created, inserted=n,
                        already_present=present - n, total=present)
    # Locations (versioned by content hash).
    loc = plan["locations"]
    dv, created, _ = ensure_dataset(cur, loc["code"], "STATION_LOCATION_V3", loc["path"], loc["sha256"],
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
                       reason, constraints, supersedes, dataset_version_id, content_sha256)
                       SELECT %(location_id)s,
                              coalesce((SELECT max(version) FROM dss_reference.station_location
                                        WHERE location_id=%(location_id)s), 0) + 1,
                              %(station_id)s, %(ss)s, %(st)s, %(sa)s,
                              CASE WHEN %(lat)s::float8 IS NULL THEN NULL
                                   ELSE ST_SetSRID(ST_MakePoint(%(lon)s::float8, %(lat)s::float8), 4326) END,
                              %(location_kind)s, %(coordinate_quality)s, %(uncertainty_m)s, %(uncertainty_basis)s,
                              %(review_state)s, %(link_status)s, %(link_evidence)s, %(anchor_eligibility)s,
                              %(evidence)s, %(reason)s, %(constraints)s, %(sup)s, %(dv)s, %(content_sha256)s""",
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
    my_path = data_root / MYTHUAN_FILE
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
    loc_valid, loc_invalid = parse_location_csv(loc_path)
    loc_sha = sha256_file(loc_path)
    report["locations"] = dict(path=str(loc_path), sha256=loc_sha, rows_read=len(loc_valid) + len(loc_invalid),
                               valid=len(loc_valid), invalid=len(loc_invalid), invalid_rows=loc_invalid,
                               is_fixture=bool(args.location_is_fixture))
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
            evidence="station label assigned by scripts/build_ec_unified_20261129.py (not in station_master_v2)"))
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
                       rows_read=report["locations"]["rows_read"], valid=loc_valid,
                       note="FIXTURE, not owner-approved" if args.location_is_fixture else "station_location_v3"),
        network=dict(path=str(grit_path), sha256=report["network"]["sha256"], segments=segments,
                     note="GRIT v1.0 lower Mekong subset (585 lines)"),
        gates=dict(crosswalk=crosswalk, catalogue=catalogue))
    return plan, report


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
    parser.add_argument("--data-root", default=str(MAIN), help="Root that holds data/ (read only).")
    parser.add_argument("--unified-dir", default=str(MAIN / "data/derived/ec_unified_20261129"))
    parser.add_argument("--gate-crosswalk",
                        default=str(SPATIAL / "outputs/gate_reconciliation_20261201/gate_db_vs_catalog.csv"))
    parser.add_argument("--gate-layer", default=str(SPATIAL / "outputs/gate_reconciliation_20261201/app_gate_layer.csv"))
    parser.add_argument("--report", default=str(WORKTREE / "outputs/db_acceptance_20261201/load_report.json"))
    args = parser.parse_args(argv)
    guard_target(args.target)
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
    if "database" in report:
        print("Database:", json.dumps({k: v for k, v in report["database"].items()}, default=str))
    print(f"Report: {args.report}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
