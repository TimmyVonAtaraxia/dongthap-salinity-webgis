"""Build the internal, native-unit observation warehouse without altering frozen releases.

The research snapshot supplies the historical observations. The 30 November release
supplies two older bulletin sources; the staging supplement supplies newly read app
and bulletin observations. Only salinity/EC observations enter this table.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
OUT = ROOT / "data/derived/ec_unified_20261210"
BASE = ROOT / "data/derived/station_research_v2_20261204/observations.csv.gz"
OLDER = ROOT / "data/derived/ec_unified_20261130/ec_unified.csv"
SUPPLEMENT = ROOT / "data/derived/staging_supplement_20261210/observations.csv"
SUPPLEMENT_STATIONS = ROOT / "data/derived/staging_supplement_20261210/stations.json"
PUBLIC_CSV = ROOT / "data/staging/public_supplement_20261208_user_csv/do_man_thuc_do_4_ban_tin_2023_2025.csv"
PUBLIC_HTTP = ROOT / "data/staging/public_supplement_20261208_http/salinity_river_bulletins.csv"
ALIASES = ROOT / "data/metadata/stations/station_aliases_20261210.csv"
# Operator reports the 29/11 collections skipped (2021-2023, 2025-2026 notices; 2025/2026 wet season)
OPERATOR_GAP = [ROOT / "data/external/tiengiang_gap_notices_20261210/observed_salinity.csv",
                ROOT / "data/external/tiengiang_gap_bulletins_20261210/observed_salinity.csv"]
OPERATOR_STATISTIC = {"tidal_peak_sáng": "tidal_peak_am", "tidal_peak_chiều": "tidal_peak_pm",
                      "spot_07h": "fixed_time_07h", "reported_max_to_morning": "max_to_morning"}
# stems the 29/11 normalizer folds any containing name into
TG_FOLDED = {"VAM_KENH", "RACH_MUONG", "VAM_GIONG", "HOA_DINH", "XUAN_HOA", "TAN_MY_CHANH", "LONG_HAI"}
CLOCK = re.compile(r"(\d{1,2})\s*(?:h|giờ)\s*(\d{1,2})?")
NEW_OLDER = {"bulletins_2016_2020_20261129", "nchmf_ocr_20261129"}
FIELDS = ("unit", "day", "observation_date", "observation_time_local", "period_start", "period_end",
          "observation_class", "statistic", "parameter_family", "parameter", "value_native", "unit_native",
          "value_ec_mS_m_in_ec_unified", "depth_m", "source_dataset", "source_station_id", "station_name_vi", "quality_flag",
          "rights_status", "rights_class", "source_chainage_km", "branch", "source_file", "source_row",
          "source_ref", "source_app", "evidence_ref", "captured_at_local", "extraction_method", "time_precision",
          "record_kind", "region_scope", "mapping_status", "linked_station", "duplicate_class",
          "comparable_value", "comparable_statistics", "linked_station_has_day", "value_note",
          "ec_mS_m", "salinity_g_L", "ec_kind",
          "record_origin", "source_references", "sample_count", "coverage_hours",
          "source_unit", "canonical_station", "station_mapping", "review_flag")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def number(value):
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def normalized(row, origin):
    r = {k: row.get(k, "") for k in FIELDS}
    r["record_origin"] = origin
    r["day"] = r["day"] or r["observation_date"]
    if r["parameter_family"].startswith("WATER_") or r["parameter"] not in ("EC", "salinity"):
        return None
    value = number(r["value_native"])
    if value is None or value < 0:
        return None
    if r["parameter"] == "EC":
        unit = r["unit_native"]
        r["ec_mS_m"] = value / 10 if unit in ("µS/cm", "μS/cm") else value if unit == "mS/m" else ""
        if r["ec_mS_m"] == "":
            return None
        r["ec_kind"] = "MEASURED_EC"
        r["salinity_g_L"] = ""
    else:
        if not (r["unit_native"].startswith("g/L") or r["unit_native"].startswith("‰")):
            return None
        r["ec_mS_m"] = ""  # a reported g/L value is never an EC measurement
        r["salinity_g_L"] = value
        r["ec_kind"] = "CONVERTED_FROM_SALINITY"
    r["source_references"] = json.dumps([{"dataset": r["source_dataset"], "file": r["source_file"],
                                           "row": r["source_row"], "ref": r["source_ref"]}], ensure_ascii=False)
    return r


def identity(r):
    # A date-only daily maximum, a 07h sample, and a period maximum cannot collide.
    return (r["unit"], r["parameter"], r["statistic"], r["observation_date"],
            r["observation_time_local"], r["period_start"], r["period_end"], r["depth_m"])


def clean_name(name):
    # non-breaking spaces and doubled blanks made one bulletin label look like two names
    return re.sub(r"\s+", " ", (name or "").replace("\xa0", " ")).strip()


def slug(name):
    plain = unicodedata.normalize("NFKD", name.replace("đ", "d").replace("Đ", "D"))
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    return re.sub(r"[^A-Z0-9]+", "_", plain.upper()).strip("_")


def tiengiang_key(source_id, name):
    """Snapshot 29/11 coding of a Tiền Giang station name (normalizer slug, then station_key).

    The normalizer folds any name containing a known stem into that stem; that sent
    "Vàm kênh Nguyễn Tấn Thành" (Châu Thành) to Cống Vàm Kênh (Gò Công Đông), an
    estuary gate 20 g/L saltier. The canal mouth has its own catalogue station."""
    from scripts.processing.build_enrichment_metadata_20261129 import station_key
    if "NGUYEN_TAN_THANH" in slug(name or ""):
        return "VAM_NGUYEN_TAN_THANH"
    # The same folding sent "An Định (Cống Xuân Hòa)" to Xuân Hòa. Accept a fold only when
    # the label before any bracket, minus a structure word, is the station name itself.
    stem = source_id.removeprefix("TG_")
    if stem in TG_FOLDED:
        label = slug((name or "").split("(")[0])
        for prefix in ("CONG_", "BEN_DO_", "VAM_", "CUA_"):
            if label.startswith(prefix) and label != stem:
                label = label.removeprefix(prefix)
        if label != stem:
            return station_key("TG_" + slug(name))
    return station_key(source_id)


def operator_gap_rows():
    """Rows of the 10/12 operator collection, coded like the frozen 29/11 Tiền Giang rows.

    The station key rule is the one that built the research snapshot; clocks are copied as
    printed (the snapshot does not shift after-midnight clocks either). Peaks whose tide
    is not stated are skipped."""
    rows = []
    for path in OPERATOR_GAP:
        if not path.is_file():
            continue
        dataset = path.parent.name
        for line, row in enumerate(read(path), 2):
            statistic = OPERATOR_STATISTIC.get(row["aggregation_type"])
            if statistic is None or row["parameter"] != "salinity":
                continue
            clock = ""
            if statistic == "fixed_time_07h":
                clock = "07:00"
            elif statistic.startswith("tidal_peak"):
                match = CLOCK.search(row["source_time_text"] or "")
                if match and int(match[1]) < 24 and int(match[2] or 0) < 60:
                    clock = f"{int(match[1]):02}:{int(match[2] or 0):02}"
            item = normalized(dict(unit=tiengiang_key(row["station_id"], row["station_name"]), day=row["observation_time"][:10],
                                   observation_date=row["observation_time"][:10], observation_time_local=clock,
                                   observation_class="OBSERVATION", statistic=statistic,
                                   parameter_family="SALINITY_REPORTED", parameter="salinity",
                                   value_native=row["value"], unit_native=row["unit"],
                                   source_dataset=dataset, source_station_id=row["station_id"],
                                   station_name_vi=clean_name(row["station_name"]), quality_flag=row["quality_flag"],
                                   rights_class="INTERNAL", rights_status="public operator report; redistribution terms unknown",
                                   source_file=str(path.relative_to(ROOT)).replace("\\", "/"), source_row=str(line),
                                   source_ref=row["source_url"], captured_at_local=row["available_at"],
                                   time_precision="date from table header; clock as printed, UTC+7"), "public_http")
            if item:
                rows.append(item)
    return rows


def flag_for_review(rows):
    """Mark, never drop or edit, values an analysis must not take at face value.

    - PM_CLOCK_AFTER_MIDNIGHT: a tidal_peak_pm printed with a clock before noon; the
      bulletin dates it to the evening tide of D, the clock says early D+1.
    - REPEATS_NEXT_DAY_AM: such a PM peak equals the AM peak of D+1 at the same clock;
      counting both double-counts one tide.
    - AM_CLOCK_AFTER_NOON: a tidal_peak_am printed with an afternoon clock; the label is
      the bulletin's tide order, not the time of day.
    - SALINITY_ABOVE_SEAWATER: above 35 g/L; check against the source bulletin."""
    from datetime import date, timedelta
    am = {(r["canonical_station"], r["day"], r["observation_time_local"], r["salinity_g_L"])
          for r in rows if r["statistic"] == "tidal_peak_am"}
    counts = Counter()
    for r in rows:
        flags = []
        clock = r["observation_time_local"]
        hour = int(clock[:2]) if clock[:2].isdigit() else None
        if r["statistic"] == "tidal_peak_pm" and hour is not None and hour < 12:
            flags.append("PM_CLOCK_AFTER_MIDNIGHT")
            nxt = (date.fromisoformat(r["day"]) + timedelta(days=1)).isoformat()
            if (r["canonical_station"], nxt, clock, r["salinity_g_L"]) in am:
                flags.append("REPEATS_NEXT_DAY_AM")
        if r["statistic"] == "tidal_peak_am" and hour is not None and hour >= 12:
            flags.append("AM_CLOCK_AFTER_NOON")
        if r["salinity_g_L"] != "" and float(r["salinity_g_L"]) > 35:
            flags.append("SALINITY_ABOVE_SEAWATER")
        r["review_flag"] = ";".join(flags)
        counts.update(flags)
    return counts


def resolve_stations(rows, catalog):
    """One code per measuring point, only with evidence; the source code stays in source_unit.

    New rows: catalogue source_codes, then the reviewed alias table (REMAP_NEW_ROWS), then a
    Vietnamese name that matches exactly one catalogue or supplement station. Research-snapshot
    rows keep their frozen code; catalogue duplicates only get canonical_station. Candidate
    aliases without enough evidence are never applied."""
    stations = [*catalog["stations"], *json.loads(SUPPLEMENT_STATIONS.read_text(encoding="utf-8"))]
    ids = {s["station_id"] for s in stations}
    source_codes = {c: s["station_id"] for s in catalog["stations"] for c in (s.get("source_codes") or [])
                    if c != s["station_id"] and c not in ids}
    table = list(read(ALIASES))
    remap = {a["alias_code"]: a["canonical_station"] for a in table if a["scope"] == "REMAP_NEW_ROWS"}
    duplicate = {a["alias_code"]: a["canonical_station"] for a in table if a["scope"] == "CATALOG_DUPLICATE"}
    by_name = defaultdict(set)
    for s in stations:
        by_name[slug(s.get("name") or "")].add(s["station_id"])
    counts = Counter()
    for r in rows:
        r["source_unit"] = r["unit"]
        how = "AS_SOURCE"
        if r["record_origin"] != "base_snapshot" and r["unit"] not in ids:
            named = by_name.get(slug(r["station_name_vi"] or ""), set())
            if r["unit"] in source_codes:
                r["unit"], how = source_codes[r["unit"]], "CATALOG_SOURCE_CODE"
            elif r["unit"] in remap:
                r["unit"], how = remap[r["unit"]], "ALIAS_TABLE"
            elif len(named) == 1:
                r["unit"], how = next(iter(named)), "UNIQUE_NAME"
        r["canonical_station"] = duplicate.get(r["unit"], r["unit"])
        if r["canonical_station"] != r["unit"]:
            how += "+CATALOG_DUPLICATE"
        r["station_mapping"] = how
        counts[how] += 1
    return counts


def build(out=OUT):
    out.mkdir(parents=True, exist_ok=True)
    candidates = []
    for row in read(BASE):
        item = normalized(row, "base_snapshot")
        if item:
            candidates.append(item)
    for row in read(OLDER):
        if row["source_id"] not in NEW_OLDER:
            continue
        raw_path = ROOT / row["source_file"].replace("data/external/", "data/raw/observations/")
        if not raw_path.is_file():
            raw_path = ROOT / row["source_file"]
        raw_rows = list(read(raw_path))
        source_line = int(row["source_row"])
        source_row = raw_rows[source_line - 2]
        item = normalized(dict(unit=row["station"], day=row["observation_date"],
                               observation_date=row["observation_date"], observation_time_local=row["observation_time_local"],
                               period_start=source_row.get("period_start", ""), period_end=source_row.get("period_end", ""),
                               observation_class="OBSERVATION", statistic=row["aggregation"],
                               parameter_family="SALINITY_REPORTED", parameter="salinity",
                               value_native=source_row["value"], unit_native=source_row["unit"],
                               value_ec_mS_m_in_ec_unified=row["ec_mS_m"], source_dataset=row["source_id"],
                               source_station_id=source_row["station_id"], station_name_vi=source_row["station_name"],
                               quality_flag=source_row["quality_flag"],
                               rights_class="INTERNAL", rights_status="upstream redistribution unknown",
                               source_file=row["source_file"], source_row=row["source_row"],
                               source_ref=source_row.get("source_url", ""), time_precision=source_row["time_precision"]), "older_release")
        if item:
            candidates.append(item)
    for row in read(SUPPLEMENT):
        item = normalized(row, "staging_supplement")
        if item:
            candidates.append(item)
    instants = defaultdict(list)
    for row in candidates:
        if row["record_origin"] == "staging_supplement" and row["statistic"] == "app_instant" and row["observation_time_local"]:
            instants[(row["unit"], row["day"], row["source_dataset"])].append(row)
    for (unit, day, source), group in instants.items():
        unique = {r["observation_time_local"]: r for r in group}
        if len(unique) < 2:
            continue
        selected = max(unique.values(), key=lambda r: float(r["salinity_g_L"]))
        clocks = sorted(unique)
        first, last = clocks[0], clocks[-1]
        derived = dict(selected, statistic="sampled_daily_max", observation_time_local="",
                       period_start=f"{day}T{first}", period_end=f"{day}T{last}",
                       quality_flag="DERIVED_MAX_OF_OBSERVED_INSTANTS_NOT_FULL_DAY",
                       sample_count=str(len(unique)),
                       coverage_hours=str(round((int(last[:2]) * 60 + int(last[3:5]) - int(first[:2]) * 60 - int(first[3:5])) / 60, 3)),
                       source_references=json.dumps([ref for r in unique.values() for ref in json.loads(r["source_references"])], ensure_ascii=False))
        candidates.append(derived)
    catalog = json.loads((ROOT / "data/derived/station_research_v2_20261204/catalog.json").read_text(encoding="utf-8"))
    names = defaultdict(set)
    for station in catalog["stations"]:
        names[slug(station["name"])].add(station["station_id"])
    for line, row in enumerate(read(PUBLIC_CSV), 2):
        name = row["station_name_raw"]
        possible = names.get(slug(name), set())
        unit = next(iter(possible)) if len(possible) == 1 else slug(name)
        if len(possible) != 1 and row["source_id"].startswith("TG_"):
            from scripts.normalize_tiengiang_dry_bulletins_20261129 import slug as tg_slug
            unit = tiengiang_key(tg_slug(name), name)
        day = row["peak_date_local"] or row["window_end_local"][:10]
        item = normalized(dict(unit=unit, day=day, observation_date=day,
                               observation_time_local=row["peak_time_local"],
                               period_start=row["window_start_local"], period_end=row["window_end_local"],
                               observation_class="OBSERVATION", statistic="period_max", parameter_family="SALINITY_REPORTED",
                               parameter="salinity", value_native=row["salinity_g_l"], unit_native="g/L",
                               source_dataset=row["source_id"], source_station_id=name, station_name_vi=name,
                               quality_flag="USER_CSV_TRANSCRIPTION_UNVERIFIED", rights_class="INTERNAL",
                               rights_status="source bulletin; redistribution unverified", source_file=str(PUBLIC_CSV.relative_to(ROOT)),
                               source_row=str(line), source_ref=row["source_url"],
                               time_precision="period; peak clock only when supplied"), "user_csv")
        if item:
            candidates.append(item)
    for line, row in enumerate(read(PUBLIC_HTTP), 2):
        if row['labels_mapped'] != 'True':
            continue
        name = row['station']
        possible = names.get(slug(name), set())
        unit = next(iter(possible)) if len(possible) == 1 else slug(name)
        source_file = str((PUBLIC_HTTP.parent / 'raw' / row['source_file']).relative_to(ROOT))
        source_ref = 'http://thuyloitiengiang.vn/web/thuyloitiengiang/chi-tiet-tin-tuc?id=' + re.search(r'id(\d+)', row['source_file']).group(1)
        values = [(row['date_07h'], '07:00', 'fixed_time_07h', row['value_07h_g_per_l'], '07h')]
        for peak in range(1, 5):
            label = row.get(f'peak{peak}_label', '')
            value = row.get(f'peak{peak}_g_per_l', '')
            clock = row.get(f'peak{peak}_time', '')
            if not label or not value or not clock:
                continue
            day, _, tide = label.partition(' ')
            match = re.search(r'(\d{1,2})h(\d{2})', clock)
            if not match or tide not in ('AM', 'PM'):
                continue
            values.append((day, f'{int(match[1]):02}:{int(match[2]):02}',
                           'tidal_peak_am' if tide == 'AM' else 'tidal_peak_pm', value, f'peak{peak}'))
        for day, clock, statistic, value, cell in values:
            item = normalized(dict(unit=unit, day=day, observation_date=day, observation_time_local=clock,
                                   observation_class='OBSERVATION', statistic=statistic, parameter_family='SALINITY_REPORTED',
                                   parameter='salinity', value_native=value, unit_native='g/L',
                                   source_dataset='tiengiang_http_20261208', source_station_id=name, station_name_vi=name,
                                   quality_flag='HTTP_TRANSCRIPTION_UNVERIFIED', rights_class='INTERNAL',
                                   rights_status='official bulletin; redistribution unverified', source_file=source_file,
                                   source_row=f'{line}:{cell}', source_ref=source_ref,
                                   time_precision='local time from bulletin; UTC+7'), 'public_http')
            if item:
                candidates.append(item)
    candidates.extend(operator_gap_rows())
    mapping_counts = resolve_stations(candidates, catalog)
    kept = {}
    duplicates, conflicts = [], []
    for row in candidates:
        key = identity(row)
        previous = kept.get(key)
        if previous is None:
            kept[key] = row
            continue
        a = number(previous["value_native"])
        b = number(row["value_native"])
        if a is not None and b is not None and abs(a - b) < 1e-8:
            refs = json.loads(previous["source_references"])
            refs.extend(json.loads(row["source_references"]))
            previous["source_references"] = json.dumps(refs, ensure_ascii=False)
            duplicates.append(dict(unit=row["unit"], day=row["day"], statistic=row["statistic"],
                                   kept_source=previous["source_dataset"], other_source=row["source_dataset"],
                                   reason="same identity and native value"))
        else:
            conflicts.append(dict(unit=row["unit"], day=row["day"], statistic=row["statistic"],
                                  kept_source=previous["source_dataset"], kept_value=previous["value_native"],
                                  other_source=row["source_dataset"], other_value=row["value_native"],
                                  reason="source priority: research snapshot, older release, staging; review required"))
    rows = sorted(kept.values(), key=lambda r: (r["unit"], r["day"], r["statistic"], r["observation_time_local"], r["source_dataset"]))
    review_counts = flag_for_review(rows)
    def write(name, data, fields):
        with (out / name).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(data)
    write("ec_unified.csv", rows, FIELDS)
    write("duplicates.csv", duplicates, ("unit", "day", "statistic", "kept_source", "other_source", "reason"))
    write("conflicts.csv", conflicts, ("unit", "day", "statistic", "kept_source", "kept_value", "other_source", "other_value", "reason"))
    # Existing station catalogue can add new station identities without coordinates.
    stations = json.loads(SUPPLEMENT_STATIONS.read_text(encoding="utf-8"))
    base_catalog = catalog
    known = {s["station_id"] for s in [*stations, *base_catalog["stations"]]}
    for unit in sorted({r["unit"] for r in rows} - known):
        station_rows = [r for r in rows if r["unit"] == unit]
        names = [r["station_name_vi"] for r in station_rows if r["station_name_vi"]]
        series_groups = defaultdict(list)
        for r in station_rows:
            series_groups[(r["source_dataset"], r["statistic"], r["parameter_family"])].append(r["day"])
        series = [dict(source_dataset=src, statistic=stat, parameter_family=family,
                       rights_status="internal only", rights_class="INTERNAL", rows=len(days),
                       first=min(days), last=max(days), days=len(set(days)), display_public=False, supplement=True)
                  for (src,stat,family),days in sorted(series_groups.items())]
        stations.append(dict(station_id=unit, name=names[0] if names else unit.replace("_", " ").title(), is_entity=False,
                             location=None, candidates=[], source_codes=[unit], branch=None, river_system=None,
                             chainage_km=None, source_chainage_km=None, supplement=True, public_rows=0,
                             rows=len(station_rows), days=len({r["day"] for r in station_rows}),
                             first=min(r["day"] for r in station_rows), last=max(r["day"] for r in station_rows),
                             series=series, forecast=[], capabilities={},
                             supplement_note="Trạm từ bản tin cũ; chưa xác minh tọa độ."))
    (out / "stations.json").write_text(json.dumps(stations, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    by_source_year = Counter((r["record_origin"], r["source_dataset"], r["unit"], r["day"][:4]) for r in rows)
    days_by_group = defaultdict(set)
    for r in rows:
        days_by_group[(r["record_origin"], r["source_dataset"], r["unit"], r["day"][:4])].add(r["day"])
    inventory = [dict(origin=o, source=s, station=u, year=y, rows=n, days=len(days_by_group[(o,s,u,y)]))
                 for (o,s,u,y),n in sorted(by_source_year.items())]
    write("inventory.csv", inventory, ("origin", "source", "station", "year", "rows", "days"))
    manifest = dict(version="ec_unified_20261210", timezone="Asia/Ho_Chi_Minh", rows=len(rows),
                    input_rows=len(candidates), duplicate_rows=len(duplicates), conflicting_rows=len(conflicts),
                    station_mapping=dict(sorted(mapping_counts.items())),
                    review_flags=dict(sorted(review_counts.items())),
                    source_sha256={str(p.relative_to(ROOT)): sha(p) for p in
                                   (BASE, OLDER, SUPPLEMENT, SUPPLEMENT_STATIONS, PUBLIC_CSV, PUBLIC_HTTP, ALIASES, *OPERATOR_GAP,
                                    *sorted((PUBLIC_HTTP.parent / 'raw').glob('*.html')))},
                    files={name: sha(out / name) for name in ("ec_unified.csv", "duplicates.csv", "conflicts.csv", "stations.json", "inventory.csv")})
    (out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return manifest


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False, indent=2))
