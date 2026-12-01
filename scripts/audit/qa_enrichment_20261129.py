"""Verify source checksums and perform a datum-independent FES tide comparison."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
import sys  # noqa: E402
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from backend.paths import source_dir  # noqa: E402
BASE = ROOT / "data/external"
DATASETS = ["mrc_inventory_20261129", "noaa_psl_indices_20261129", "fes2022b_mouths_20261129",
            "odm_salinity_20261129", "tiengiang_dry_bulletins_20261129",
            "tiengiang_dry_notices_20261129", "zenodo_salinity_sections_20261129",
            "zenodo_salinity_scenarios_20261129", "zenodo_salinity_maps_metadata_20261129",
            "source_verification_20261129", "../derived/ec_unified_20261129",
            "bulletins_2016_2020_20261129", "nchmf_ocr_20261129",
            "riverbed_bathymetry_20261129", "../../docs/research/open_items/source_verification_unep_dhi"]
OPTIONAL_DATASETS = ["mrc_vamkenh_wl_2024_2026_20261129", "openmeteo_cuatieu_daily_20261129",
                     "nchmf_salinity_20261129", "tiengiang_2020_attachments_20261129", "gebco_2024_cuatieu_20261129"]
GRID_DATASETS = ["copernicus_marine_cuatieu_20261129", "era5_hourly_cuatieu_20261129",
                 "glofas_multipoint_20261129", "gtsm_cuatieu_20261129", "zenodo_salinity_rasters_20261129"]


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def daily_range(path: Path, time_col: str, value_col: str, scale: float, min_count: int,
                station: str | None = None) -> pd.Series:
    usecols = [time_col, value_col] + (["station_id"] if station else [])
    frame = pd.read_csv(path, usecols=usecols)
    if station:
        frame = frame[frame.station_id.eq(station)]
    index = pd.to_datetime(frame[time_col], utc=True).dt.tz_convert("Asia/Ho_Chi_Minh")
    series = pd.Series(pd.to_numeric(frame[value_col], errors="coerce").to_numpy() * scale,
                       index=pd.DatetimeIndex(index))
    grouped = series.resample("D").agg(["min", "max", "count"])
    return (grouped["max"] - grouped["min"]).where(grouped["count"] >= min_count)


def compare(left: pd.Series, right: pd.Series) -> dict:
    paired = pd.concat([left.rename("fes"), right.rename("gauge")], axis=1, sort=True).dropna()
    corr = float(paired.fes.corr(paired.gauge)) if len(paired) > 2 else float("nan")
    return {"paired_days": len(paired), "daily_range_correlation": corr if math.isfinite(corr) else None,
            "daily_range_mae_cm": float((paired.fes - paired.gauge).abs().mean()) if len(paired) else None,
            "note": "Ranges only; no common vertical datum or river phase correction."}


def main() -> None:
    results = {"datasets": {}, "cross_checks": {}, "issues": []}
    locations = DATASETS + [name for name in OPTIONAL_DATASETS + GRID_DATASETS
                            if (source_dir(name) / "manifest.json").is_file()]
    for location in locations:
        folder = (source_dir(location)).resolve()
        name = folder.name
        manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
        checked = 0
        for item in manifest.get("files", []):
            path = folder / item["file"]
            if not path.exists():
                results["issues"].append(f"{name}: missing {item['file']}")
                continue
            if sha(path) != item["sha256"]:
                results["issues"].append(f"{name}: SHA-256 mismatch {item['file']}")
                continue
            checked += 1
        results["datasets"][name] = {"qa_status": manifest.get("qa_status"),
            "files_checked": checked, "files_manifested": len(manifest.get("files", [])),
            "errors": len(manifest.get("errors", [])),
            "normalized_rows": manifest.get("normalized_rows", manifest.get("rows"))}
        if name == "glofas_multipoint_20261129" and manifest.get("kratie_mrc_comparison"):
            results["cross_checks"]["glofas_vs_mrc_kratie"] = manifest["kratie_mrc_comparison"]
    mrc = pd.read_csv(source_dir("mrc_inventory_20261129") / "observations.csv")
    preserved = mrc[(mrc.station_id == "MRC_019805") & (mrc.parameter == "Conductivity")
                   & (mrc.observation_time.str.startswith("2020-03-15"))]
    results["cross_checks"]["my_tho_2020_extreme"] = {"rows": len(preserved),
        "value_mS_per_m": preserved.value.tolist(), "preserved_692": bool(len(preserved) == 1 and preserved.value.iloc[0] == 692)}
    unified = pd.read_csv(ROOT / "data/derived/ec_unified_20261129/ec_unified.csv")
    sample = unified[unified.station.eq("MY_THO") & unified.observation_date.eq("2020-03-15")
                     & unified.ec_mS_m.eq(692)]
    results["cross_checks"]["unified_my_tho_2020_extreme"] = {
        "rows": len(sample), "preserved_692": len(sample) == 1 and sample.source_id.iloc[0] == "mrc_raw",
    }
    if not results["cross_checks"]["unified_my_tho_2020_extreme"]["preserved_692"]:
        results["issues"].append("Unified EC did not preserve a single original 692 mS/m sample")
    fes = daily_range(source_dir("fes2022b_mouths_20261129") / "hourly_tide.csv", "observation_time", "value", 1.0, 24,
                      station="FES_CUA_TIEU")
    vam = daily_range(source_dir("tien_multisite_20261029_verified") / "985203_Water_Level_Telemetry_9305ab16.csv",
                      "observed_at", "value", 100.0, 80)
    vung = daily_range(source_dir("uhslc_vungtau_hourly_20261030") / "vungtau_383b_hourly.csv",
                       "time_local", "sea_level_mm", 0.1, 20)
    results["cross_checks"]["fes_vs_vam_kenh"] = compare(fes, vam)
    results["cross_checks"]["fes_vs_uhslc_vung_tau"] = compare(fes, vung)
    fes_manifest = json.loads((source_dir("fes2022b_mouths_20261129") / "manifest.json").read_text(encoding="utf-8"))
    coords = [(p["lon"], p["lat"]) for p in fes_manifest["grid_selection"].values()]
    results["cross_checks"]["fes_distinct_cells"] = len(set(coords)) == len(coords)
    path = ROOT / "docs/research/enrichment_qa_20261129.json"
    path.write_text(json.dumps(results, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    if results["issues"]:
        raise ValueError("Enrichment checksum QA failed; see report")
    print(path)


if __name__ == "__main__":
    main()
