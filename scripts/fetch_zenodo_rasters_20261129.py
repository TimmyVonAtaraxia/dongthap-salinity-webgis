"""Fetch selected Zenodo rasters and sample the Cửa Tiểu station coordinates."""

import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts.fetch_gated_sources_20261129 import downloaded_bytes, hash_file, save_manifest
from scripts.utilities.salinity_ec import ec_from_salinity

BASE = ROOT / "data/external"
FOLDER = BASE / "zenodo_salinity_rasters_20261129"
RECORD = BASE / "zenodo_salinity_maps_metadata_20261129/zenodo_record.json"
CATALOGUE = "https://zenodo.org/records/20003854"
STATIONS = ROOT / "data/metadata/station_master_v2.csv"
FILE = re.compile(r"mekong_salinity_12months_waterbody_(20\d{2})(\.tif|_flags\.tif|\.metadata\.json)")
CHUNK_BYTES = 16 * 1024**2


def select_files(record: dict, years: list[int], max_gb: float) -> list[dict]:
    if not 0 < max_gb <= 3:
        raise ValueError("Invalid budget in GB")
    selection = []
    patterns = {year: set() for year in years}
    for item in record["files"]:
        match = FILE.fullmatch(item["key"])
        if match and int(match[1]) in patterns:
            patterns[int(match[1])].add(match[2])
            if int(item["size"]) > 500_000_000:
                raise ValueError("Files exceed individual budget")
            selection.append(item)
    if not selection or any(found != {".tif", "_flags.tif", ".metadata.json"} for found in patterns.values()):
        raise ValueError("Some requested years lack required files")
    if sum(int(item["size"]) for item in selection) > max_gb * 1_000_000_000:
        raise ValueError("Requested files exceed budget")
    return sorted(selection, key=lambda item: item["key"])


def verify_download(path: Path, checksum: str) -> None:
    with path.open("rb") as stream:
        actual = "md5:" + hashlib.file_digest(stream, "md5").hexdigest()
    if checksum != actual:
        path.unlink()
        raise ValueError("Zenodo MD5 checksum mismatch")


def download_file(item: dict, folder: Path) -> Path:
    import requests

    output = folder / item["key"]
    download_url = item["links"]["self"]
    if not download_url.startswith("https://zenodo.org/api/records/20003854/files/"):
        raise ValueError("Unexpected Zenodo download URL")
    if output.is_file():
        with output.open("rb") as stream:
            checksum = "md5:" + hashlib.file_digest(stream, "md5").hexdigest()
        if checksum != item["checksum"]:
            raise ValueError("Previous file fails MD5")
        return output
    partial = output.with_suffix(output.suffix + ".part")
    size = int(item["size"])
    try:
        with requests.Session() as session, partial.open("wb") as stream:
            for start in range(0, size, CHUNK_BYTES):
                end = min(start + CHUNK_BYTES, size) - 1
                expected_range = f"bytes {start}-{end}/{size}"
                for attempt in range(3):
                    try:
                        with session.get(download_url, timeout=(30, 90), stream=True, headers={
                            "Range": f"bytes={start}-{end}", "Accept-Encoding": "identity",
                        }) as response:
                            response.raise_for_status()
                            if response.status_code == 206:
                                if response.headers.get("Content-Range") != expected_range:
                                    raise ValueError("Unexpected Zenodo Content-Range")
                            elif response.status_code != 200 or start != 0 or end != size - 1:
                                raise ValueError("Zenodo did not honor the range request")
                            for block in response.iter_content(1 << 20):
                                if stream.tell() + len(block) > end + 1:
                                    raise ValueError("Zenodo range exceeds indicated size")
                                stream.write(block)
                            if stream.tell() != end + 1:
                                raise requests.RequestException("Incomplete Zenodo range")
                        break
                    except requests.RequestException:
                        if attempt == 2:
                            raise
                        stream.seek(start)
                        stream.truncate()
        verify_download(partial, item["checksum"])
        partial.replace(output)
    finally:
        partial.unlink(missing_ok=True)
    return output


def point_values(folder: Path, years: list[int]):
    import pandas as pd
    import rasterio
    from rasterio.warp import transform

    stations = pd.read_csv(STATIONS)
    stations = (stations[stations.axis_class.eq("CUA_TIEU_AXIS")].dropna(subset=["latitude", "longitude"])
                .drop_duplicates("canonical_station"))
    values = []
    for year in sorted(set(years)):
        file = folder / f"mekong_salinity_12months_waterbody_{year}.tif"
        flags_file = folder / f"mekong_salinity_12months_waterbody_{year}_flags.tif"
        with rasterio.open(file) as raster, rasterio.open(flags_file) as flags:
            if raster.count != 12 or flags.count not in {1, 12}:
                raise ValueError("Raster should have twelve monthly bands")
            longitude, latitude = stations.longitude.tolist(), stations.latitude.tolist()
            xs, ys = transform("EPSG:4326", raster.crs, longitude, latitude)
            fx, fy = transform("EPSG:4326", flags.crs, longitude, latitude)
            for station, samples, qa in zip(stations.itertuples(),
                    raster.sample(zip(xs, ys), masked=True), flags.sample(zip(fx, fy), masked=True)):
                for month, entry in enumerate(samples, 1):
                    salinity = float(entry) if not getattr(entry, "mask", False) else float("nan")
                    flag = qa[(month - 1) % len(qa)]
                    values.append({"station": station.canonical_station, "month": f"{year}-{month:02}",
                                   "latitude": station.latitude, "longitude": station.longitude,
                                   "salinity_PSU": salinity, "ec_mS_m": ec_from_salinity(salinity),
                                   "raster_flag": None if getattr(flag, "mask", False) else int(flag),
                                   "product": "ZENODO_MODELLED_SALINITY_30M"})
    return pd.DataFrame(values)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--years", nargs="+", type=int, default=[2020, 2024])
    parser.add_argument("--max-gb", type=float, default=0.6)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    record = json.loads(RECORD.read_text(encoding="utf-8"))
    files = select_files(record, args.years, args.max_gb)
    estimated = sum(int(item["size"]) for item in files)
    additional = sum(int(item["size"]) for item in files if not (FOLDER / item["key"]).is_file())
    occupied = sum(path.stat().st_size for path in FOLDER.glob("*") if path.is_file())
    if downloaded_bytes() + occupied + additional > 3_000_000_000:
        raise ValueError("Project total exceeds 3 GB budget")
    print(json.dumps({"estimated_bytes": estimated, "file_count": len(files), "years": args.years}))
    if not args.execute:
        return 0
    if record["metadata"]["license"]["id"] != "cc-by-4.0":
        raise ValueError("Unexpected licence")
    FOLDER.mkdir(parents=True, exist_ok=True)
    manifest = {"source_id": FOLDER.name, "source_url": CATALOGUE, "license": "CC-BY-4.0",
                "retrieved_at_utc": datetime.now(timezone.utc).isoformat(), "retrieved_by": "Codex",
                "files": [], "errors": [], "coverage": {}, "time_zone": "monthly product",
                "available_at": "unknown", "unit_evidence": "PSU of a modelled raster, EC by / 0.0064",
                "source_rows": 0, "normalized_rows": 0, "source_example_rows": [], "qa_status": "DOWNLOADING"}
    try:
        for item in files:
            path = download_file(item, FOLDER)
            manifest["files"].append({"file": path.name, "url": item["links"]["self"],
                                      "bytes": path.stat().st_size, "sha256": hash_file(path),
                                      "zenodo_md5": item["checksum"]})
            print(f"Zenodo: {path.name}", flush=True)
            save_manifest(FOLDER, manifest)
        points = point_values(FOLDER, args.years)
        output = FOLDER / "point_values.csv"
        points.to_csv(output, index=False, lineterminator="\n")
        manifest["files"].append({"file": output.name, "url": CATALOGUE, "bytes": output.stat().st_size,
                                  "sha256": hash_file(output)})
        manifest.update(qa_status="NORMALIZED_MODELLED", source_rows=len(points), normalized_rows=len(points),
                        source_example_rows=points.head(3).astype(str).to_dict("records"),
                        coverage={"years": sorted(set(args.years)), "missing_values": int(points.salinity_PSU.isna().sum())})
    except Exception as exc:
        manifest["qa_status"] = "FAILED"
        manifest["errors"].append({"error": str(exc)})
        print(str(exc), file=sys.stderr)
        return 1
    finally:
        save_manifest(FOLDER, manifest)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
