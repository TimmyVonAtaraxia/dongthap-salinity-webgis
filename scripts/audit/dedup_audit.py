"""Task 3: equivalence of dropped duplicates and cross-source copies.

Dedup key used by scripts/processing/build_ec_unified_20261129.py: station, observation_date, aggregation,
round(ec_mS_m, 1). observation_time_local is NOT in the key, so two readings at different clock
times with the same rounded value collapse to one row.
"""
from __future__ import annotations

import csv
import json

import numpy as np
import pandas as pd

if __package__ in (None, ""):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.audit import common

KEY = ["station", "observation_date", "aggregation", "rounded"]
COPY_SOURCES = ("nchmf_salinity_20261129", "odm_salinity_20261129", "new_data_search_20261029",
                "tiengiang_dry_notices_20261129", "nchmf_ocr_20261129", "bulletins_2016_2020_20261129")
BULLETIN = "tiengiang_dry_bulletins_20261129"


def blank(x) -> str:
    return "" if pd.isna(x) else str(x)


def classify(dropped: pd.Series, kept: pd.Series) -> str:
    if kept is None:
        return "KEPT_ROW_NOT_FOUND"
    if dropped.aggregation != kept.aggregation:
        return "NON_EQUIVALENT_MERGE"
    if blank(dropped.observation_time_local) != blank(kept.observation_time_local):
        return "NON_EQUIVALENT_MERGE"
    return "EQUIVALENT"


def pair_duplicates(duplicates: pd.DataFrame, unified: pd.DataFrame) -> pd.DataFrame:
    unified = unified.assign(rounded=unified.ec_mS_m.round(1))
    duplicates = duplicates.assign(rounded=duplicates.ec_mS_m.round(1))
    kept = unified.set_index(KEY)
    if kept.index.duplicated().any():
        raise ValueError("unified table is not unique on the dedup key")
    rows = []
    for item in duplicates.itertuples(index=False):
        key = (item.station, item.observation_date, item.aggregation, item.rounded)
        match = kept.loc[key] if key in kept.index else None
        k = None if match is None else pd.Series({**match.to_dict(), "station": key[0], "observation_date": key[1],
                                                  "aggregation": key[2]})
        d = pd.Series(item._asdict())
        status = classify(d, k)
        reason = ""
        if status == "NON_EQUIVALENT_MERGE":
            reason = "different_aggregation" if d.aggregation != k.aggregation else "different_observation_time_local"
        rows.append({"station": item.station, "observation_date": item.observation_date, "aggregation": item.aggregation,
                     "ec_mS_m": item.ec_mS_m, "dropped_source_id": item.source_id, "dropped_source_file": item.source_file,
                     "dropped_source_row": item.source_row, "dropped_time_local": blank(item.observation_time_local),
                     "kept_source_id": None if k is None else k.source_id,
                     "kept_source_file": None if k is None else k.source_file,
                     "kept_source_row": None if k is None else int(k.source_row),
                     "kept_time_local": None if k is None else blank(k.observation_time_local),
                     "status": status, "reason": reason})
    return pd.DataFrame(rows)


_line_cache: dict[str, list] = {}


def raw_line(relative: str, source_row: int) -> str:
    """source_row is the 1-based line number counting the header as line 1."""
    if relative not in _line_cache:
        with (common.SOURCE / relative).open(encoding="utf-8-sig", newline="") as stream:
            _line_cache[relative] = list(csv.reader(stream))
    lines = _line_cache[relative]
    header, index = lines[0], int(source_row) - 1
    if index >= len(lines):
        return "ROW_OUT_OF_RANGE"
    row = dict(zip(header, lines[index]))
    for column in ("raw_cell", "value", "salinity_observed_g_l"):
        if column in row:
            extra = row.get("observation_time") or row.get("local_datetime_assumed") or row.get("date") or ""
            agg = row.get("aggregation_type") or row.get("measurement_regime") or ""
            return f"{column}={row[column]!r}; time={extra!r}; agg={agg!r}; bulletin={row.get('bulletin_date', '')!r}"
    return json.dumps(row, ensure_ascii=False)[:300]


def cross_source_copies(unified_all: pd.DataFrame) -> pd.DataFrame:
    """Rows of secondary sources whose station/date (+-1 day) value equals a Tien Giang bulletin value."""
    bulletin = unified_all[unified_all.source_id.eq(BULLETIN)].copy()
    bulletin["day"] = pd.to_datetime(bulletin.observation_date)
    bulletin["_r"] = bulletin.ec_mS_m.round(1)
    index = bulletin.groupby("station")
    rows = []
    for source in COPY_SOURCES:
        part = unified_all[unified_all.source_id.eq(source)]
        for item in part.itertuples(index=False):
            if item.station not in index.groups:
                continue
            cand = index.get_group(item.station)
            day = pd.Timestamp(item.observation_date)
            near = cand[(cand.day - day).abs() <= pd.Timedelta(days=1)]
            same_day = near[near.day.eq(day)]
            exact = near[near._r.eq(round(item.ec_mS_m, 1))]
            rows.append({"source_id": source, "station": item.station, "observation_date": item.observation_date,
                         "aggregation": item.aggregation, "ec_mS_m": item.ec_mS_m,
                         "n_bulletin_same_day": len(same_day), "n_bulletin_pm1": len(near),
                         "value_match_pm1": len(exact) > 0,
                         "match_aggregation": ";".join(sorted(set(exact.aggregation))),
                         "match_date": ";".join(sorted(set(exact.observation_date))),
                         "bulletin_max_same_day": same_day.ec_mS_m.max() if len(same_day) else np.nan})
    return pd.DataFrame(rows)


def main() -> None:
    common.utf8_stdout()
    summary = {}
    for version, suffix in (("20261129", ""), ("20261130", "_20261130")):
        folder = common.SOURCE / f"data/derived/ec_unified_{version}"
        if not (folder / "duplicates.csv").is_file():
            continue
        unified = pd.read_csv(folder / "ec_unified.csv")
        duplicates = pd.read_csv(folder / "duplicates.csv")
        audit = pair_duplicates(duplicates, unified)
        audit.to_csv(common.OUT / f"dedup_audit{suffix}.csv", index=False, lineterminator="\n")
        sample = audit.sample(n=min(50, len(audit)), random_state=42).copy()
        sample["dropped_raw"] = [raw_line(f, r) for f, r in zip(sample.dropped_source_file, sample.dropped_source_row)]
        sample["kept_raw"] = [raw_line(f, r) if isinstance(f, str) else "" for f, r in
                              zip(sample.kept_source_file, sample.kept_source_row.fillna(0))]
        sample.to_csv(common.OUT / f"dedup_sample50{suffix}.csv", index=False, lineterminator="\n")
        copies = cross_source_copies(unified)
        copies.to_csv(common.OUT / f"cross_source_copies{suffix}.csv", index=False, lineterminator="\n")
        # Within-key conflicts: same station/day/aggregation kept with different values (not deduplicated).
        conflicts = unified[unified.aggregation.isin(common.PEAKS)].groupby(
            ["station", "observation_date", "aggregation"]).ec_mS_m.agg(["count", "min", "max"])
        conflicts = conflicts[conflicts["count"] > 1]
        conflicts.reset_index().to_csv(common.OUT / f"peak_value_conflicts{suffix}.csv", index=False, lineterminator="\n")
        summary[version] = {
            "n_duplicates": len(audit), "status_counts": audit.status.value_counts().to_dict(),
            "reason_counts": audit.reason.value_counts().to_dict(),
            "sample_status_counts": sample.status.value_counts().to_dict(),
            "copies_by_source": copies.groupby("source_id").agg(
                n=("value_match_pm1", "size"), n_with_bulletin_pm1=("n_bulletin_pm1", lambda s: int((s > 0).sum())),
                n_value_match_pm1=("value_match_pm1", "sum")).reset_index().to_dict("records"),
            "peak_station_day_agg_with_multiple_values": int(len(conflicts)),
            "peak_conflict_abs_range_median": float((conflicts["max"] - conflicts["min"]).median()) if len(conflicts) else 0.0,
        }
    text = json.dumps(summary, indent=2, ensure_ascii=False, default=int)
    (common.OUT / "dedup_summary.json").write_text(text + "\n", encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
