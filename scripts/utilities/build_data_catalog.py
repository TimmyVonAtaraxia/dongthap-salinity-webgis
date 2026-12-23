"""Build docs/DATA_CATALOG.csv: one row per data asset unit (folder or file) of the main checkout,
plus the V4/V5 shadow stores. Read-only over data; writes only the output CSV.

  .venv\\Scripts\\python.exe -I -B scripts\\utilities\\build_data_catalog.py

Do not run inside 08:45-09:45 or 16:45-17:45 Asia/Ho_Chi_Minh (scheduler windows).

A row is an ASSET UNIT (a dataset folder, a registry, a model run folder, a log), not an independent
observation dataset. Counting rules:
- artifact_row_count = data lines of every CSV in the unit (all roles mixed: observations, rejects,
  duplicates, metrics...). It is a size indicator only.
- observation_row_count = rows of the canonical observation file only, and only where KNOWN below
  (otherwise NOT_APPLICABLE for non-observation assets, NOT_VERIFIED for observation assets).
Status vocabulary for judgement fields: VERIFIED, NOT_VERIFIED, UNKNOWN, NOT_APPLICABLE.
Consumers are classified by where a reference is found (git grep of the unit path or a distinctive
file name): runtime_web (backend/, run_webgis.py, frontend/src), runtime_scheduler (scripts/prospective,
scripts/live, V4/V5 task scripts), research (other scripts/, tools/, *.py under data/ or outputs/),
test (tests/), docs (Markdown). A string hit is a reference, not proof of a read; KNOWN overrides
record verified reads.
"""
import argparse
import csv
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXTRA_ROOTS = {"TLCN-v4": Path(__file__).resolve().parents[3] / "TLCN-v4", "TLCN-v5": Path(__file__).resolve().parents[3] / "TLCN-v5"}
NA, NV, UNK, VER = "NOT_APPLICABLE", "NOT_VERIFIED", "UNKNOWN", "VERIFIED"

# (prefix, kind, status, role). kind: raw_observation | derived_observation | simulated | forecast |
# metadata | registry | model_artifact | protocol | issue_log | live_store | gis | research_output |
# config | legacy | staging. status: SERVING | FROZEN_SERVING | SERVING_INPUT | LIVE_APPEND | FROZEN |
# ACCEPTANCE | RESEARCH | REFERENCE | RAW_SOURCE | PINNED_SOURCE | LEGACY | SUPERSEDED | HISTORICAL_COPY | STAGING.
# The lifecycle column restates status in the owner's vocabulary (ACTIVE, FROZEN, RESEARCH, STAGING,
# SUPERSEDED, LEGACY, REPRODUCIBLE, DUPLICATE_CANDIDATE; several may combine).
RULES = [
    ("data/derived/ec_unified_20261129", "derived_observation", "FROZEN_SERVING", "Bộ EC hợp nhất phục vụ dự báo ngày và bản đồ ngày"),
    ("data/derived/ec_unified_20261130", "derived_observation", "RESEARCH", "Bộ EC hợp nhất bản nghiên cứu 30/11"),
    ("data/derived/ec_peak_events_20261201", "derived_observation", "ACCEPTANCE", "Sự kiện đỉnh triều, lần xuất hiện, bản sửa, nhãn ngày đã sửa (acceptance)"),
    ("data/live", "live_store", "LIVE_APPEND", "Kho dữ liệu sống mùa 2026-27"),
    ("data/archive/prospective_v3", "protocol", "SUPERSEDED", "Bản nháp protocol chạy bóng V3 (chưa từng đăng ký scheduler)"),
    ("data/prospective", "issue_log", "LIVE_APPEND", "Sổ phát hành V2, neo hash, điểm chấm, log chu kỳ"),
    ("data/holdout/prospective", "protocol", "FROZEN", "Protocol kiểm định triển vọng (V1 lưu vết, V2 hiệu lực)"),
    ("data/holdout", "protocol", "FROZEN", "Tập holdout đóng băng của mô hình ngày V1/V2"),
    ("data/models/daily_registry.json", "registry", "FROZEN_SERVING", "Registry mô hình EC ngày"),
    ("data/models/multivariate_registry.json", "registry", "FROZEN_SERVING", "Registry mô hình EC tháng 3 trạm"),
    ("data/models/estuary_boundary_v2.json", "model_artifact", "SERVING", "Hệ số biên cửa sông V2"),
    ("data/models/future_ec_forecast_2024_2026", "forecast", "LEGACY", "Dự báo EC nghiên cứu cũ 2024-2026"),
    ("data/models", "research_output", "RESEARCH", "Tệp mô hình/đánh giá phụ"),
    ("data/research/mrc_ec_monthly_samples.csv", "derived_observation", "SERVING", "Mẫu EC tháng MRC 3 trạm (nhãn mô hình tháng)"),
    ("data/research/workspace", "derived_observation", "SERVING", "Snapshot workspace cho chế độ snapshot"),
    ("data/research/experiment_registry.json", "registry", "SERVING", "Registry thí nghiệm hồi cứu hiển thị trên web"),
    ("data/research", "research_output", "REFERENCE", "Dữ liệu nghiên cứu workspace"),
    ("data/metadata/station_master_v2.csv", "metadata", "FROZEN_SERVING", "Danh mục trạm chuẩn v2"),
    ("data/metadata/path_map.csv", "metadata", "SERVING", "Ánh xạ đường dẫn trước/sau đợt sắp xếp 02/12/2026 (backend/paths.py)"),
    ("data/metadata/stations/station_location_v5", "metadata", "SERVING", "Vị trí trạm v5: lớp ngày web 8000 và bản nạp dongthap_gis_acc"),
    ("data/archive/metadata/station_location_v4", "metadata", "SUPERSEDED", "Vị trí trạm v4: lần nạp thử cụm riêng và test"),
    ("data/archive/metadata/station_location_v3", "metadata", "SUPERSEDED", "Vị trí trạm v3: hợp đồng cột và lịch sử quyết định"),
    ("data/metadata/contracts", "config", "SERVING", "Hợp đồng dữ liệu cống"),
    ("data/metadata/gates/irrigation_gates_template.csv", "config", "REFERENCE", "Mẫu nhập cống"),
    ("data/metadata", "metadata", "REFERENCE", "Danh mục trạm, cống, nguồn, lược đồ"),
    ("data/raw/observations/mrc_conductivity", "raw_observation", "RAW_SOURCE", "EC MRC gốc Tân Châu, Mỹ Tho"),
    ("data/raw/tides", "simulated", "RAW_SOURCE", "Triều thiên văn/mực nước gốc"),
    ("data/raw", "raw_observation", "RAW_SOURCE", "Dữ liệu gốc"),
    ("data/external/multivariate_weather", "raw_observation", "SERVING_INPUT", "Khí tượng ERA5 tháng"),
    ("data/external/mrc_kratie_discharge_20261029", "raw_observation", "SERVING_INPUT", "Lưu lượng Kratie MRC"),
    ("data/raw/hydrology/tien_manual_long_20261029", "raw_observation", "SERVING_INPUT", "Mực nước Tân Châu dài hạn"),
    ("data/external/tien_manual_2024_2026_20261029", "raw_observation", "SERVING_INPUT", "Mực nước Tân Châu 2024-2026"),
    ("data/raw/salinity_models", "simulated", "RAW_SOURCE", "Bản đồ/mặt cắt/kịch bản độ mặn mô hình hóa (Zenodo)"),
    ("data/external/fes2022b", "simulated", "PINNED_SOURCE", "Triều thiên văn FES2022b tại cửa sông"),
    ("data/raw/oceanography/gtsm", "simulated", "RAW_SOURCE", "Mực nước tái phân tích GTSM"),
    ("data/raw/hydrology/glofas", "simulated", "RAW_SOURCE", "Lưu lượng tái phân tích GloFAS"),
    ("data/raw/meteorology/era5", "simulated", "RAW_SOURCE", "Tái phân tích ERA5 theo giờ"),
    ("data/external/copernicus", "simulated", "PINNED_SOURCE", "Hải dương Copernicus (analysis)"),
    ("data/research/source_discovery", "metadata", "REFERENCE", "Nhật ký tìm, rà soát và kiểm chứng nguồn"),
    ("data/external", "raw_observation", "PINNED_SOURCE", "Nguồn tải về bị ghim tại chỗ đến sau 31/05/2027 (data/external/README.md)"),
    ("data/raw/supplied/salinity_gate_compilation", "metadata", "REFERENCE", "Bộ 8 bảng chủ dự án cung cấp (trạm, cống, quy tắc, quan trắc, động lực)"),
    ("data/raw/supplied", "raw_observation", "RAW_SOURCE", "Bộ dữ liệu chủ dự án cung cấp"),
    ("data/spatial/boundaries", "gis", "SERVING", "Ranh giới hành chính Đồng Tháp, Tiền Giang"),
    ("data/spatial/river_network", "gis", "SERVING", "Hành lang sông Tiền, tuyến routes_v1, quyết định nhánh"),
    ("data/derived/pipeline_v1", "derived_observation", "LEGACY", "Đầu ra pipeline đánh số 02-10 (10/2026): EC QA, GloFAS Mỹ Tho, QA tọa độ cống, đặc trưng tháng v2"),
    ("data/staging", "staging", "STAGING", "Dữ liệu mới tiếp nhận hoặc chưa xác minh"),
    ("data/archive", "legacy", "SUPERSEDED", "Phiên bản đã bị thay thế"),
    ("runs/daily_ec_v3_candidates", "model_artifact", "RESEARCH", "Ứng viên mô hình ngày V3 (chỉ thực nghiệm)"),
    ("runs/daily_ec", "model_artifact", "FROZEN_SERVING", "Artifact mô hình EC ngày V1/V2"),
    ("runs/multivariate_ec", "model_artifact", "FROZEN_SERVING", "Artifact mô hình EC tháng 3 trạm"),
    ("runs", "research_output", "RESEARCH", "Artifact thí nghiệm cũ"),
    ("TLCN-v4:data/prospective_v4", "issue_log", "LIVE_APPEND", "Sổ chạy bóng V4, neo, log tác vụ"),
    ("TLCN-v4:data/live_v4", "live_store", "LIVE_APPEND", "Kho dữ liệu sống V4 (ECMWF single runs, telemetry Tân Châu)"),
    ("TLCN-v5:data/prospective_v4", "issue_log", "HISTORICAL_COPY", "Bản sao sổ V4 kế thừa khi tách nhánh V5; không được ghi"),
    ("TLCN-v5:data/prospective_v5", "issue_log", "LIVE_APPEND", "Sổ chạy bóng V5, neo, sự kiện"),
    ("TLCN-v5:runs/daily_ec_v5_candidates", "model_artifact", "FROZEN", "Artifact ứng viên V5 (đang chạy bóng)"),
]

# Facts verified by reading code, manifests or the acceptance report (01/12/2026).
KNOWN = {
    "data/derived/ec_unified_20261129": dict(
        canonical_path="data/derived/ec_unified_20261129/ec_unified.csv", observation_row_count=13769,
        parameter="EC", unit="mS/m (bulletin g/L ÷ 0.0064)", temporal_resolution="sample / tidal peak / 07h / period max",
        aggregation_type="per row: tidal_peak_am, tidal_peak_pm, at_07h, max_to_morning, sample, period_max",
        coordinate_status="NOT_APPLICABLE (station names only; coordinates in station_location_*)",
        producer="enrichment pipeline 29/11 (outputs/data_quality/enrichment_execution_20261129)",
        consumers_verified="backend/domain/daily_ec.py EC_FILE; backend/services/spatial_simulation.py DAILY_EC_PATH",
        runtime_dependency="YES (web)", version="20261129 (frozen, 90 locked assets)", source_of_truth="YES",
        notes="Rows also keep source_id, source_file, source_row. duplicates.csv/rejected.csv are not observations."),
    "data/derived/ec_unified_20261130": dict(
        canonical_path="data/derived/ec_unified_20261130/ec_unified.csv", observation_row_count=13838,
        parameter="EC", unit="mS/m", runtime_dependency="NO", version="20261130 research", source_of_truth="NO (research variant)"),
    "data/research/mrc_ec_monthly_samples.csv": dict(
        canonical_path="data/research/mrc_ec_monthly_samples.csv", observation_row_count=1378, parameter="Conductivity",
        unit="mS/m", temporal_resolution="one sample per month", aggregation_type="sample (not monthly mean)",
        coordinate_status="VERIFIED (3 MRC stations)", producer="scripts/processing/build_research_workspace.py",
        consumers_verified="monthly model labels; spatial_inputs monthly anchors", runtime_dependency="YES (web)",
        source_of_truth="YES (monthly labels)"),
    "data/raw/observations/mrc_conductivity": dict(canonical_path="data/raw/observations/mrc_conductivity", parameter="Conductivity", unit="mS/m",
        temporal_resolution="sample", aggregation_type="sample", coordinate_status="VERIFIED (MRC station metadata)",
        producer="MRC portal download", source_of_truth="YES (original MRC EC)", redistribution_status="MRC Non-commercial Data Use License"),
    "data/live": dict(canonical_path="data/live/ec_live_2026_27.csv", parameter="EC peaks AM/PM, 07h (bulletins); MRC, Open-Meteo, CMEMS snapshots",
        unit="mS/m", temporal_resolution="per retrieval (09:00, 17:00)", producer="scripts/prospective/run_daily_cycle.py (TLCN_DailyEC)",
        consumers_verified="run_daily_cycle.py; TLCN-v4 run_shadow_v4.py; TLCN-v5 run_shadow_v5.py (read only)",
        runtime_dependency="YES (scheduler)", source_of_truth="YES (as-of live store)", notes="Append only; retrieved_at_utc per row."),
    "data/prospective": dict(canonical_path="data/prospective/daily_issue_log.csv", producer="TLCN_DailyEC",
        consumers_verified="run_daily_cycle.py; backend/services/daily_forecast.py (/daily/issues, /prospective-summary); commit_snapshot.ps1",
        runtime_dependency="YES (scheduler, web)", source_of_truth="YES (V2 issue log)", coordinate_status=NA),
    "data/holdout/prospective_2026_27_protocol_v2.json": dict(runtime_dependency="YES (scheduler)", version="V2 (4474c16)", source_of_truth="YES"),
    "data/models/daily_registry.json": dict(runtime_dependency="YES (web, scheduler)", source_of_truth="YES",
        consumers_verified="backend/services/daily_forecast.py; scripts/prospective/run_daily_cycle.py"),
    "data/models/multivariate_registry.json": dict(runtime_dependency="YES (web)", source_of_truth="YES",
        consumers_verified="backend/domain/multivariate_ec.py load_model()"),
    "data/models/estuary_boundary_v2.json": dict(runtime_dependency="YES (web)", source_of_truth="YES",
        consumers_verified="backend/services/spatial_simulation.py estuary_config()"),
    "runs/daily_ec": dict(runtime_dependency="YES (web, scheduler)", source_of_truth="YES", version="20261129T_DAILY_V2_SERVING_5PCT (serving)"),
    "runs/multivariate_ec": dict(runtime_dependency="YES (web)", source_of_truth="YES",
        version="MYTHO 20261108T_HYDROLOGY_PRIMARY_V1; MYTHUAN 20261104T_MYTHUAN_3STATION; TANCHAU 20261023T041813Z"),
    "data/metadata/station_master_v2.csv": dict(coordinate_status="NOT_VERIFIED per station (see station_location_v5)", source_of_truth="YES (station identity)"),
    "data/metadata/stations/station_location_v5_20261201": dict(canonical_path="data/metadata/stations/station_location_v5_20261201/station_location_v5.csv",
        coordinate_status="VERIFIED/APPROXIMATE/PENDING per row (review_state)", runtime_dependency="YES (web 8000 CSV daily layer; acceptance 8016 via dongthap_gis_acc)",
        source_of_truth="YES (current station coordinates)", notes="Default in config/spatial_daily_strict.json; loaded into dongthap_gis_acc (integration acceptance 01/12: 103 rows, 5 RESEARCH anchors, STRICT 0)."),
    "data/archive/metadata/station_location_v4_20261201": dict(coordinate_status="per row", source_of_truth="NO (superseded by v5)",
        notes="Used by the private-cluster trial load and tests/test_daily_acceptance_source.py; not the loaded version."),
    "data/archive/metadata/station_location_v3_20261201": dict(coordinate_status="per row", source_of_truth="NO (contract and history)",
        notes="Manifest records original worktree paths (TLCN-spatial) as provenance."),
    "data/external/multivariate_weather": dict(parameter="precipitation, temperature, wind (ERA5 monthly)", runtime_dependency="YES (web)",
        consumers_verified="backend/repositories/multivariate_inputs.py"),
    "data/external/mrc_kratie_discharge_20261029": dict(parameter="discharge", unit="m3/s", runtime_dependency="YES (web)",
        consumers_verified="backend/repositories/hydrology_inputs.py"),
    "data/raw/hydrology/tien_manual_long_20261029": dict(parameter="water level Tan Chau", runtime_dependency="YES (web)",
        consumers_verified="backend/repositories/hydrology_inputs.py"),
    "data/external/tien_manual_2024_2026_20261029": dict(parameter="water level Tan Chau", runtime_dependency="YES (web)",
        consumers_verified="backend/repositories/hydrology_inputs.py"),
    "data/spatial/boundaries": dict(coordinate_status=VER, runtime_dependency="YES (web)", consumers_verified="backend/services/workspace.py boundaries()"),
    "data/spatial/river_network/tien_river_corridor.geojson": dict(coordinate_status=VER, runtime_dependency="YES (web)",
        consumers_verified="backend/services/spatial_simulation.py CORRIDOR_PATH"),
    "data/external/tiengiang_dry_bulletins_20261129": dict(runtime_dependency="YES (scheduler)",
        consumers_verified="scripts/live/sources.py (V2 live collector); TLCN-v4 features_v4.py"),
    "data/external/noaa_psl_indices_20261129": dict(runtime_dependency="YES (scheduler)",
        consumers_verified="TLCN-v5 scripts/v5/features_v5.py (oni)"),
    "TLCN-v4:data/prospective_v4": dict(runtime_dependency="YES (scheduler)", source_of_truth="YES (V4 shadow log)"),
    "TLCN-v4:data/live_v4": dict(runtime_dependency="YES (scheduler)", source_of_truth="YES"),
    "TLCN-v5:data/prospective_v5": dict(runtime_dependency="YES (scheduler)", source_of_truth="YES (V5 shadow log)"),
    "TLCN-v5:runs/daily_ec_v5_candidates": dict(runtime_dependency="YES (scheduler)", source_of_truth="YES"),
    # Private research data collected 02/12/2026 (GTSM, bathymetry & hydrological data). Never committed.
    "data/raw/terrain/riverbed_bathymetry_hull_vasilopoulos_2018_20261202": dict(
        canonical_path="data/raw/terrain/riverbed_bathymetry_hull_vasilopoulos_2018_20261202/extracted/VMD_Channel_BedLevels_2018/VMD_Channel_BedLevels_2018.shp",
        observation_row_count=559577, parameter="channel bed elevation Z_HonDau_m", unit="m (Hon Dau MSL, negative below)",
        temporal_resolution="single survey, May 2018", aggregation_type="point sample (single-beam echosounding), no per-point time or line id",
        time_start="2018-05", time_end="2018-05", coordinate_status="VERIFIED CRS (EPSG:32648 from .prj); no GRIT link in the source",
        producer="University of Hull (Vasilopoulos, Parsons, Le Quan); Eslami et al. 2021 data", consumers_verified="none (research only, not read by web or scheduler)",
        runtime_dependency="NO", version="20261202 (survey 2018)", source_of_truth="YES (2018 bed elevation, Hon Dau datum)",
        redistribution_status="CC BY-NC-SA 4.0 (PRIVATE, not redistributed)",
        notes="Covers both GRIT routes end to end (100% of 99.8/100.9 km with >=20 points per km) and 83% of the 213.5 km path to Tan Chau; mostly along-channel tracks (10 cross-channel passes in 143 tracks), so NOT a cross-section set. Not merged with PANGAEA 909665 (EGM2008); co-located median offset -0.96 m (diagnostic)."),
    "data/raw/oceanography/gtsm_reanalysis_v3_mouths_20261202": dict(
        canonical_path="data/raw/oceanography/gtsm_reanalysis_v3_mouths_20261202/extract", observation_row_count=1473024,
        parameter="total_water_level; storm_surge_residual (GTSM v3 reanalysis)", unit="m (mean sea level; int16 scale 0.001)", temporal_resolution="hourly (centre-of-interval mean, UTC)",
        aggregation_type="mean of 10-min values hh-30..hh+20 (verified)", time_start="2016-01-01T00:00Z", time_end="2024-12-31T23:00Z (2016, 2018 and 2021-2024 only)",
        coordinate_status="14 offshore model points; priority 16651 (18.6 km from the Cua Tieu outlet) and 16652 (16.1 km from Cua Dai)",
        producer="Copernicus C3S CDS sis-water-level-change-timeseries-cmip6 v3 (Deltares GTSM v3.0, ERA5)", consumers_verified="none (research only)", runtime_dependency="NO",
        version="v3, 144 monthly files verified complete: 2021-2024 (35,064 h per point) and 2016, 2018 (17,544 h per point); 736,512 point-hours", source_of_truth="YES (private GTSM extract); global files deleted after verification",
        redistribution_status="CC-BY-4.0 on CDS; NetCDF says Copernicus Products License (discrepancy unresolved); kept PRIVATE",
        notes="Reanalysis, never an issue-time feature. NaN kept: 70 TWL (2021-2024), 47 TWL and 92 surge (2016, 2018; fill-value collision). Time axis differs by period (int64 hours since vs float64 seconds since 1900) but UTC for both; GTSM and Hull read as UTC+7 agree at lag 0 (FES too), the repository UHSLC runs 1 h early against them. Supersedes gtsm_cuatieu_20261129 (DEFERRED, no data)."),
    "data/raw/oceanography/gtsm_cuatieu_20261129": dict(
        notes="DEFERRED record of 29/11/2026 (no data). Superseded by gtsm_reanalysis_v3_mouths_20261202 (02/12/2026)."),
    "data/raw/terrain/riverbed_bathymetry_20261129": dict(
        notes="Search inventory of 29/11/2026 (no points). Superseded by riverbed_bathymetry_hull_vasilopoulos_2018_20261202 and riverbed_bathymetry_surveys_20261202."),
    "data/raw/terrain/riverbed_bathymetry_surveys_20261202": dict(
        canonical_path="data/raw/terrain/riverbed_bathymetry_surveys_20261202/pangaea_909665_jordan_2019", parameter="bed elevation grid 1 m (Tien River, Sa Dec to Vinh Long); apex 2013/2022 points",
        unit="m (EGM2008 geoid height)", temporal_resolution="surveys 2018-05 and 2018-10 (PANGAEA); 2013 and 2022 (Zenodo apex)",
        aggregation_type="gridded 1 m (PANGAEA); point (Zenodo)", time_start="2013", time_end="2022", coordinate_status="VERIFIED CRS (EPSG:32648)",
        producer="Jordan et al. 2019 (PANGAEA 909665); Le and Hackney (Zenodo 23678830)", runtime_dependency="NO", version="20261202",
        source_of_truth="NO (vertical datum differs from Hull set; kept separate)", redistribution_status="CC-BY-4.0 (kept PRIVATE)",
        notes="Zenodo apex data lie at Phnom Penh (OUT_OF_DOMAIN). Supersedes the 20261129 search inventory as the downloaded record."),
    "data/raw/hydrology/hull_vmd_discharge_2001_2018_20261202": dict(
        canonical_path="data/raw/hydrology/hull_vmd_discharge_2001_2018_20261202/derived/discharge_long.csv.gz", observation_row_count=797688,
        parameter="discharge", unit="m3/s (signed; negative on every station)", temporal_resolution="hourly", aggregation_type="not stated (assumed instantaneous; UNVERIFIED)",
        time_start="1996-01-01 (Tan Chau); 2001-01-01 (others)", time_end="2018-12-31 (Vam Nao 2017-12-31)", coordinate_status="NONE (no coordinates in the file)",
        producer="University of Hull (Vasilopoulos, Parsons, Le Quan)", runtime_dependency="NO", version="20261202 (2001-2018)",
        source_of_truth="YES (signed hourly Q 2001-2018, 5 stations)", redistribution_status="CC BY-NC-SA 4.0 (PRIVATE, not redistributed)",
        notes="797,688 = unique station-timestamps; 806,454 physical rows incl. a duplicated Vam Nao block labelled 2017 (8,760 rows, values differ) and 6 padding rows. 788,880 theoretical - 35,040 (missing years Can Tho 2003; My Thuan 2003, 2006; Vam Nao 2018) + 43,848 (Tan Chau 1996-2000, outside metadata). Sign inferred from Q vs dH/dt and the seasonal pattern (not documented). Tan Chau 2000 spikes flagged, not removed."),
    "data/raw/hydrology/hydro_explorer_results_20261202": dict(
        canonical_path="data/raw/hydrology/hydro_explorer_results_20261202/manifest.json", observation_row_count="NOT_APPLICABLE",
        parameter="derived result tables (harmonics, ranges, discharge relation audit, coverage matrices)", unit="mixed (m, h, ratio, counts)", temporal_resolution="year / season tables",
        aggregation_type="derived", time_start="2016", time_end="2018", coordinate_status="NOT_APPLICABLE",
        producer="analysis pipeline (02/12/2026, scripts in outputs/data_acquisition_20261202_private and scripts/hydro)", runtime_dependency="YES (web: /api/v1/hydro, server-side only)",
        version="20261202", source_of_truth="NO (copies of analysis outputs; rebuild with scripts/hydro/build_explorer_results_store.py)", redistribution_status="PRIVATE (derived from Hull CC BY-NC-SA 4.0, Copernicus, FES2022b, MRC)",
        notes="Read by the hydrology explorer after sha256 check against its manifest. The yearly coverage tables were corrected on 02/12/2026 (GTSM 2016/2018 had been missing from the GTSM column); see coverage_tables_correction.json."),
    "outputs/thesis/figures": dict(
        canonical_path="outputs/thesis/figures/FIGURE_INDEX.html", observation_row_count="NOT_APPLICABLE", parameter="thesis figure library (35 figures, PNG/PDF/SVG, captions)", unit="NOT_APPLICABLE",
        temporal_resolution="NOT_APPLICABLE", aggregation_type="NOT_APPLICABLE", time_start="NOT_APPLICABLE", time_end="NOT_APPLICABLE", coordinate_status="NOT_APPLICABLE",
        producer="scripts/figures", runtime_dependency="NO", version="20261202", source_of_truth="NO (regenerate with scripts/figures/build_all.py)", redistribution_status="PRIVATE (default; derived from restricted sources)",
        notes="Git-ignored. Figures from Hull, GTSM, FES, MRC data carry their licence limits; see publication_status in figure_catalog.csv."),
    "data/raw/hydrology/hull_vmd_waterlevel_2016_2018_20261202": dict(
        canonical_path="data/raw/hydrology/hull_vmd_waterlevel_2016_2018_20261202/derived/waterlevel_long.csv.gz", observation_row_count=139744,
        parameter="water level", unit="m (datum not stated; Hon Dau-type, UNVERIFIED)", temporal_resolution="hourly", aggregation_type="not stated",
        time_start="2016-01-01 01:00", time_end="2018-12-30 23:00", coordinate_status="NONE (no coordinates in the file)",
        producer="University of Hull (Vasilopoulos, Parsons, Le Quan)", runtime_dependency="NO", version="20261202 (2016, 2018)",
        source_of_truth="YES (hourly WL at 8 stations incl. 5 estuary/coastal ones, 2016 and 2018)", redistribution_status="CC BY-NC-SA 4.0 (PRIVATE, not redistributed)",
        notes="Time zone not stated; read as UTC+7 it agrees with GTSM v3 and FES at lag 0 (hypothesis, not documented); the repository UHSLC file runs 1 h earlier; no shift applied. Binh Dai = Vung Tau + 0.397 m and Ben Trai = 1.044 x An Thuan - 0.005: 2 of the 8 series are NOT independent observations (6 independent). No station coordinates in the file."),
}

# Web runtime reads verified line by line (01/12/2026). Units with a web-code string hit that are NOT listed
# here (e.g. a source id constant or a docstring) stay "REFERENCED (web code; verify)" or NO.
WEB_READS = {
    "data/external/copernicus_marine_cuatieu_20261129": "backend/domain/daily_ec.py (sea feature daily.csv)",
    "data/research/source_discovery/ec_feature_research_20261019": "backend/services/spatial_inputs.py (era5_extra_<station>.json)",
    "data/external/fes2022b_mouths_20261129": "backend/domain/daily_ec.py TIDE_DAILY, hourly_tide.csv",
    "data/external/mrc_vamkenh_wl_2024_2026_20261129": "backend/domain/daily_ec.py (water_level_daily.csv)",
    "data/external/mythuan_weather_20261104": "backend/repositories/multivariate_inputs.py MYTHUAN_EXTERNAL",
    "data/external/openmeteo_cuatieu_daily_20261129": "backend/domain/daily_ec.py (weather daily.csv)",
    "data/raw/supplied/user_v3_review_20261015": "backend/intake.py INTAKE (Chất lượng dữ liệu tab)",
    "data/raw/salinity_models/zenodo_salinity_rasters_20261129": "backend/services/spatial_simulation.py point_values.csv",
    "data/derived/ec_peak_events_20261201": "config/spatial_daily_strict.json peak_event_dir (CORRECTED label rule)",
    "data/spatial/river_network/route_decision_20261201": "config/spatial_daily_strict.json route_decision_file",
    "data/metadata/stations/station_location_v5_20261201": "config/spatial_daily_strict.json station_location_file (daily strict layer, port 8000 CSV mode)",
    "data/metadata/gates/gate_river_link_reviewed.csv": "config/spatial_daily_strict.json gate_river_link_file",
    "data/metadata/gates/gate_crosswalk_db_catalog.csv": "config/spatial_daily_strict.json gate_crosswalk_file",
    "data/spatial/river_network/routes_v1": "config/spatial_daily_strict.json route_artifact_dir",
    "data/models/frozen_ec_gap_evaluation.json": "backend/domain/ec_gap_evaluation.py INDEX",
    "data/models/future_ec_forecast_2024_2026.csv": "backend/repositories/workspace.py estimate_rows() (legacy estimates tab)",
    "data/research/workspace.json": "backend/repositories/workspace.py load_bundle() (snapshot mode; RIA2 in postgres mode)",
    "data/research/workspace_manifest.json": "backend/repositories/workspace.py checksum",
    "data/holdout/daily_ec_holdout_20261129.json": "backend/domain/daily_ec.py HOLDOUT_FILE",
    "data/holdout/daily_ec_holdout_vam_giong_20261129.json": "backend/domain/daily_ec.py VAM_GIONG_HOLDOUT_FILE",
    "data/raw/spatial/gates/dongthap_gate_catalog_2025.pdf": "backend/api/workspace.py (file download)",
    "data/raw/meteorology/openmeteo": "backend/repositories/multivariate_inputs.py CANONICAL",
    "data/raw/supplied/salinity_gate_compilation": "backend/services/spatial_simulation.py GATE_CATALOG",
    "data/metadata/contracts": "backend/services/workspace.py read_json(data/metadata/contracts/*)",
    "runs/local_ec_backtest": "backend/services/workspace.py (experiment runs shown on web)",
}
NOT_WEB_READ = {
    "data/raw/observations/mrc_inventory_20261129": "source id constant in backend/domain/daily_anchors.py; no file read",
    "data/raw/tides/fes2022": "string match inside fes2022b_mouths path; no read",
    "data/raw/tides/fes2022b": "string match inside fes2022b_mouths path; atlas used offline to build data/external/fes2022b_mouths_20261129",
}

CONSUMER_SCOPES = {
    "runtime_web": ["backend", "run_webgis.py", "frontend/src"],
    "runtime_scheduler": ["scripts/prospective", "scripts/live"],
    "research": ["scripts", "tools", "data/*.py", "outputs/*.py"],
    "test": ["tests"],
    "docs": ["*.md"],
}
SCHEDULER_UNITS = ("data/live", "data/prospective", "data/holdout/prospective_2026_27_protocol_v2.json",
                   "data/models/daily_registry.json", "runs/daily_ec")


def units():
    def children(rel):
        p = ROOT / rel
        return [f"{rel}/{c.name}" for c in sorted(p.iterdir())] if p.is_dir() else []
    out = []
    out += [u for u in children("data/external") if not u.endswith("README.md")] + children("data/derived")
    out += ["data/metadata/station_master_v2.csv", "data/metadata/path_map.csv", "data/metadata/contracts"]
    for sub in ("stations", "gates", "sources", "schemas"):
        out += children(f"data/metadata/{sub}")
    out += children("data/spatial/boundaries") + children("data/spatial/river_network")
    out += children("data/models") + children("data/holdout")
    out += [u for u in children("data/research") if not u.endswith("source_discovery")]
    out += children("data/research/source_discovery")
    out += [f"data/raw/{a.name}/{b.name}" for a in sorted((ROOT / "data/raw").iterdir()) if a.is_dir()
            for b in sorted(a.iterdir())]
    out += ["data/live", "data/prospective", "data/staging"]
    out += children("data/archive/metadata") + ["data/archive/prospective_v3", "data/archive/models",
                                               "data/archive/legacy_analysis"]
    out += [u for u in children("data/archive") if u.endswith((".csv", ".geojson"))]
    out += children("runs")
    for tag, base in EXTRA_ROOTS.items():
        for rel in ("data/prospective_v4", "data/live_v4", "data/prospective_v5", "runs/daily_ec_v5_candidates"):
            if (base / rel).exists():
                out.append(f"{tag}:{rel}")
    return [u for u in out if (resolve(u)[0] / resolve(u)[1]).exists()]


def resolve(unit):
    if ":" in unit:
        tag, rel = unit.split(":", 1)
        return EXTRA_ROOTS[tag], rel
    return ROOT, unit


LIFECYCLE = {"FROZEN_SERVING": ["ACTIVE", "FROZEN"], "SERVING": ["ACTIVE"], "SERVING_INPUT": ["ACTIVE"],
             "LIVE_APPEND": ["ACTIVE"], "ACCEPTANCE": ["ACTIVE"], "FROZEN": ["FROZEN"], "RESEARCH": ["RESEARCH"],
             "STAGING": ["STAGING"], "SUPERSEDED": ["SUPERSEDED"], "HISTORICAL_COPY": ["SUPERSEDED"], "LEGACY": ["LEGACY"]}
# Byte-identical files found by SHA-256 on 02/12/2026 that were kept because each copy belongs to a
# different source context (its own manifest). Removed copies are listed in data/metadata/path_map.csv.
DUPLICATE_CONTEXT = {
    "data/raw/observations/ec_recovery_20261011": "4 CATRA files identical to data/research/source_discovery/source_review_20261014T065738Z",
    "data/research/source_discovery/source_review_20261014T065738Z": "4 CATRA files identical to data/raw/observations/ec_recovery_20261011",
    "data/raw/observations/nchmf_ocr_20261129": "3 source PDFs identical to data/raw/observations/nchmf_salinity_20261129/raw",
    "data/raw/observations/nchmf_salinity_20261129": "3 PDFs identical to data/raw/observations/nchmf_ocr_20261129/source_pdf",
    "data/raw/salinity_models/zenodo_salinity_scenarios_20261129": ("SWI_Projections_P50/P90/P100.npy are byte-identical, and so are the files published on Zenodo "
        "(record 4772967, only version, same md5 1fe17eff... for all three): a source-side issue, not a download "
        "error. Distinct P50/P90 values cannot be taken from these files; object arrays (Python 2.7 pickle), do not load "
        "with allow_pickle=True outside an isolated environment"),
    "data/research/source_discovery/research_tls_20261010_215230": "2 CSV identical to data/research/source_discovery/new_data_search_20261029/gfz_apel_2024",
    "data/derived/pipeline_v1": "ec/02_ec_qa_report.csv and ec/03_ec_clean.csv are byte-identical",
}


# Data quality flags (02/12/2026). The data stay untouched; the flag restricts how they may be used.
QUALITY_FLAGS = {
    "data/raw/salinity_models/zenodo_salinity_scenarios_20261129": (
        "IDENTICAL_PERCENTILE_FILES: SWI_Projections_P50/P90/P100.npy share sha256 955ec188... and Zenodo md5 "
        "1fe17eff... (record 4772967, only version). Do not use as three independent percentile scenarios."),
    "data/derived/pipeline_v1": "IDENTICAL_FILES: ec/02_ec_qa_report.csv equals ec/03_ec_clean.csv byte for byte.",
}


def lifecycle(unit, kind, status, runtime):
    tags = list(LIFECYCLE.get(status, []))
    if status in ("RAW_SOURCE", "PINNED_SOURCE", "REFERENCE"):
        tags.append("ACTIVE" if str(runtime).startswith("YES") else "RESEARCH")
    if kind in ("derived_observation", "research_output") and status not in ("RAW_SOURCE", "PINNED_SOURCE"):
        tags.append("REPRODUCIBLE")
    if unit in DUPLICATE_CONTEXT:
        tags.append("DUPLICATE_CANDIDATE")
    return ";".join(dict.fromkeys(tags)) or "RESEARCH"


def rule_for(unit):
    for prefix, *rest in RULES:
        if unit.startswith(prefix):
            return rest
    return ["research_output", "UNCLASSIFIED", ""]


def scan(path):
    files = [path] if path.is_file() else [f for f in path.rglob("*") if f.is_file() and "__pycache__" not in f.parts]
    size = sum(f.stat().st_size for f in files)
    exts = sorted({f.suffix.lower() or "(none)" for f in files})
    rows = 0
    for f in files:
        if f.suffix.lower() == ".csv" and f.stat().st_size < 200_000_000:
            with f.open("rb") as s:
                rows += max(sum(1 for _ in s) - 1, 0)
    return files, size, exts, rows


def storage_type(exts, tracked, nfiles):
    kinds = {".csv": "CSV", ".json": "JSON", ".geojson": "GeoJSON", ".nc": "NetCDF", ".tif": "GeoTIFF",
             ".tiff": "GeoTIFF", ".gpkg": "GeoPackage", ".joblib": "joblib model", ".pdf": "PDF", ".html": "HTML",
             ".xlsx": "XLSX", ".zip": "ZIP", ".md": "Markdown", ".jsonl": "JSONL", ".log": "log", ".txt": "text"}
    fmt = ";".join(sorted({kinds.get(e, e) for e in exts}))
    where = "Git" if tracked == nfiles and nfiles else ("local only (not in Git)" if tracked == 0 else "partly in Git")
    return f"file: {fmt} [{where}]"


def manifest(path):
    m = path / "manifest.json" if path.is_dir() else None
    if not m or not m.is_file():
        return None
    try:
        d = json.loads(m.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def grep_hits(needles, scopes, base):
    if base != ROOT:
        return []
    hits = set()
    for n in needles:
        res = subprocess.run(["git", "grep", "-l", "-I", "--fixed-strings", n, "--"] + scopes, cwd=ROOT,
                             capture_output=True, text=True, encoding="utf-8")
        hits |= {h for h in res.stdout.split("\n") if h}
    return sorted(hits)


def consumers(unit, rel, base):
    if base != ROOT:
        return {"runtime_scheduler": "Windows Task Scheduler TLCN_V4*/V5* (see docs/OPERATIONS_GUIDE.md)"}
    name = Path(rel).name
    needles = [rel]
    if len(name) >= 15 or any(c.isdigit() for c in name):
        needles.append(name)
    out = {}
    taken = set()
    for kind, scopes in CONSUMER_SCOPES.items():
        hits = [h for h in grep_hits(needles, scopes, base) if h not in taken and not h.startswith(rel)]
        if kind == "research":
            hits = [h for h in hits if not h.startswith(("scripts/prospective", "scripts/live"))]
        taken |= set(hits)
        if hits:
            out[kind] = ";".join(hits[:4]) + (f";(+{len(hits) - 4})" if len(hits) > 4 else "")
    return out


def tracked(rel, base):
    res = subprocess.run(["git", "ls-files", "--", rel], cwd=base, capture_output=True, text=True, encoding="utf-8")
    return len([x for x in res.stdout.split("\n") if x])


def old_catalog():
    p = ROOT / "data/metadata/sources/data_catalog_20261129.csv"
    if not p.is_file():
        return {}
    with p.open(encoding="utf-8-sig") as s:
        return {r["dataset_id"]: r for r in csv.DictReader(s)}


def first(*vals, default=UNK):
    for v in vals:
        if v not in (None, "", [], {}):
            return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)[:160]
    return default


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "docs/DATA_CATALOG.csv"))
    args = ap.parse_args()
    old = old_catalog()
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    cols = ["asset_id", "kind", "status", "lifecycle", "role", "source_of_truth", "relative_path", "canonical_path", "absolute_path",
            "storage_type", "size_mb", "files", "artifact_row_count", "observation_row_count", "parameter", "unit",
            "temporal_resolution", "aggregation_type", "time_start", "time_end", "coordinate_status", "producer",
            "consumer_runtime_web", "consumer_runtime_scheduler", "consumer_research", "consumer_test",
            "consumer_docs", "consumers_verified", "runtime_dependency", "version", "manifest", "retrieved_at",
            "redistribution_status", "git_tracked_files", "quality_flag", "scanned_at", "notes"]
    rows = []
    for unit in units():
        base, rel = resolve(unit)
        path = base / rel
        kind, status, role = rule_for(unit)
        files, size, exts, nrows = scan(path)
        man = manifest(path)
        name = Path(rel).name
        prev = old.get(name, {})
        k = KNOWN.get(unit, {})
        cons = consumers(unit, rel, base)
        n_tracked = tracked(rel, base)
        is_obs = kind in ("raw_observation", "derived_observation")
        if unit in WEB_READS:
            runtime = k.get("runtime_dependency") or "YES (web)"
            k = dict(k, consumers_verified="; ".join(x for x in (k.get("consumers_verified"), WEB_READS[unit]) if x))
        elif unit in NOT_WEB_READ:
            runtime, k = "NO", dict(k, notes=(k.get("notes", "") + " " + NOT_WEB_READ[unit]).strip())
        else:
            runtime = k.get("runtime_dependency") or ("YES (scheduler)" if unit.startswith(SCHEDULER_UNITS) else
                                                      "REFERENCED (web code; verify)" if cons.get("runtime_web") else "NO")
        lic = first(k.get("redistribution_status"), (man or {}).get("license"), prev.get("license"))
        rows.append(dict(
            asset_id=unit, kind=kind, status=status, lifecycle=lifecycle(unit, kind, status, runtime), role=role,
            source_of_truth=k.get("source_of_truth", "YES" if status in ("FROZEN_SERVING", "SERVING", "SERVING_INPUT",
                                                                         "LIVE_APPEND", "RAW_SOURCE") else "NO"),
            relative_path=rel, canonical_path=k.get("canonical_path", rel), absolute_path=str(path),
            storage_type=storage_type(exts, n_tracked, len(files)), size_mb=round(size / 1e6, 2), files=len(files),
            artifact_row_count=nrows,
            observation_row_count=k.get("observation_row_count", NV if is_obs else NA),
            parameter=first(k.get("parameter"), (man or {}).get("parameters"), (man or {}).get("variables"),
                            prev.get("variables"), default=NV if is_obs else NA),
            unit=first(k.get("unit"), (man or {}).get("units"), prev.get("units"), default=NV if is_obs else NA),
            temporal_resolution=k.get("temporal_resolution", NV if is_obs else NA),
            aggregation_type=k.get("aggregation_type", NV if is_obs else NA),
            time_start=first(k.get("time_start"), (man or {}).get("time_start"), prev.get("time_start"), default=NV if is_obs else NA),
            time_end=first(k.get("time_end"), (man or {}).get("time_end"), prev.get("time_end"), default=NV if is_obs else NA),
            coordinate_status=k.get("coordinate_status", UNK if is_obs else NA),
            producer=first(k.get("producer"), (man or {}).get("retrieved_by") and f"download by {(man or {}).get('retrieved_by')}",
                           (man or {}).get("script")),
            consumer_runtime_web=cons.get("runtime_web", ""), consumer_runtime_scheduler=cons.get("runtime_scheduler", ""),
            consumer_research=cons.get("research", ""), consumer_test=cons.get("test", ""),
            consumer_docs=cons.get("docs", ""), consumers_verified=k.get("consumers_verified", NV),
            runtime_dependency=runtime, version=k.get("version", name),
            manifest="manifest.json" if man is not None else "none",
            retrieved_at=first((man or {}).get("retrieved_at_utc"), (man or {}).get("created_at_utc"), default=NA if man is None else UNK),
            redistribution_status=lic, git_tracked_files=n_tracked, quality_flag=QUALITY_FLAGS.get(unit, ""), scanned_at=now,
            notes="; ".join(x for x in (k.get("notes", ""), DUPLICATE_CONTEXT.get(unit, "")) if x)))
    with open(args.out, "w", encoding="utf-8-sig", newline="") as s:
        w = csv.DictWriter(s, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
    print(f"{len(rows)} asset units -> {args.out}")


if __name__ == "__main__":
    main()
