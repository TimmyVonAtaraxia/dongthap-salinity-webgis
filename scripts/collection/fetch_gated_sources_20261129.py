"""Plan and collect Copernicus subsets within the project's storage limits."""

import argparse
from collections import defaultdict, deque
from datetime import date, datetime, timedelta, timezone
from hashlib import file_digest
import json
import logging
import math
import os
from pathlib import Path
import re
from zipfile import is_zipfile, ZipFile

ROOT = Path(__file__).resolve().parents[2]
import sys  # noqa: E402
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from backend.paths import source_dir  # noqa: E402
BASE = ROOT / "data/external"
FOLDERS = {"cmems": "copernicus_marine_cuatieu_20261129", "era5": "era5_hourly_cuatieu_20261129",
           "glofas": "glofas_multipoint_20261129", "gtsm": "gtsm_cuatieu_20261129"}
SOURCES = {
    "cmems": "https://data.marine.copernicus.eu/product/GLOBAL_MULTIYEAR_PHY_001_030",
    "era5": "https://cds.climate.copernicus.eu/datasets/reanalysis-era5-single-levels",
    "glofas": "https://ewds.climate.copernicus.eu/datasets/cems-glofas-historical",
    "gtsm": "https://cds.climate.copernicus.eu/datasets/sis-water-level-change-timeseries-cmip6",
}
LICENSES = {"cmems": "Copernicus Marine Service Licence", "era5": "CC-BY-4.0",
            "glofas": "CEMS-FLOODS datasets licence", "gtsm": "CC-BY-4.0"}
DEFAULTS = {"cmems": ("2015-01-01", "2026-11-29"), "era5": ("2015-01-01", "2026-11-23"),
            "glofas": ("1985-01-01", "2026-11-26"), "gtsm": ("2015-01-01", "2024-12-31")}
GTSM_DEFERRED = ("Reanalysis kết thúc năm 2024, ngoài kỳ huấn luyện năm 2025 và kỳ "
                 "holdout 2025–2026. Hoãn theo quyết định của chủ dự án.")
OCEAN_AREA = [10.5, 106.6, 9.9, 107.1]
RIVER_AREA = [12.55, 104.8, 10.15, 106.15]
POINTS = {
    "cmems": {"CUA_TIEU": (10.2635, 106.78), "CUA_DAI": (10.1970, 106.77)},
    "era5": {"CUA_TIEU": (10.2635, 106.7504)},
    "glofas": {"KRATIE": (12.48, 106.02), "PHNOM_PENH": (11.57, 104.94),
               "TAN_CHAU": (10.80, 105.25), "CHAU_DOC": (10.70, 105.12),
               "VAM_NAO": (10.51, 105.37), "MY_THUAN": (10.2753, 105.9263)},
}
ERA5_VARIABLES = ["10m_u_component_of_wind", "10m_v_component_of_wind", "mean_sea_level_pressure"]
ERA5_AREA_SERIES = "reanalysis-era5-single-levels-timeseries"
GLOFAS_VARIABLE = "average_river_discharge_in_the_last_24_hours"
DAILY_FIELDS = ["point_id", "date_local", "variable", "value", "unit", "grid_lat", "grid_lon", "distance_km_to_point"]
MAX_FILE_MB = 500
MAX_TOTAL_MB = 3000
TRANSFER_CHUNK_BYTES = 2 * 1024**2


def inclusive_days(start: date, end: date) -> int:
    return (end - start).days + 1


def yearly_windows(start: date, end: date):
    for year in range(start.year, end.year + 1):
        yield max(start, date(year, 1, 1)), min(end, date(year, 12, 31))


def calendar_query(start: date, end: date, months_per_batch: int = 12):
    # The service ignores nonexistent dates when a full run of months is selected.
    # Split partial months so the API never includes dates outside the request.
    months = defaultdict(list)
    day = start
    while day <= end:
        months[day.month].append(day.day)
        day += timedelta(days=1)
    groups = defaultdict(list)
    for month, days in months.items():
        month_end = (date(start.year + (month == 12), month % 12 + 1, 1) - timedelta(days=1)).day
        key = "full" if len(days) == month_end else tuple(days)
        groups[key].append(f"{month:02}")
    for key, group in groups.items():
        for index in range(0, len(group), months_per_batch):
            yield {"year": [str(start.year)], "month": group[index:index + months_per_batch],
                   "day": [f"{n:02}" for n in (range(1, 32) if key == "full" else key)]}


def build_request(source: str, start: str, end: str) -> dict:
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    if first > last:
        raise ValueError("Start date is after end date")
    plan = {"source": source, "start": start, "end": end, "requests": []}
    batches = plan["requests"]
    if source == "gtsm":
        plan.update(status="DEFERRED", reason=GTSM_DEFERRED)
    elif source == "cmems":
        datasets = [
            ("glorys12", "cmems_mod_glo_phy_my_0.083deg_P1D-m", ["so", "thetao", "zos", "uo", "vo"],
             date(1993, 1, 1), date.fromisoformat("2025-12-31")),
            ("analysis_so", "cmems_mod_glo_phy-so_anfc_0.083deg_P1D-m", ["so"], date(2021, 1, 1), last),
            ("analysis_thetao", "cmems_mod_glo_phy-thetao_anfc_0.083deg_P1D-m", ["thetao"], date(2021, 1, 1), last),
            ("analysis_cur", "cmems_mod_glo_phy-cur_anfc_0.083deg_P1D-m", ["uo", "vo"], date(2021, 1, 1), last),
            ("analysis_zos", "cmems_mod_glo_phy_anfc_0.083deg_P1D-m", ["zos"], date(2021, 1, 1), last),
        ]
        for key, dataset, variables, min_date, max_date in datasets:
            begin, finish = max(first, min_date), min(last, max_date)
            if begin > finish:
                continue
            query = {"dataset_id": dataset, "variables": variables, "minimum_latitude": OCEAN_AREA[2],
                     "maximum_latitude": OCEAN_AREA[0], "minimum_longitude": OCEAN_AREA[1],
                     "maximum_longitude": OCEAN_AREA[3], "start_datetime": begin.isoformat(),
                     "end_datetime": finish.isoformat()}
            if variables != ["zos"]:
                query.update(minimum_depth=0, maximum_depth=30)
            batches.append({"name": key, "query": query,
                            "estimated_bytes": inclusive_days(begin, finish) * 10 * 9 * 32 * len(variables) * 8})
    else:
        era = source == "era5"
        if not era and source != "glofas":
            raise ValueError("Unknown source")
        groups = [(first, last, "era5")] if era else [
            (first, min(last, date(2026, 5, 31)), "consolidated"),
            (max(first, date(2026, 6, 1)), last, "intermediate"),
            # EWDS excludes 2024-12-31 from its consolidated catalogue.
            (max(first, date(2024, 12, 31)), min(last, date(2024, 12, 31)), "intermediate")]
        for begin, finish, product in groups:
            if begin > finish:
                continue
            for left, right in yearly_windows(begin, finish):
                if product == "consolidated" and left == right == date(2024, 12, 31):
                    continue
                for idx, dates in enumerate(calendar_query(left, right, months_per_batch=6 if era else 12)):
                    query = {**dates, "data_format": "netcdf", "download_format": "unarchived"}
                    if era:
                        query.update(product_type=["reanalysis"], variable=ERA5_VARIABLES,
                                     time=[f"{h:02}:00" for h in range(24)], area=OCEAN_AREA)
                    else:
                        query.update(system_version=["version_4_0"], hydrological_model=["lisflood"],
                                     product_type=[product], timespan=["time_mean"],
                                     variable=[GLOFAS_VARIABLE], area=RIVER_AREA)
                    count = len(dates["month"]) * len(dates["day"])
                    cells, fields = (20, 72) if era else (55 * 31, 1)
                    batches.append({"name": f"{product}_{left.year}_{idx + 1}", "query": query,
                                    "dataset": "reanalysis-era5-single-levels" if era else "cems-glofas-historical",
                                    "estimated_bytes": count * cells * fields * 8 + 250_000})
    return plan


def estimate_mb(request: dict) -> float:
    return request["estimated_bytes"] / 1_000_000


def era5_area_plan(start: str, end: str) -> dict:
    first, last = date.fromisoformat(start), date.fromisoformat(end)
    if first > last:
        raise ValueError("Start date is after end date")
    query = {"variable": ERA5_VARIABLES, "area": OCEAN_AREA, "date": f"{start}/{end}", "data_format": "netcdf"}
    request = {"name": "era5_area_hourly_series", "dataset": ERA5_AREA_SERIES, "query": query,
               "estimated_bytes": inclusive_days(first, last) * 24 * 3 * 20 * 8 + 250_000}
    return {"source": "era5", "start": start, "end": end, "delivery": "AREA_TIMESERIES", "requests": [request]}


def downloaded_bytes() -> int:
    folders = [source_dir(FOLDERS[key]) for key in ("cmems", "era5", "glofas")]
    folders += [source_dir(name) for name in ("mrc_vamkenh_wl_2024_2026_20261129", "openmeteo_cuatieu_daily_20261129",
                                        "zenodo_salinity_rasters_20261129", "nchmf_salinity_20261129",
                                        "gebco_2024_cuatieu_20261129")]
    return sum(path.stat().st_size for folder in folders for path in folder.rglob("*") if path.is_file())


def hash_file(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def save_manifest(folder: Path, manifest: dict) -> None:
    temporary = folder / "manifest.tmp"
    temporary.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(folder / "manifest.json")


def new_manifest(source: str) -> dict:
    return {"source_id": FOLDERS[source], "source_url": SOURCES[source], "license": LICENSES[source],
            "retrieved_at_utc": datetime.now(timezone.utc).isoformat(), "retrieved_by": "automated collection script",
            "files": [], "errors": [], "coverage": {}, "time_zone": "Asia/Ho_Chi_Minh",
            "available_at": "unknown", "unit_evidence": "Native NetCDF metadata",
            "source_rows": 0, "normalized_rows": 0, "source_example_rows": []}


def note_deferred() -> None:
    folder = source_dir(FOLDERS["gtsm"])
    folder.mkdir(parents=True, exist_ok=True)
    existing = folder / "manifest.json"
    if existing.exists() and json.loads(existing.read_text(encoding="utf-8")).get("qa_status") != "DEFERRED":
        raise ValueError("GTSM directory contains another collection")
    manifest = new_manifest("gtsm")
    manifest.update(qa_status="DEFERRED", reason=GTSM_DEFERRED, reanalysis_coverage_end="2024-12-31")
    save_manifest(folder, manifest)


class SizeLimit(ValueError):
    pass


def enforce_size(size: int) -> None:
    if size > MAX_FILE_MB * 1_000_000 or downloaded_bytes() + size > MAX_TOTAL_MB * 1_000_000:
        raise SizeLimit(f"Tệp dự kiến {size / 1_000_000:.1f} MB vượt trần dung lượng")


def cds_client(source: str):
    import cdsapi

    if source == "glofas":
        os.environ["CDSAPI_RC"] = str(Path.home() / ".ewdsapirc")
    else:
        os.environ["CDSAPI_RC"] = str(Path.home() / ".cdsapirc")
    for key in ("CDSAPI_URL", "CDSAPI_KEY"):
        os.environ.pop(key, None)
    return cdsapi.Client(quiet=True, progress=False, timeout=30, retry_max=2, sleep_max=15, delete=False)


def cmems_query(batch: dict) -> dict:
    """Use the live catalogue to clamp dates to the actual product extent."""
    import copernicusmarine as marine

    query = batch["query"].copy()
    catalogue = marine.describe(dataset_id=query["dataset_id"], disable_progress_bar=True, raise_on_error=True)
    datasets = [d for product in catalogue.products for d in product.datasets
                if d.dataset_id == query["dataset_id"]]
    if not datasets:
        raise ValueError("Copernicus Marine dataset not present in catalogue")
    services = datasets[0].versions[0].parts[0].services
    def iso_day(raw):
        if isinstance(raw, (int, float)):
            return datetime.fromtimestamp(raw / 1000, timezone.utc).date().isoformat()
        return str(raw)[:10]
    extents = [(iso_day(c.minimum_value), iso_day(c.maximum_value))
               for service in services for variable in service.variables
               if variable.short_name in query["variables"] for c in variable.coordinates
               if c.coordinate_id == "time" and c.minimum_value is not None and c.maximum_value is not None]
    if extents:
        query["start_datetime"] = max(query["start_datetime"], max(x[0] for x in extents))
        query["end_datetime"] = min(query["end_datetime"], min(x[1] for x in extents))
    return query


def download_byte_ranges(url: str, temporary: Path, size: int, chunk_bytes: int) -> None:
    import requests

    with requests.Session() as session, temporary.open("wb") as stream:
        for start in range(0, size, chunk_bytes):
            end = min(start + chunk_bytes, size) - 1
            expected = f"bytes {start}-{end}/{size}"
            for attempt in range(3):
                try:
                    with session.get(url, headers={"Range": f"bytes={start}-{end}", "Accept-Encoding": "identity"},
                                     timeout=(20, 60), stream=True) as response:
                        response.raise_for_status()
                        whole_file = response.status_code == 200 and start == 0 and end == size - 1
                        if not whole_file and (response.status_code != 206 or response.headers.get("Content-Range") != expected):
                            raise ValueError("Provider returned an unexpected byte range")
                        for block in response.iter_content(256 * 1024):
                            if stream.tell() + len(block) > end + 1:
                                raise ValueError("Byte range exceeds its declared length")
                            stream.write(block)
                        if stream.tell() != end + 1:
                            raise requests.RequestException("Incomplete byte range")
                    break
                except requests.RequestException:
                    if attempt == 2:
                        raise
                    stream.seek(start)
                    stream.truncate()


def download_provider_result(result, temporary: Path) -> None:
    size = int(result.content_length)
    occupied = temporary.stat().st_size if temporary.is_file() else 0
    if size > MAX_FILE_MB * 1_000_000 or downloaded_bytes() - occupied + size > MAX_TOTAL_MB * 1_000_000:
        raise SizeLimit("Kích thước kết quả vượt trần")
    if size <= TRANSFER_CHUNK_BYTES:
        result.download(str(temporary))
    else:
        download_byte_ranges(result.location, temporary, size, TRANSFER_CHUNK_BYTES)


def download(source: str, batch: dict, folder: Path, client, remote=None) -> tuple[Path, dict]:
    temporary = folder / f"{batch['name']}.part.nc"
    if source == "cmems":
        import copernicusmarine as marine

        query = cmems_query(batch)
        estimate = marine.subset(**query, dry_run=True, disable_progress_bar=True)
        if estimate.file_size is None:
            raise ValueError("Copernicus Marine did not return a file size estimate")
        enforce_size(math.ceil(estimate.file_size * 1_000_000))
        marine.subset(**query, output_filename=temporary.name, output_directory=folder,
                      disable_progress_bar=True, overwrite=True)
    else:
        query = batch["query"]
        result = remote.get_results() if remote is not None else client.retrieve(batch["dataset"], query)
        download_provider_result(result, temporary)
    actual_size = temporary.stat().st_size
    if actual_size > MAX_FILE_MB * 1_000_000 or downloaded_bytes() > MAX_TOTAL_MB * 1_000_000:
        temporary.unlink()
        raise SizeLimit("Kích thước thực vượt trần")
    output = folder / (batch["name"] + (".zip" if is_zipfile(temporary) else ".nc"))
    temporary.replace(output)
    return output, query


def read_points(path: Path, source: str):
    import numpy as np
    import pandas as pd
    import xarray as xr

    if is_zipfile(path):
        with ZipFile(path) as archive:
            for item in archive.infolist():
                if not item.filename.lower().endswith(".nc"):
                    continue
                if item.file_size > MAX_FILE_MB * 1_000_000:
                    raise SizeLimit("NetCDF nén vượt trần sau khi giải nén")
                with xr.open_dataset(archive.read(item), engine="h5netcdf") as dataset:
                    yield from extract_series(dataset, source, np, pd)
    else:
        with xr.open_dataset(path) as dataset:
            yield from extract_series(dataset, source, np, pd)


def extract_series(dataset, source, np, pd):
    coordinates = {"lat": ("latitude", "lat"), "lon": ("longitude", "lon"),
                   "time": ("valid_time", "time", "date", "forecast_reference_time")}
    lat, lon, time = (next((name for name in coordinates[key] if name in dataset.dims), None)
                      for key in ("lat", "lon", "time"))
    if not all((lat, lon, time)):
        raise ValueError("Unrecognized grid coordinates")
    for variable, array in dataset.data_vars.items():
        if not {lat, lon, time} <= set(array.dims):
            continue
        for extra in set(array.dims) - {lat, lon, time}:
            array = array.isel({extra: 0}) if extra == "depth" else array.squeeze(extra, drop=True)
        unit = array.attrs.get("units", "unknown")
        for point_id, (target_lat, target_lon) in POINTS[source].items():
            dy = array[lat].values[:, None] - target_lat
            dx = (array[lon].values[None, :] - target_lon) * math.cos(math.radians(target_lat))
            distances = 111.195 * np.hypot(dx, dy)
            water = array.notnull().any(time).transpose(lat, lon).values
            if not water.any():
                continue
            row, col = np.unravel_index(np.argmin(np.where(water, distances, np.inf)), distances.shape)
            point = array.isel({lat: row, lon: col})
            index = pd.to_datetime(point[time].values, utc=True).tz_convert("Asia/Ho_Chi_Minh")
            # GloFAS valid_time closes the 24-hour mean. The request day starts the interval.
            if source == "glofas":
                index = index - pd.offsets.Day(1)
            format_string = "%Y-%m-%dT%H:%M" if source == "era5" else "%Y-%m-%d"
            frame = pd.DataFrame({"date_local": index.strftime(format_string), "value": point.values})
            frame = frame.dropna(subset=["value"]).assign(
                point_id=point_id, variable=variable, unit=unit, grid_lat=float(point[lat]),
                grid_lon=float(point[lon]), distance_km_to_point=round(float(distances[row, col]), 6))
            yield frame[DAILY_FIELDS]


def write_daily(source: str, folder: Path, manifest: dict) -> None:
    import pandas as pd

    active = {batch["name"] for batch in manifest["plan"]["requests"]}
    frames = [frame for item in manifest["files"] if item.get("batch") in active
              for frame in read_points(folder / item["file"], source)]
    if not frames:
        raise ValueError("No extractable time series")
    series = pd.concat(frames, ignore_index=True)
    daily = series.drop_duplicates(["point_id", "variable", "date_local"], keep="first").copy()
    if source == "era5":
        if manifest["plan"].get("delivery") == "AREA_TIMESERIES":
            begin, end = (pd.Timestamp(manifest["plan"][key]) for key in ("start", "end"))
            expected = pd.date_range(begin + pd.Timedelta(hours=7), end + pd.Timedelta(hours=30), freq="h")
            for key in ("u10", "v10", "msl"):
                hours = pd.DatetimeIndex(pd.to_datetime(daily.loc[daily.variable.eq(key), "date_local"])).sort_values()
                if not hours.equals(expected):
                    raise ValueError(f"Incomplete hourly ERA5 coverage for {key}")
        daily["date_local"] = daily.date_local.str[:10]
        keys = [field for field in DAILY_FIELDS if field != "value"]
        summary = daily.groupby(keys, as_index=False).value.agg(["mean", "count"])
        daily = summary[summary["count"].eq(24)].rename(columns={"mean": "value"})
    daily = daily[DAILY_FIELDS].sort_values(["point_id", "variable", "date_local"])
    file = folder / "daily.csv"
    daily.to_csv(file, index=False, lineterminator="\n")
    manifest["files"].append({"file": file.name, "bytes": file.stat().st_size, "sha256": hash_file(file)})
    manifest.update(source_rows=len(series), normalized_rows=len(daily),
                    source_example_rows=daily.head(3).to_dict("records"),
                    coverage={point: {"first": group.date_local.min(), "last": group.date_local.max(),
                                      "rows": len(group)} for point, group in daily.groupby("point_id")})
    if source == "glofas":
        manifest["daily_date_basis"] = "Start date of the 24-hour GloFAS interval (NetCDF valid_time minus one day)"
        expected = pd.date_range(manifest["plan"]["start"], manifest["plan"]["end"], freq="D").strftime("%Y-%m-%d")
        manifest.pop("coverage_notes", None)
        for point in POINTS[source]:
            dates = pd.Index(daily.loc[daily.point_id.eq(point), "date_local"].unique())
            missing = expected.difference(dates)
            extra = dates.difference(expected)
            if len(missing) or len(extra):
                manifest.setdefault("coverage_notes", {})[point] = {
                    "missing_days": len(missing), "first_missing_day": missing[0] if len(missing) else None,
                    "extra_days": len(extra),
                }
        gauge = next((source_dir("mrc_kratie_discharge_20261029")).glob("014901_*.csv"), None)
        if gauge:
            observed = pd.read_csv(gauge).assign(date_local=lambda f: f.observed_at.str[:10]).rename(
                columns={"value": "observed"})
            pair = (daily[daily.point_id.eq("KRATIE") & daily.unit.isin(["m**3 s**-1", "m3 s-1", "m^3/s", "m3/s"])]
                    .merge(observed[["date_local", "observed"]].drop_duplicates("date_local"), on="date_local"))
            if len(pair) >= 2:
                manifest["kratie_mrc_comparison"] = {"n": len(pair), "r": float(pair.value.corr(pair.observed)),
                                                     "bias_m3_s": float((pair.value - pair.observed).mean())}


def failure_message(exc: Exception) -> tuple[str, str]:
    message = str(exc)
    # Keep provider classifications actionable without echoing request URLs,
    # signed paths, or text that might contain the user's authorization.
    if re.search(r"cost limits exceeded|request is too large", message, re.I):
        return "REQUEST_LIMIT", "cost limits exceeded"
    signal = re.search(r"(?i)\b(licen[cs]es? not accepted|required licen[cs]e|licen[cs]e acceptance|"
                       r"terms of use|unauthori[sz]ed|forbidden|401|403|invalid credentials)\b", message)
    if signal:
        return "AUTH_OR_LICENSE_REQUIRED", signal[0]
    if isinstance(exc, SizeLimit):
        return "SIZE_LIMIT", message
    if isinstance(exc, (ValueError, KeyError)):
        return "FAILED", type(exc).__name__
    return "FAILED", type(exc).__name__


def download_batches(source, batches, folder, client, queue_depth):
    if queue_depth == 1:
        for batch in batches:
            print(f"{source}: {batch['name']}", flush=True)
            yield batch, download(source, batch, folder, client)
        return
    service = client.client
    recent = []
    jobs = service.get_jobs(limit=8, sortby="-created")
    for job_id in jobs.request_ids:
        remote = service.get_remote(job_id)
        if remote.collection_id == batches[0]["dataset"] and remote.status in ("accepted", "running", "successful"):
            recent.append((remote.collection_id, remote.request, remote))
    queued = deque()
    for batch in batches:
        remote = next((remote for dataset, query, remote in recent
                       if dataset == batch["dataset"] and query == batch["query"]), None)
        if remote is None:
            remote = service.submit(batch["dataset"], batch["query"])
        print(f"{source}: {batch['name']} queued", flush=True)
        queued.append((batch, remote))
        if len(queued) >= queue_depth:
            ready, result = queued.popleft()
            yield ready, download(source, ready, folder, client, result)
    while queued:
        ready, result = queued.popleft()
        yield ready, download(source, ready, folder, client, result)


def execute(plan: dict, queue_depth: int = 1) -> int:
    source = plan["source"]
    if source == "gtsm":
        note_deferred()
        return 0
    folder = source_dir(FOLDERS[source])
    folder.mkdir(parents=True, exist_ok=True)
    existing = folder / "manifest.json"
    manifest = json.loads(existing.read_text(encoding="utf-8")) if existing.is_file() else new_manifest(source)
    previous = manifest.get("plan")
    if previous and previous != plan:
        area_upgrade = (source == "era5" and plan.get("delivery") == "AREA_TIMESERIES" and not previous.get("delivery")
                        and all(previous[key] == plan[key] for key in ("start", "end")))
        glofas_supplement = (source == "glofas" and all(previous[key] == plan[key] for key in ("start", "end"))
                             and plan["requests"] == [*previous["requests"], plan["requests"][-1]]
                             and plan["requests"][-1]["name"] == "intermediate_2024_1")
        if manifest["files"] and not (area_upgrade or glofas_supplement):
            raise ValueError("Existing collection uses a different range")
        manifest.setdefault("earlier_attempts", []).append({"plan": previous, "errors": manifest["errors"]})
    if plan.get("delivery") == "AREA_TIMESERIES":
        manifest["source_url"] = f"https://cds.climate.copernicus.eu/datasets/{ERA5_AREA_SERIES}"
        manifest["delivery_equivalence"] = "Same ERA5 variables, six 0.25-degree cells and all hours. Five-day overlap with the standard delivery matched exactly."
    if source == "glofas" and any(batch["name"] == "intermediate_2024_1" for batch in plan["requests"]):
        manifest["coverage_repair"] = {"date": "2024-12-31", "product": "intermediate",
                                       "reason": "EWDS excludes this date from the consolidated catalogue"}
    manifest["plan"] = plan
    manifest["errors"] = []
    manifest["qa_status"] = "DOWNLOADING"
    already_saved = {item.get("batch"): item for item in manifest["files"] if item.get("batch")}
    try:
        pending = []
        for batch in plan["requests"]:
            old = already_saved.get(batch["name"])
            if old is None:
                pending.append(batch)
            elif hash_file(folder / old["file"]) != old["sha256"]:
                raise ValueError("Existing file failed SHA-256 verification")
        client = cds_client(source) if source != "cmems" and pending else None
        depth = max(2, queue_depth) if plan.get("delivery") == "AREA_TIMESERIES" else queue_depth
        for batch, (path, query) in download_batches(source, pending, folder, client, depth if pending else 1):
            manifest["files"].append({"file": path.name, "url": manifest["source_url"], "bytes": path.stat().st_size,
                                      "sha256": hash_file(path), "batch": batch["name"], "request": query})
            save_manifest(folder, manifest)
        manifest["files"] = [item for item in manifest["files"] if item["file"] != "daily.csv"]
        write_daily(source, folder, manifest)
        manifest["qa_status"] = "NORMALIZED"
        code = 0
    except Exception as exc:
        status, reason = failure_message(exc)
        manifest["errors"].append({"status": status, "reason": reason})
        manifest["qa_status"] = status
        print(f"{source}: {status} ({reason})", flush=True)
        code = 2 if status in {"AUTH_OR_LICENSE_REQUIRED", "SIZE_LIMIT"} else 1
    save_manifest(folder, manifest)
    return code


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", choices=FOLDERS)
    parser.add_argument("--start")
    parser.add_argument("--end")
    parser.add_argument("--era5-area-series", action="store_true", help="Use the equivalent CDS optimized area time-series delivery")
    parser.add_argument("--queue-depth", choices=range(1, 5), type=int, default=1, help="Active EWDS jobs to keep queued")
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args(argv)
    start, end = DEFAULTS[args.source]
    if args.era5_area_series and args.source != "era5":
        parser.error("--era5-area-series requires the era5 source")
    if args.queue_depth != 1 and args.source != "glofas":
        parser.error("--queue-depth requires the glofas source")
    requests = era5_area_plan if args.era5_area_series else lambda first, last: build_request(args.source, first, last)
    plan = requests(args.start or start, args.end or end)
    estimate = sum(map(estimate_mb, plan["requests"]))
    default_total = sum(estimate_mb(batch) for source in ("cmems", "era5", "glofas") if source != args.source
                        for batch in build_request(source, *DEFAULTS[source])["requests"])
    exceeds = any(estimate_mb(batch) > MAX_FILE_MB for batch in plan["requests"]) or default_total + estimate > MAX_TOTAL_MB
    if not args.execute or exceeds:
        print(json.dumps({**plan, "estimated_mb": round(estimate, 3),
                          "estimated_three_sources_mb": round(default_total + estimate, 3)}, ensure_ascii=False, indent=2))
    if exceeds:
        return 2
    if args.execute:
        logging.disable(logging.CRITICAL)
        return execute(plan, args.queue_depth)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
