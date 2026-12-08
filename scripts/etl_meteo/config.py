"""Configuration, station defaults, API parameters, and QA bounds for daily meteorology ETL."""
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
STAGING_DIR = ROOT / "data" / "staging" / "meteo_daily_etl"
RAW_DIR = STAGING_DIR / "raw"
CURATED_DIR = STAGING_DIR / "curated"
LOG_DIR = STAGING_DIR / "logs"
LOG_FILE = LOG_DIR / "etl_runs.jsonl"
LOCK_FILE = STAGING_DIR / ".etl.lock"

TZ_VN = ZoneInfo("Asia/Ho_Chi_Minh")
ERA5_LAG_DAYS = 5
STALE_LOCK_HOURS = 2.0

FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"

HOURLY_VARS = (
    "precipitation",
    "temperature_2m",
    "relative_humidity_2m",
    "et0_fao_evapotranspiration",
    "shortwave_radiation",
    "pressure_msl",
    "wind_speed_10m",
    "wind_gusts_10m",
    "wind_direction_10m",
    "vapour_pressure_deficit",
)

CORE_HOURLY_VARS = (
    "precipitation",
    "temperature_2m",
    "relative_humidity_2m",
    "pressure_msl",
    "wind_speed_10m",
)

METEO_VALUE_COLUMNS = (
    "precip_sum_mm",
    "temp_mean_c",
    "temp_max_c",
    "temp_min_c",
    "rh_mean_pct",
    "et0_sum_mm",
    "shortwave_rad_mj_m2",
    "msl_pressure_mean_hpa",
    "msl_pressure_min_hpa",
    "wind_speed_mean_ms",
    "wind_speed_max_ms",
    "wind_gust_max_ms",
    "wind_dir_dominant_deg",
    "wind_u_mean_ms",
    "wind_v_mean_ms",
    "onshore_wind_mean_ms",
    "vpd_mean_kpa",
)

# Bounds match CHECK constraints in sql/52_meteo_daily_etl.sql
QA_BOUNDS: dict[str, tuple[float, float, bool]] = {
    "precip_sum_mm": (0.0, 1000.0, True),
    "temp_mean_c": (-10.0, 55.0, True),
    "temp_max_c": (-10.0, 60.0, True),
    "temp_min_c": (-20.0, 55.0, True),
    "rh_mean_pct": (0.0, 100.0, True),
    "et0_sum_mm": (0.0, 30.0, True),
    "shortwave_rad_mj_m2": (0.0, 45.0, True),
    "msl_pressure_mean_hpa": (870.0, 1090.0, True),
    "msl_pressure_min_hpa": (870.0, 1090.0, True),
    "wind_speed_mean_ms": (0.0, 100.0, True),
    "wind_speed_max_ms": (0.0, 100.0, True),
    "wind_gust_max_ms": (0.0, 120.0, True),
    "wind_dir_dominant_deg": (0.0, 360.0, False),  # [0, 360)
    "wind_u_mean_ms": (-100.0, 100.0, True),
    "wind_v_mean_ms": (-100.0, 100.0, True),
    "onshore_wind_mean_ms": (-100.0, 100.0, True),
    "vpd_mean_kpa": (0.0, 15.0, True),
}

CORE_METEO_FIELDS = (
    "precip_sum_mm",
    "temp_mean_c",
    "temp_max_c",
    "temp_min_c",
    "rh_mean_pct",
    "msl_pressure_mean_hpa",
    "wind_speed_mean_ms",
    "wind_speed_max_ms",
)


@dataclass(frozen=True)
class MeteoStation:
    station_code: str
    station_name: str
    lat: float
    lon: float
    coordinate_quality: str
    axis_role: str
    onshore_axis_deg: float = 115.0


DEFAULT_STATIONS: tuple[MeteoStation, ...] = (
    MeteoStation("TAN_CHAU", "Tân Châu (MRC)", 10.80062008, 105.2480164, "VERIFIED", "UPSTREAM"),
    MeteoStation("MY_THUAN", "Mỹ Thuận (MRC)", 10.27532005, 105.9263229, "VERIFIED", "MIDSTREAM"),
    MeteoStation("MY_THO", "Mỹ Tho (MRC)", 10.35912163, 106.3529997, "VERIFIED", "MIDSTREAM"),
    MeteoStation("HOA_BINH", "Hòa Bình", 10.29712942, 106.5929704, "VERIFIED", "ESTUARY"),
    MeteoStation("VAM_GIONG", "Vàm Giồng", 10.300887, 106.548484, "APPROXIMATE", "DAILY_MODEL"),
    MeteoStation("LONG_HAI", "Long Hải", 10.280388, 106.654422, "APPROXIMATE", "ESTUARY"),
    MeteoStation("RACH_MUONG", "Rạch Mương", 10.254012, 106.663078, "PENDING", "DAILY_MODEL"),
    MeteoStation("VAM_KENH", "Vàm Kênh", 10.27429962, 106.7371368, "VERIFIED", "DAILY_MODEL"),
    MeteoStation("CUA_TIEU_OFFSHORE", "Biên biển Cửa Tiểu", 10.2635, 106.7504, "REFERENCE_GRID", "OFFSHORE"),
)
