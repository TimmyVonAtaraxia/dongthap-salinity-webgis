"""Validate unified EC for staging, with an explicit opt-in for database writes."""

import argparse
from datetime import date, datetime, time, timedelta, timezone
from hashlib import file_digest
import json
from pathlib import Path
import re

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "data/derived/ec_unified_20261129"
LOCAL_TZ = timezone(timedelta(hours=7))
COLUMNS = ("station_id", "observation_time", "observation_date", "time_precision", "available_at",
           "available_at_status", "parameter", "value", "unit", "depth_m", "aggregation_type",
           "source_id", "quality_flag", "data_type", "source_file", "source_row_number",
           "source_sha256", "manifest_path")


def to_staging_rows(df: pd.DataFrame, source_file: str, manifest_path: str, sha256: str) -> pd.DataFrame:
    if not source_file.strip() or not manifest_path.strip() or not re.fullmatch(r"[0-9a-f]{64}", sha256):
        raise ValueError("Staging requires a source path, manifest path and SHA-256 checksum")
    df = df.copy()
    df["source_row_number"] = np.arange(1, len(df) + 1)
    df["ec_mS_m"] = pd.to_numeric(df["ec_mS_m"], errors="coerce")
    valid = np.isfinite(df["ec_mS_m"]) & df["ec_mS_m"].ge(0)
    for key in ("station", "aggregation", "source_id"):
        valid &= df[key].fillna("").str.strip().ne("")
    rows = []
    for row in df[valid].itertuples(index=False):
        try:
            day = date.fromisoformat(row.observation_date)
            clock = row.observation_time_local
            instant = None
            if pd.notna(clock) and clock:
                local_clock = time.fromisoformat(clock)
                if local_clock.tzinfo is not None:
                    continue
                instant = datetime.combine(day, local_clock, LOCAL_TZ)
        except (TypeError, ValueError):
            continue
        rows.append(dict(station_id=row.station, observation_time=instant, observation_date=None if instant else day,
                         time_precision="instant_with_offset" if instant else "date_only", available_at=None,
                         available_at_status="unknown", parameter="ec", value=row.ec_mS_m, unit="mS/m",
                         depth_m=None, aggregation_type=row.aggregation, source_id=row.source_id,
                         quality_flag="UNVERIFIED", data_type="OBSERVED", source_file=source_file,
                         source_row_number=row.source_row_number, source_sha256=sha256, manifest_path=manifest_path))
    return pd.DataFrame(rows, columns=COLUMNS, dtype=object)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Load using libpq settings after project approval")
    args = parser.parse_args(argv)
    source = FOLDER / "ec_unified.csv"
    manifest_path = FOLDER / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    with source.open("rb") as stream:
        sha = file_digest(stream, "sha256").hexdigest()
    expected = next(item["sha256"] for item in manifest["files"] if item["file"] == source.name)
    if sha != expected:
        raise ValueError("Unified EC checksum does not match its manifest")
    df = pd.read_csv(source, keep_default_na=False)
    rows = to_staging_rows(df, source.relative_to(ROOT).as_posix(), manifest_path.relative_to(ROOT).as_posix(), sha)
    rejected = len(df) - len(rows)
    print(f"{'Apply' if args.apply else 'Dry run'}: {len(rows)} valid, {rejected} rejected.")
    for precision, count in rows.time_precision.value_counts().items():
        print(f"{precision}: {count}")
    if not args.apply:
        return 0
    if rejected:
        parser.error("Resolve rejected rows before applying the staging load")
    print("Project approval and migration 41 are required.")
    if input("Type APPLY to confirm the approved staging load: ") != "APPLY":
        return 1
    import psycopg

    with psycopg.connect(dbname="dongthap_gis") as conn, conn.cursor() as cursor:
        cursor.execute("LOCK TABLE dss_reference.enrichment_observation_staging IN SHARE ROW EXCLUSIVE MODE")
        cursor.execute("SELECT 1 FROM dss_reference.enrichment_observation_staging WHERE source_file = %s AND source_sha256 = %s LIMIT 1",
                       (source.relative_to(ROOT).as_posix(), sha))
        if cursor.fetchone():
            print("This source checksum is already loaded.")
            return 0
        with cursor.copy(f"COPY dss_reference.enrichment_observation_staging ({', '.join(COLUMNS)}) FROM STDIN") as copy:
            for row in rows.itertuples(index=False, name=None):
                copy.write_row(row)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
