"""Preserve every cell of the processed Tran De/Dinh An salinity sections."""
from __future__ import annotations

import csv
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FOLDER = ROOT / "data/raw/salinity_models/zenodo_salinity_sections_20261129"


def main() -> None:
    manifest_path = FOLDER / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    path = FOLDER / "sections_long.csv"
    if path.exists():
        raise FileExistsError(path)
    columns = ["station_id", "observation_time", "time_precision", "available_at", "aggregation_type",
               "parameter", "value", "unit", "depth_m", "distance_from_sea_km", "tide_phase",
               "data_type", "quality_flag", "source_id", "source_file", "source_row", "source_column"]
    counts = {}
    examples = []
    with path.open("w", newline="", encoding="utf-8-sig") as stream:
        writer = csv.DictWriter(stream, fieldnames=columns)
        writer.writeheader()
        for original in sorted(FOLDER.glob("mb_*.txt")):
            parts = original.stem.split("_")
            phase, branch, date_str = parts[1:4]
            date = datetime.strptime(date_str[:8], "%Y%m%d").date().isoformat()
            all_rows = [line for line in original.read_text(encoding="utf-8").splitlines() if line and not line.startswith("#")]
            data = list(csv.reader(all_rows))
            widths = {len(row) for row in data}
            if len(widths) != 1:
                raise ValueError(f"Unequal row widths: {original.name}")
            counts[original.name] = {"rows": len(data), "columns": widths.pop(), "cells": 0, "finite_cells": 0}
            for row_index, row in enumerate(data):
                for col_index, token in enumerate(row):
                    try:
                        value = float(token)
                    except ValueError:
                        value = float("nan")
                    finite = math.isfinite(value)
                    record = {"station_id": "ZENODO_" + ("TRAN_DE" if branch == "td" else "DINH_AN"),
                        "observation_time": date, "time_precision": "date_only; exact hour unknown",
                        "available_at": "unknown", "aggregation_type": phase.upper() + "_SECTION",
                        "parameter": "practical_salinity", "value": value if finite else None, "unit": "PSS",
                        "depth_m": row_index * 0.5, "distance_from_sea_km": col_index * 3,
                        "tide_phase": phase.upper(), "data_type": "INTERPOLATED",
                        "quality_flag": "PROCESSED_SOME_INTERPOLATION_LOCATION_UNKNOWN" if finite else "MISSING_SOURCE_CELL",
                        "source_id": "zenodo_salinity_sections_20261129", "source_file": original.name,
                        "source_row": row_index + 1, "source_column": col_index + 1}
                    writer.writerow(record)
                    counts[original.name]["cells"] += 1
                    counts[original.name]["finite_cells"] += int(finite)
                    if finite and len(examples) < 3:
                        examples.append(record)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    manifest["files"].append({"file": path.name, "kind": "normalized", "bytes": path.stat().st_size,
                              "sha256": digest, "rows": sum(x["cells"] for x in counts.values())})
    manifest["coverage"] = counts
    manifest["source_example_rows"] = examples
    manifest["qa_status"] = "NORMALIZED_PROCESSED_WITH_UNKNOWN_INTERPOLATED_CELLS"
    manifest["data_type"] = "INTERPOLATED"
    manifest["unit"] = "PSS"
    manifest["time_policy"] = "Date parsed from first 8 filename digits; tide phase is known but exact hour is not."
    manifest["semantic_note"] = "Source comments say original EC was converted to practical salinity and some cells interpolated; the cells cannot be labeled direct OBSERVED."
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(path)


if __name__ == "__main__":
    main()
