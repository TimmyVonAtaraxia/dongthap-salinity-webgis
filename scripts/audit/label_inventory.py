"""Recompute label classes and peak completeness from the two EC tables."""
from __future__ import annotations

from pathlib import Path
import pandas as pd

SOURCE = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parents[2] / "outputs/data_quality/data_readiness_audit"
PEAKS = {"tidal_peak_am", "tidal_peak_pm"}
FIELDS = ("station", "source_id", "aggregation", "label_class", "is_converted_from_salinity",
          "n_rows", "n_station_days", "first_date", "last_date", "n_complete_days",
          "n_am_only", "n_pm_only")


def converted(source_id: str) -> bool:
    return not (source_id == "mrc_raw" or source_id.startswith("mrc_inventory"))


def label_class(source_id: str, aggregation: str) -> str:
    if aggregation in PEAKS or (not converted(source_id) and aggregation == "sample"):
        return "L1_TARGET_MATCH"
    if aggregation in {"sample", "at_07h", "max_to_morning", "period_max"}:
        return "L2_REPORTED_OTHER_AGG"
    return "L3_MODELLED"


def summarize(frame: pd.DataFrame) -> pd.DataFrame:
    records = []
    for (station, source), part in frame.groupby(["station", "source_id"], sort=True):
        daily = part[part.aggregation.isin(PEAKS)]
        peak_sets = daily.groupby("observation_date").aggregation.agg(lambda x: set(x))
        complete = sum(x == PEAKS for x in peak_sets)
        am_only = sum(x == {"tidal_peak_am"} for x in peak_sets)
        pm_only = sum(x == {"tidal_peak_pm"} for x in peak_sets)
        for aggregation, group in part.groupby("aggregation", sort=True):
            records.append({"station": station, "source_id": source, "aggregation": aggregation,
                            "label_class": label_class(source, aggregation),
                            "is_converted_from_salinity": converted(source),
                            "n_rows": len(group), "n_station_days": group.observation_date.nunique(),
                            "first_date": group.observation_date.min(), "last_date": group.observation_date.max(),
                            "n_complete_days": complete, "n_am_only": am_only, "n_pm_only": pm_only})
    return pd.DataFrame(records, columns=FIELDS)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for version, output in (("20261129", "label_inventory.csv"),
                            ("20261130", "label_inventory_20261130.csv")):
        path = SOURCE / f"data/derived/ec_unified_{version}/ec_unified.csv"
        if not path.is_file():
            continue
        result = summarize(pd.read_csv(path))
        result.to_csv(OUT / output, index=False, lineterminator="\n")
        print(version, len(result), int(result.n_rows.sum()), OUT / output)


if __name__ == "__main__":
    main()
