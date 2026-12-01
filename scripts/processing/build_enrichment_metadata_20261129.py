"""Build station master and source catalog from preserved manifests."""
from __future__ import annotations

from collections import defaultdict
from hashlib import sha256
import heapq
import json
from math import cos, hypot, radians
from pathlib import Path
import sqlite3
import struct
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
import sys  # noqa: E402
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
# station_master_v2 is locked: recorded paths keep the pre-refactor form (backend/paths.py recorded_path).
from backend.paths import recorded_path, source_dir  # noqa: E402
META = ROOT / "data/metadata"
EXTERNAL = ROOT / "data/external"
COORDINATES = META / "stations/station_coordinates_manual_20261129.csv"
ALIASES = META / "stations/station_alias_20261129.csv"
GRIT = ROOT / "outputs/spatial/grit_delta_network_20261029/grit_lower_mekong_subset.gpkg"
GRIT_SOURCE = recorded_path(GRIT)
AXIS_CLASSES = {"TIEN_MAIN_AXIS", "CUA_TIEU_AXIS"}
STATION_KEYS = {
    "MRC_019804": "MY_THUAN", "MRC_019805": "MY_THO", "MRC_019827": "HOA_BINH",
    "MRC_985203": "VAM_KENH", "ST_TIEN_VAMKENH": "VAM_KENH",
    "ST_TIEN_LONGHAI": "LONG_HAI", "ST_CUATRUNG_RACHMUONG": "RACH_MUONG",
    "TG_NM_NUOC_DONG_TAM": "DONG_TAM", "TG_CONG_SO_3_XA_DONG_SON_HUYEN_GO_CONG_TAY": "CONG_SO_3_ST",
}


def station_key(source_id: str) -> str:
    if source_id in STATION_KEYS:
        return STATION_KEYS[source_id]
    key = source_id.removeprefix("TG_").removeprefix("ODM_")
    if source_id.startswith("TG_"):
        for prefix in ("AN_HIEP", "MY_HOA", "VAM_MON", "CAU_CHO_GAO", "CAU_KIM_SON",
                       "CAU_PHU_PHONG", "CAU_TRUONG_CHINH_TRI", "CAU_XOAI_HOT", "BEN_DO_XUAN_DONG"):
            if key.startswith(prefix + "_"):
                return prefix
        if key.startswith("BEN_DO_RACH_VACH_"):
            return "RACH_VACH"
    return key if len(key) <= 60 else key[:47] + "_" + sha256(key.encode()).hexdigest()[:12]


def open_items_aliases() -> pd.DataFrame:
    """Map bulletin IDs to canonical IDs while leaving source CSVs untouched."""
    rows = []
    for dataset in ("bulletins_2016_2020_20261129", "nchmf_ocr_20261129"):
        path = source_dir(dataset) / "observed_salinity.csv"
        if not path.is_file():
            continue
        source = pd.read_csv(path, usecols=["station_id", "station_name"], dtype=str)
        for station_id, part in source.groupby("station_id", sort=True):
            rows.append({"source_station_id": station_id, "station_id": station_id,
                         "canonical_station": station_key(station_id),
                         "original_name": part.station_name.iloc[0]})
    return pd.DataFrame(rows, columns=["source_station_id", "station_id", "canonical_station", "original_name"])


def line_points(geometry: bytes) -> tuple:
    # GeoPackage header followed by an ordinary XY WKB LineString.
    envelopes = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}
    offset = 8 + envelopes[(geometry[3] >> 1) & 7]
    order = "<" if geometry[offset] else ">"
    kind, count = struct.unpack_from(order + "II", geometry, offset + 1)
    if kind != 2:
        raise ValueError("Expected a GRIT LineString")
    return tuple(struct.iter_unpack(order + "dd", geometry[offset + 9:offset + 9 + count * 16]))


def local_xy(point: tuple) -> tuple:
    return point[0] * 111.195 * cos(radians(10.3)), point[1] * 111.195


def grit_routes() -> list:
    """Find downstream distances to the Cửa Tiểu outlet in the local GRIT extract."""
    if not GRIT.is_file():
        return []
    audit = json.loads(GRIT.with_name("audit.json").read_text(encoding="utf-8"))
    outlet = audit["mouth_outlet_candidates"]["cua_tieu"]["global_id"]
    reversed_edges = defaultdict(list)
    lines = []
    with sqlite3.connect(GRIT.as_uri() + "?mode=ro", uri=True) as db:
        sql = "SELECT upstream_node_id, downstream_node_id, geom FROM lines WHERE cycle = 0"
        for up, down, blob in db.execute(sql):
            if up is None or down is None:
                continue
            points = tuple(map(local_xy, line_points(blob)))
            length = sum(hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(points, points[1:]))
            reversed_edges[down].append((up, length))
            lines.append((down, points, length))
    distances = {outlet: 0.0}
    queue = [(0.0, outlet)]
    while queue:
        distance, node = heapq.heappop(queue)
        if distance != distances[node]:
            continue
        for up, length in reversed_edges[node]:
            candidate = distance + length
            if candidate < distances.get(up, float("inf")):
                distances[up] = candidate
                heapq.heappush(queue, (candidate, up))
    return [(points, length, distances[down]) for down, points, length in lines if down in distances]


def project_to_grit(lon: float, lat: float, routes: list) -> tuple[float, float] | None:
    x, y = local_xy((lon, lat))
    best = None
    for points, length, downstream in routes:
        travelled = 0.0
        for (ax, ay), (bx, by) in zip(points, points[1:]):
            dx, dy = bx - ax, by - ay
            step = hypot(dx, dy)
            if step == 0:
                continue
            fraction = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / step**2))
            offset = hypot(x - ax - fraction * dx, y - ay - fraction * dy)
            candidate = (offset, downstream + length - travelled - fraction * step)
            if best is None or candidate < best:
                best = candidate
            travelled += step
    return best


def with_canonical_stations(frame: pd.DataFrame) -> pd.DataFrame:
    manual = pd.read_csv(COORDINATES).set_index("canonical_station").to_dict("index")
    frame["source_station_id"] = frame["station_id"]
    frame["canonical_station"] = frame.source_station_id.map(station_key)
    frame["station_id"] = frame.source_station_id.map(
        lambda key: key if len(key) <= 60 else key[:47] + "_" + sha256(key.encode()).hexdigest()[:12])
    routes = grit_routes()
    odm = frame[frame.source_station_id.str.startswith("ODM_")].set_index("canonical_station")
    projections = {}
    for idx, row in frame.iterrows():
        key = row.canonical_station
        coordinate = manual.get(key, {})
        for column in ("latitude", "longitude", "coordinate_confidence", "coordinate_source", "river_branch"):
            if column in coordinate and pd.notna(coordinate[column]):
                frame.at[idx, column] = coordinate[column]
        if pd.isna(frame.at[idx, "latitude"]):
            frame.at[idx, "coordinate_confidence"] = "UNKNOWN"
        default_axis = "OFFSHORE" if row.station_role.startswith(("offshore", "coastal")) else "UNKNOWN"
        axis = coordinate.get("axis_class", default_axis)
        frame.at[idx, "axis_class"] = axis
        if axis not in AXIS_CLASSES:
            continue
        lon, lat = frame.at[idx, "longitude"], frame.at[idx, "latitude"]
        if pd.notna(lon) and pd.notna(lat) and key not in projections:
            projections[key] = project_to_grit(lon, lat, routes)
        projection = projections.get(key)
        odm_distance = odm.at[key, "river_distance_to_mouth_km"] if key in odm.index else None
        odm_distance = float(odm_distance) if pd.notna(odm_distance) else None
        if projection is not None:
            offset, distance = projection
            frame.at[idx, "grit_offset_km"] = round(offset, 3)
            frame.at[idx, "grit_river_distance_km"] = round(distance, 3)
            # Mỹ Tho is an explicit map anchor. The MRC gauge is on the bank
            # and the GRIT centreline lies more than 1 km away at this bend.
            if offset > 1 and key != "MY_THO":
                frame.at[idx, "axis_class"] = "OTHER_BRANCH"
                continue
            if odm_distance is not None and abs(distance - odm_distance) > 5:
                frame.at[idx, "river_distance_match_status"] = "MISMATCH_GT_5KM"
                frame.at[idx, "river_distance_source"] = odm.at[key, "river_distance_source"]
                distance = odm_distance
            else:
                frame.at[idx, "river_distance_match_status"] = "GRIT_PROJECTED"
                frame.at[idx, "river_distance_source"] = GRIT_SOURCE
        elif odm_distance is not None:
            distance = odm_distance
            frame.at[idx, "river_distance_match_status"] = "ODM_ONLY"
            frame.at[idx, "river_distance_source"] = odm.at[key, "river_distance_source"]
        else:
            continue
        frame.at[idx, "river_distance_to_mouth_km"] = round(distance, 3)
        frame.at[idx, "chainage_km"] = round(175 - distance, 3)
    return frame


def stations() -> pd.DataFrame:
    inventory = pd.read_csv(source_dir("mrc_inventory_20261129") / "target_inventory.csv", dtype={"stationCode": str})
    odm = pd.read_csv(source_dir("odm_salinity_20261129") / "period_maxima.csv", dtype=str)
    distances = {name.strip().lower(): (part.iloc[0].river_distance_to_mouth_km, part.iloc[0].source_url)
                 for name, part in odm.groupby(odm.station_name.str.strip().str.lower())}
    rows = []
    for code, part in inventory.groupby("stationCode", dropna=False):
        first = part.iloc[0]
        distance, distance_source = distances.get(str(first.stationName).strip().lower(), (None, "unknown"))
        rows.append({"station_id": "MRC_" + str(code), "original_name": first.stationName,
            "canonical_name": first.stationName, "source": "MRC Time Series Portal",
            "latitude": first.latitude, "longitude": first.longitude,
            "coordinate_confidence": "source_metadata_unverified",
            "coordinate_source": "data/external/mrc_inventory_20261129/inventory.json",
            "river_branch": {"985203": "Cua Tieu / Song Tien", "019805": "Song Tien",
                "019804": "Song Tien", "019827": "unknown"}.get(str(code), "unknown"),
            "river_distance_to_mouth_km": distance, "river_distance_source": distance_source,
            "river_distance_match_status": "NAME_MATCH_UNVERIFIED" if distance is not None else "UNKNOWN",
            "available_variables": ";".join(sorted(set(part.parameter.dropna()))),
            "station_role": "observation_station"})
    bulletin = pd.read_csv(source_dir("new_data_search_20261029") / "official_tiengiang_salinity_2026_sep_oct_preserved.csv")
    for code, part in bulletin.groupby("station_code"):
        first = part.iloc[0]
        distance, distance_source = distances.get(str(first.station_name).strip().lower(), (None, "unknown"))
        rows.append({"station_id": code, "original_name": first.station_name,
            "canonical_name": first.station_name, "source": "Thuy loi Tien Giang bulletin",
            "latitude": first.lat_wgs84, "longitude": first.lon_wgs84,
            "coordinate_confidence": first.location_status,
            "coordinate_source": "data/external/new_data_search_20261029/official_tiengiang_salinity_2026_sep_oct_preserved.csv",
            "river_branch": "Song Tien" if "TIEN" in code else "Cua Trung",
            "river_distance_to_mouth_km": distance, "river_distance_source": distance_source,
            "river_distance_match_status": "NAME_MATCH_UNVERIFIED" if distance is not None else "UNKNOWN",
            "available_variables": "reported_salinity_g/L", "station_role": "bulletin_station"})
    for name, part in odm.groupby(odm.station_name.str.strip().str.lower()):
        first = part.iloc[0]
        rows.append({"station_id": first.station_id, "original_name": first.station_name,
            "canonical_name": first.station_name, "source": "Open Development Mekong / NCHMF",
            "latitude": None, "longitude": None, "coordinate_confidence": "not_provided",
            "coordinate_source": "unknown", "river_branch": first.river,
            "river_distance_to_mouth_km": first.river_distance_to_mouth_km,
            "river_distance_source": first.source_url,
            "river_distance_match_status": "SOURCE_REPORTED",
            "available_variables": "reported_period_max_salinity_g/L", "station_role": "reported_station"})
    for dataset in ("tiengiang_dry_bulletins_20261129", "tiengiang_dry_notices_20261129"):
        path = source_dir(dataset) / "observed_salinity.csv"
        if not path.exists():
            continue
        bulletin_rows = pd.read_csv(path, usecols=["station_id", "station_name", "source_url"])
        for code, part in bulletin_rows.groupby("station_id"):
            first = part.iloc[0]
            if any(row["station_id"] == code for row in rows):
                continue
            rows.append({"station_id": code, "original_name": first.station_name,
                "canonical_name": first.station_name, "source": "Thuy loi Tien Giang bulletin",
                "latitude": None, "longitude": None, "coordinate_confidence": "not_provided_in_bulletin",
                "coordinate_source": "unknown", "river_branch": "unknown",
                "river_distance_to_mouth_km": None, "river_distance_source": "unknown",
                "available_variables": "reported_salinity_g/L", "station_role": "bulletin_station"})
    fes = json.loads((source_dir("fes2022b_mouths_20261129") / "manifest.json").read_text(encoding="utf-8"))
    for name, point in fes["grid_selection"].items():
        rows.append({"station_id": "FES_" + name.upper(), "original_name": name,
            "canonical_name": name.replace("_", " ").title(), "source": "FES2022b",
            "latitude": point["lat"], "longitude": point["lon"],
            "coordinate_confidence": "native_ocean_grid_cell_center",
            "coordinate_source": "data/external/fes2022b_mouths_20261129/manifest.json",
            "river_branch": name.replace("_", " "), "river_distance_to_mouth_km": None,
            "river_distance_source": "unknown; grid-to-GRIT-outlet distance is in FES manifest",
            "available_variables": "simulated_astronomical_tide_cm", "station_role": "offshore_grid_proxy"})
    rows.append({"station_id": "UHSLC_VUNG_TAU_383B", "original_name": "Vung Tau-B",
        "canonical_name": "Vũng Tàu-B", "source": "UHSLC research quality hourly",
        "latitude": 10.34, "longitude": 107.0717,
        "coordinate_confidence": "source_metadata_unverified",
        "coordinate_source": "data/external/uhslc_vungtau_hourly_20261030/manifest.json",
        "river_branch": "coastal_gauge", "river_distance_to_mouth_km": None,
        "river_distance_source": "not_applicable", "available_variables": "sea_level_mm",
        "station_role": "coastal_observation_gauge"})
    return with_canonical_stations(pd.DataFrame(rows))


def catalog() -> pd.DataFrame:
    specs = [
        ("mrc_inventory_20261129", "Conductivity;Water Temperature;station inventory", "mS/m;degC", "OBSERVED", "MRC public portal"),
        ("noaa_psl_indices_20261129", "ONI;PDO", "index", "OBSERVED", "NOAA PSL"),
        ("fes2022b_mouths_20261129", "astronomical_tide", "cm", "SIMULATED", "FES2022b"),
        ("odm_salinity_20261129", "salinity period maxima", "g/L", "REPORTED_BULLETIN", "Open Development Mekong / NCHMF"),
        ("tiengiang_dry_bulletins_20261129", "tidal peak and 07h salinity", "g/L", "REPORTED_BULLETIN", "Thuy loi Tien Giang"),
        ("tiengiang_dry_notices_20261129", "max salinity to morning", "g/L", "REPORTED_BULLETIN", "Thuy loi Tien Giang"),
        ("nchmf_salinity_20261129", "period maxima and separate forecast peaks", "‰", "REPORTED_BULLETIN;FORECAST", "Đài KTTV Nam Bộ"),
        ("tiengiang_2020_attachments_20261129", "attachment inventory", "not applicable", "metadata_only", "Thuy loi Tien Giang"),
        ("gebco_2024_cuatieu_20261129", "15 arc-second elevation subset", "m", "SIMULATED", "GEBCO 2024"),
        ("source_verification_20261129", "source metadata", "not applicable", "metadata_only", "Crossref;Zenodo"),
        ("zenodo_salinity_sections_20261129", "salinity profiles", "PSS", "INTERPOLATED", "Zenodo 4395277"),
        ("zenodo_salinity_scenarios_20261129", "scenario salinity", "source-defined", "SIMULATED", "Zenodo 4772967"),
        ("zenodo_salinity_maps_metadata_20261129", "map metadata", "source-defined", "SIMULATED", "Zenodo 20003854"),
        ("zenodo_salinity_rasters_20261129", "modelled monthly salinity at station coordinates", "PSU;mS/m", "SIMULATED", "Zenodo 20003854"),
        ("new_data_search_20261029", "reported salinity", "g/L", "REPORTED_BULLETIN", "Thuy loi Tien Giang"),
        ("mrc_vamkenh_wl_2024_2026_20261129", "water level", "m", "OBSERVED", "MRC Time Series Portal"),
        ("openmeteo_cuatieu_daily_20261129", "wind;wind gust;mean sea level pressure", "m/s;degree;hPa",
         "REANALYSIS", "Open-Meteo historical weather"),
        ("copernicus_marine_cuatieu_20261129", "so;thetao;zos;uo;vo", "native NetCDF", "REANALYSIS;FORECAST", "Copernicus Marine GLORYS12 and analysis/forecast"),
        ("era5_hourly_cuatieu_20261129", "10 m wind vector;mean sea level pressure", "m/s;Pa", "REANALYSIS", "Copernicus CDS ERA5"),
        ("glofas_multipoint_20261129", "daily river discharge", "m3/s", "SIMULATED", "Copernicus EWDS GloFAS"),
        ("gtsm_cuatieu_20261129", "total water level;surge", "m", "REANALYSIS", "Copernicus CDS GTSM"),
        ("bulletins_2016_2020_20261129", "salinity period maxima;forecast ranges", "g/L", "REPORTED_BULLETIN;FORECAST", "SIWRR;KTTV Nam Bo"),
        ("nchmf_ocr_20261129", "salinity period maxima;forecast peaks", "‰", "REPORTED_BULLETIN;FORECAST", "Dai KTTV Nam Bo"),
        ("riverbed_bathymetry_20261129", "riverbed source search", "not applicable", "metadata_only", "open catalog search"),
        ("source_verification_unep_dhi", "project verification", "not applicable", "metadata_only", "UNEP-DHI"),
    ]
    rows = []
    for folder_name, variables, units, dtype, source in specs:
        folder = (ROOT / "docs/research/open_items/source_verification_unep_dhi"
                  if folder_name == "source_verification_unep_dhi" else source_dir(folder_name))
        path = folder / "manifest.json"
        if not path.exists() and folder_name == "new_data_search_20261029":
            path = folder / "official_tiengiang_salinity_manifest.json"
        if not path.exists():
            continue
        manifest = json.loads(path.read_text(encoding="utf-8"))
        cover = manifest.get("coverage", {})
        starts = [v["first"] for v in cover.values() if isinstance(v, dict) and v.get("first")]
        ends = [v["last"] for v in cover.values() if isinstance(v, dict) and v.get("last")]
        if folder_name == "fes2022b_mouths_20261129":
            starts, ends = ["2015-01-01"], ["2027-12-31"]
        if folder_name == "new_data_search_20261029":
            starts, ends = [manifest["date_start"]], [manifest["date_end"]]
        if folder_name == "gtsm_cuatieu_20261129" and manifest.get("reanalysis_coverage_end"):
            ends = [manifest["reanalysis_coverage_end"]]
        if folder_name == "zenodo_salinity_rasters_20261129" and cover.get("years"):
            starts = [f"{min(cover['years'])}-01-01"]
            ends = [f"{max(cover['years'])}-12-31"]
        rows.append({"dataset_id": folder_name, "source": source, "variables": variables, "units": units,
            "data_type": dtype, "time_start": min(starts) if starts else "unknown",
            "time_end": max(ends) if ends else "unknown", "license": str(manifest.get("license", manifest.get("license_status", "unknown"))),
            "manifest_path": recorded_path(path),
            "qa_status": manifest.get("qa_status", "legacy_not_reaudited"),
            "rows": manifest.get("normalized_rows", sum(f.get("rows") or 0 for f in manifest.get("files", [])
                if f.get("kind") == "normalized") if manifest.get("files") else manifest.get("rows", "unknown")),
            "holdout_status": "not_frozen"})
    return pd.DataFrame(rows)


if __name__ == "__main__":
    META.mkdir(parents=True, exist_ok=True)
    station_path = META / "station_master_v2.csv"
    catalog_path = META / "sources/data_catalog_20261129.csv"
    station_frame = stations()
    station_frame.to_csv(station_path, index=False, encoding="utf-8-sig")
    aliases = pd.concat([station_frame[["source_station_id", "station_id", "canonical_station", "original_name"]],
                         open_items_aliases()], ignore_index=True).drop_duplicates("source_station_id", keep="first")
    aliases.to_csv(ALIASES, index=False, encoding="utf-8-sig")
    catalog().to_csv(catalog_path, index=False, encoding="utf-8-sig")
    print(station_path)
    print(catalog_path)
