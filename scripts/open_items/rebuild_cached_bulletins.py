"""Rebuild normalized SIWRR tables from the already saved source PDFs.

No network requests are made.  This preserves the original retrieval evidence
while allowing the parser and quality rules to be corrected reproducibly.
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from scripts.open_items.collect_bulletins_2016_2020 import (
    OUT, SIWRR_TARGETS, _sha256_file, mark_historical_probes, parse_siwrr_pdf,
    split_and_write_salinity_csvs,
)


def main() -> None:
    manifest_path = OUT / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    inventory_path = OUT / "source_inventory.csv"
    inventory = pd.read_csv(inventory_path, dtype=str).fillna("")
    source_urls = {
        Path(entry["file"]).stem: entry["url"]
        for entry in manifest["files"] if entry["file"].endswith(".pdf")
    }
    records = []
    for aid, bulletin_date, _, extract in SIWRR_TARGETS:
        if not extract:
            continue
        pdf_path = OUT / "siwrr" / "raw" / f"siwrr_{aid}.pdf"
        obs, fc = parse_siwrr_pdf(pdf_path.read_bytes(), source_urls[f"siwrr_{aid}"], bulletin_date)
        records.extend(obs)
        records.extend(fc)
        mask = inventory["candidate"].str.contains(f"id={aid} ", regex=False)
        inventory.loc[mask, "note"] = f"Extracted {len(obs)} observed station peaks, {len(fc)} conservative forecast table cells."
    inventory = pd.DataFrame(mark_historical_probes(inventory.to_dict("records")))
    inventory.to_csv(inventory_path, index=False, encoding="utf-8-sig")
    obs_path, fc_path = split_and_write_salinity_csvs(records, OUT)
    obs_df = pd.read_csv(obs_path, dtype=str).fillna("")
    fc_df = pd.read_csv(fc_path, dtype=str).fillna("")
    for entry in manifest["files"]:
        if entry["file"] in ("source_inventory.csv", "observed_salinity.csv", "forecast_salinity.csv"):
            path = OUT / entry["file"]
            entry["bytes"] = path.stat().st_size
            entry["sha256"] = _sha256_file(path)
    manifest["observed_rows"] = len(obs_df)
    manifest["forecast_rows"] = len(fc_df)
    manifest["normalized_rows"] = len(obs_df) + len(fc_df)
    manifest["source_rows"] = len(inventory)
    manifest["qa_status"] = "CONSERVATIVE_STATION_FILTER_RANGES_RAW_ONLY"
    manifest["forecast_numeric_rows"] = int((fc_df["value"] != "").sum())
    manifest["forecast_range_rows"] = int(fc_df["quality_flag"].str.contains("RANGE").sum())
    manifest["parser_note"] = (
        "Forecast ranges keep their source text in raw_cell and have blank value; "
        "no midpoint is invented. Only verified station names are exported. "
        "Excluded candidate text remains in the saved source PDFs."
    )
    manifest["source_example_rows"] = obs_df.head(3).to_dict("records") + fc_df.head(2).to_dict("records")
    manifest["coverage"] = {
        "observed_by_year": obs_df.observation_time.str[:4].value_counts().to_dict(),
        "observed_stations": sorted(obs_df.station_id.unique().tolist()),
        "observed_first": obs_df.observation_time.min(),
        "observed_last": obs_df.observation_time.max(),
        "forecast_by_year": fc_df.observation_time.str[:4].value_counts().to_dict(),
        "forecast_stations": sorted(fc_df.station_id.unique().tolist()),
        "forecast_first": fc_df.observation_time.min() if len(fc_df) else None,
        "forecast_last": fc_df.observation_time.max() if len(fc_df) else None,
    }
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: manifest[k] for k in ("observed_rows", "forecast_rows", "forecast_numeric_rows", "forecast_range_rows")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
