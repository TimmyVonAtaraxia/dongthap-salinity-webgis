"""Curated CSV/Parquet file exporter and JSONL run logger."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd

from scripts.etl_meteo.config import CURATED_DIR, LOG_FILE, STAGING_DIR

GITIGNORE_CONTENT = "raw/\ncurated/\nlogs/\n.etl.lock\n"


def ensure_staging_gitignore() -> None:
    STAGING_DIR.mkdir(parents=True, exist_ok=True)
    gi = STAGING_DIR / ".gitignore"
    if not gi.exists():
        gi.write_text(GITIGNORE_CONTENT, encoding="utf-8")


def _parquet_engine_available() -> bool:
    for mod in ("pyarrow", "fastparquet"):
        try:
            __import__(mod)
            return True
        except ImportError:
            continue
    return False


def write_curated_table(df: pd.DataFrame, stem: str) -> dict[str, str]:
    """Atomically write DataFrame as UTF-8 CSV (and Parquet when pyarrow/fastparquet exists)."""
    ensure_staging_gitignore()
    CURATED_DIR.mkdir(parents=True, exist_ok=True)
    written: dict[str, str] = {}

    csv_path = CURATED_DIR / f"{stem}.csv"
    csv_tmp = CURATED_DIR / f"{stem}.csv.tmp"
    df.to_csv(csv_tmp, index=False, encoding="utf-8", lineterminator="\n")
    os.replace(csv_tmp, csv_path)
    written["csv"] = str(csv_path)

    if _parquet_engine_available():
        pq_path = CURATED_DIR / f"{stem}.parquet"
        pq_tmp = CURATED_DIR / f"{stem}.parquet.tmp"
        df.to_parquet(pq_tmp, index=False)
        os.replace(pq_tmp, pq_path)
        written["parquet"] = str(pq_path)

    return written


def append_run_log(entry: dict) -> Path:
    ensure_staging_gitignore()
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    with LOG_FILE.open("a", encoding="utf-8", newline="\n") as stream:
        stream.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    return LOG_FILE
