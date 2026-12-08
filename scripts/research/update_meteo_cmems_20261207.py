"""Cap nhat Open-Meteo (9 tram) va CMEMS (hop Cua Tieu) den ngay hien tai.

Ghi vao thu muc moi data/external/*_20261207, khong sua du lieu cu, khong ghi CSDL.
Chay: .venv-api/Scripts/python.exe -I scripts/research/update_meteo_cmems_20261207.py meteo|cmems
"""
from __future__ import annotations

import hashlib
import json
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from scripts.etl_meteo.config import DEFAULT_STATIONS  # noqa: E402

TODAY = datetime.now(timezone(timedelta(hours=7))).date()
METEO_DIR = ROOT / "data/external/openmeteo_stations_daily_20261207"
CMEMS_DIR = ROOT / "data/external/copernicus_marine_cuatieu_20261207"
DAILY = ("precipitation_sum,temperature_2m_mean,temperature_2m_max,temperature_2m_min,"
         "relative_humidity_2m_mean,pressure_msl_mean,et0_fao_evapotranspiration,shortwave_radiation_sum,"
         "wind_speed_10m_max,wind_speed_10m_mean,wind_gusts_10m_max,wind_direction_10m_dominant")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def get_json(url: str, params: dict) -> dict:
    for attempt in range(6):
        r = requests.get(url, params=params, timeout=90)
        if r.status_code == 200:
            return r.json()
        if r.status_code == 429:
            time.sleep(20 * (attempt + 1))
            continue
        r.raise_for_status()
    raise RuntimeError("Open-Meteo qua han muc")


def meteo() -> None:
    METEO_DIR.mkdir(parents=True, exist_ok=True)
    raw_dir = METEO_DIR / "raw"
    raw_dir.mkdir(exist_ok=True)
    start = date(2020, 1, 1)
    arch_end = TODAY - timedelta(days=6)
    rows, files, errors = [], [], []
    for st in DEFAULT_STATIONS:
        for kind, url, params in (
            ("archive", "https://archive-api.open-meteo.com/v1/archive",
             dict(start_date=start.isoformat(), end_date=arch_end.isoformat())),
            ("forecast_recent", "https://api.open-meteo.com/v1/forecast", dict(past_days=16, forecast_days=1)),
        ):
            p = dict(latitude=st.lat, longitude=st.lon, daily=DAILY, timezone="Asia/Ho_Chi_Minh",
                     wind_speed_unit="ms", **params)
            try:
                doc = get_json(url, p)
            except Exception as exc:  # noqa: BLE001
                errors.append(dict(station=st.station_code, kind=kind, error=str(exc)))
                continue
            f = raw_dir / f"{st.station_code}_{kind}.json"
            f.write_text(json.dumps(doc), encoding="utf-8")
            files.append(dict(file=f.relative_to(METEO_DIR).as_posix(), sha256=sha(f), retrieved_at_utc=datetime.now(timezone.utc).isoformat()))
            d = doc["daily"]
            for i, day in enumerate(d["time"]):
                rec = dict(station_code=st.station_code, date=day, source=kind)
                for k, v in d.items():
                    if k != "time":
                        rec[k] = v[i]
                rows.append(rec)
            time.sleep(1.5)
    df = pd.DataFrame(rows)
    # forecast_recent ghi de archive tren cung ngay chi khi archive thieu; ngay hom nay (chua tron) bi loai
    df["pri"] = df["source"].map({"archive": 0, "forecast_recent": 1})
    df = df.sort_values(["station_code", "date", "pri"]).drop_duplicates(["station_code", "date"], keep="first")
    df = df[df["date"] < TODAY.isoformat()].drop(columns="pri")
    out = METEO_DIR / "daily.csv"
    df.to_csv(out, index=False)
    files.append(dict(file="daily.csv", sha256=sha(out)))
    (METEO_DIR / "manifest.json").write_text(json.dumps(dict(
        source_id="openmeteo_stations_daily_20261207", license="Open-Meteo (CC BY 4.0, non-commercial free tier)",
        retrieved_at_utc=datetime.now(timezone.utc).isoformat(), today_vn=TODAY.isoformat(),
        note="Ngay hom nay (chua tron) bi loai. archive=ERA5 tre ~5 ngay, forecast_recent=mo hinh du bao/analysis.",
        stations=[s.station_code for s in DEFAULT_STATIONS], rows=len(df), files=files, errors=errors),
        ensure_ascii=False, indent=1), encoding="utf-8")
    print(df.groupby("station_code")["date"].agg(["min", "max", "count"]))
    print("errors:", errors)


def cmems() -> None:
    import copernicusmarine as cm
    import xarray as xr
    CMEMS_DIR.mkdir(parents=True, exist_ok=True)
    start = "2026-11-25"
    end = TODAY.isoformat()
    batches = [
        ("so", "cmems_mod_glo_phy-so_anfc_0.083deg_P1D-m", ["so"], True),
        ("thetao", "cmems_mod_glo_phy-thetao_anfc_0.083deg_P1D-m", ["thetao"], True),
        ("cur", "cmems_mod_glo_phy-cur_anfc_0.083deg_P1D-m", ["uo", "vo"], True),
        ("zos", "cmems_mod_glo_phy_anfc_0.083deg_P1D-m", ["zos"], False),
    ]
    files = []
    for name, ds_id, variables, depth in batches:
        kw = dict(dataset_id=ds_id, variables=variables, minimum_latitude=9.9, maximum_latitude=10.5,
                  minimum_longitude=106.6, maximum_longitude=107.1, start_datetime=start, end_datetime=end,
                  output_directory=str(CMEMS_DIR), output_filename=f"update_{name}.nc",
                  disable_progress_bar=True, overwrite=True)
        if depth:
            kw.update(minimum_depth=0, maximum_depth=30)
        cm.subset(**kw)
        p = CMEMS_DIR / f"update_{name}.nc"
        files.append(dict(file=p.name, sha256=sha(p), dataset_id=ds_id, start=start, end=end))
    # ghi lai thanh daily.csv cung dinh dang file 20261129 (diem CUA_TIEU, CUA_DAI)
    pts = {"CUA_TIEU": (10.2635, 106.7504), "CUA_DAI": (10.1667, 106.75)}
    old = pd.read_csv(ROOT / "data/external/copernicus_marine_cuatieu_20261129/daily.csv")
    grid = old.groupby("point_id")[["grid_lat", "grid_lon", "distance_km_to_point"]].first()
    units = old.groupby("variable")["unit"].first().to_dict()
    out_rows = []
    for name, *_ in batches:
        with xr.open_dataset(CMEMS_DIR / f"update_{name}.nc") as ds:
            for pid in pts:
                g = grid.loc[pid]
                sel = ds.sel(latitude=g.grid_lat, longitude=g.grid_lon, method="nearest")
                for v in ds.data_vars:
                    s = sel[v]
                    if "depth" in s.dims:
                        s = s.isel(depth=0)
                    for t, val in s.to_series().dropna().items():
                        out_rows.append(dict(point_id=pid, date_local=str(t)[:10], variable=v, value=float(val),
                                             unit=units.get(v, ""), grid_lat=g.grid_lat, grid_lon=g.grid_lon,
                                             distance_km_to_point=g.distance_km_to_point))
    new = pd.DataFrame(out_rows)
    allv = pd.concat([old, new]).drop_duplicates(["point_id", "date_local", "variable"], keep="last")
    allv = allv.sort_values(["point_id", "variable", "date_local"])
    out = CMEMS_DIR / "daily.csv"
    allv.to_csv(out, index=False)
    files.append(dict(file="daily.csv", sha256=sha(out)))
    (CMEMS_DIR / "manifest.json").write_text(json.dumps(dict(
        source_id="copernicus_marine_cuatieu_20261207", license="Copernicus Marine Service Licence",
        retrieved_at_utc=datetime.now(timezone.utc).isoformat(), today_vn=TODAY.isoformat(),
        base="data/external/copernicus_marine_cuatieu_20261129/daily.csv", files=files), indent=1), encoding="utf-8")
    print(allv.groupby(["point_id", "variable"])["date_local"].max())


if __name__ == "__main__":
    {"meteo": meteo, "cmems": cmems}[sys.argv[1]]()
