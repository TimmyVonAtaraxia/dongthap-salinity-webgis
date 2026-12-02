"""Build PROJECT_OVERVIEW.html: a self-contained, offline page for the project owner.

  .venv\\Scripts\\python.exe -X utf8 scripts\\utilities\\build_project_overview.py

Inputs (read-only): docs/DATA_CATALOG.csv, docs/workspace_inventory.csv, the two model registries,
`git ls-files` of this checkout, the V2/V4/V5 issue logs (row counts and anchor check only) and the
curated tables below, which restate facts verified in PROJECT_MAP.md and docs/*.md on 01/12/2026.
Writes only PROJECT_OVERVIEW.html. Never embeds .env, .security, tmp/, pgpass, DSN passwords or account data;
paths under those prefixes are dropped from the file index. Do not run inside 08:45-09:45 or 16:45-17:45.
"""
import csv
import html
import json
import os
import subprocess
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
EXCLUDE = (".env", ".security", "tmp/", ".claude", ".vscode", "pgpass")

FUNCTIONS = [  # (chức năng, mô tả, [đường dẫn])
    ("Chạy WebGIS chính", "Build giao diện rồi mở FastAPI cổng 8000", ["start.ps1", "run_webgis.py", "backend/main.py"]),
    ("Giao diện 5 tab", "Bố cục, khởi tạo, điều hướng", ["frontend/workspace.html", "frontend/src/app/workspace.js", "frontend/src/app/navigation.js"]),
    ("Bản đồ sông, trạm, cống", "Vẽ trục sông, điểm trạm, chấm cống, nhánh kênh", ["frontend/src/features/observations-map.js", "frontend/src/features/gated-waterways.js", "frontend/src/features/point-inspection.js"]),
    ("Quan trắc và lịch sử PostgreSQL", "Lọc trạm/ngày, biểu đồ, bảng lịch sử", ["frontend/src/features/observations.js", "frontend/src/features/database-history.js", "backend/repositories/workspace.py", "backend/database.py"]),
    ("Nội suy tháng", "Tuyến tính từng chặng qua Tân Châu, Mỹ Thuận, Mỹ Tho", ["backend/domain/river_interpolation.py", "backend/services/spatial_inputs.py", "backend/services/spatial_simulation.py"]),
    ("Nội suy ngày (lớp nghiêm ngặt)", "Neo theo tuyến routes_v1, tuyến tính/log, quyết định nhánh", ["backend/domain/daily_anchors.py", "config/spatial_daily_strict.json", "frontend/src/features/daily-strict-layer.js"]),
    ("Biên cửa sông V2", "Hệ số biên hiệu chuẩn ngoài Mỹ Tho", ["data/models/estuary_boundary_v2.json", "backend/services/spatial_simulation.py"]),
    ("Dự báo EC tháng", "Tải mô hình theo registry, kiểm hash, dự báo", ["backend/domain/multivariate_ec.py", "backend/services/multivariate.py", "backend/repositories/multivariate_inputs.py", "backend/repositories/hydrology_inputs.py", "frontend/src/features/multivariate-forecast.js"]),
    ("Dự báo EC ngày (web)", "Danh mục, quan trắc, dự báo, sổ phát hành", ["backend/api/daily.py", "backend/services/daily_forecast.py", "backend/domain/daily_ec.py", "frontend/src/features/daily-forecast.js"]),
    ("Chu kỳ phát hành V2", "Thu dữ liệu sống, phát hành, chấm, neo hash", ["scripts/prospective/run_cycle.ps1", "scripts/prospective/run_daily_cycle.py", "scripts/prospective/anchor_log.py", "scripts/prospective/score_issues.py"]),
    ("Snapshot tuần", "Kiểm sổ và neo rồi commit trên collectData", ["scripts/prospective/commit_snapshot.ps1"]),
    ("Thu dữ liệu sống", "Bản tin, MRC, Open-Meteo, CMEMS", ["scripts/live/collect_live.py", "scripts/live/sources.py"]),
    ("Hồ sơ cống (DSS)", "Phần A xu thế, phần B điều kiện đo; chỉ rà soát", ["backend/domain/gates.py", "backend/services/gates.py", "backend/domain/gate_intake_rules.py", "frontend/src/features/gate-dossiers.js", "frontend/src/shared/gate-intake-rules.js"]),
    ("Lưu dự báo, nháp, phiếu đo", "Ghi INSERT vào schema dss_reference", ["backend/api/dss_storage.py", "backend/repositories/dss_storage.py", "backend/api/field_measurements.py", "backend/api/forecast_issues.py"]),
    ("Đăng nhập, bảo mật", "Tài khoản, phiên Bearer, API key, origin", ["backend/api/auth.py", "backend/auth/", "backend/security.py", "backend/db_security.py"]),
    ("Migration CSDL", "00–40 chính; 41 chưa áp dụng; 42–50 chỉ nghiệm thu", ["sql/"]),
    ("Nghiệm thu cổng 8016", "Đọc dongthap_gis_acc, nạp và kiểm", ["scripts/acc/serve_8016.py", "scripts/db/load_acceptance.py", "backend/api/acceptance.py", "docs/operations/runbook_nghiem_thu_dongthap_gis_acc.md"]),
    ("Kiểm tài sản khóa và sổ", "Hash 90 tài sản khóa; chuỗi hash và neo V2/V4/V5", ["scripts/spatial/check_locked_assets.py", "scripts/ops/verify_issue_logs.py"]),
    ("Huấn luyện mô hình tháng (ghi artifact)", "Chỉ khi chủ động tạo version mới", ["scripts/training/train_mytho_hydrology_primary.py", "tools/model_training.py"]),
    ("Nghiên cứu nội suy B0/B0′/B1", "Protocol, mã, kết quả", ["scripts/spatial/", "outputs/spatial/spatial_b0_20261201/", "outputs/spatial/spatial_b0prime_20261201/", "outputs/spatial/spatial_b1_20261201/"]),
    ("Danh mục dữ liệu, trang này", "Sinh lại catalog và trang tổng quan", ["scripts/utilities/build_data_catalog.py", "scripts/utilities/build_project_overview.py"]),
]

TREE_NOTES = {
    "backend": "API FastAPI: api → services → domain/repositories", "backend/api": "Router HTTP",
    "backend/services": "Ghép dữ liệu theo chức năng", "backend/domain": "Thuật toán thuần (nội suy, mô hình, quy tắc cống)",
    "backend/repositories": "Đọc PostgreSQL và tệp", "frontend": "Giao diện Vite + OpenLayers",
    "frontend/src/features": "Từng chức năng giao diện", "frontend/src/shared": "Hàm dùng chung",
    "sql": "Migration 00–50 (42–50 chỉ nghiệm thu)", "scripts": "Thu thập, kiểm tra, vận hành, nghiên cứu",
    "scripts/prospective": "Chu kỳ V2, neo, chấm, snapshot", "scripts/live": "Thu dữ liệu sống",
    "scripts/acc": "Môi trường nghiệm thu 8016", "scripts/spatial": "Nghiên cứu nội suy, kiểm tài sản khóa",
    "scripts/collection": "Tải nguồn một lần", "scripts/processing": "Chuẩn hóa, dựng bộ dữ liệu",
    "scripts/training": "Huấn luyện, đóng gói mô hình (ghi artifact)", "scripts/evaluation": "Thí nghiệm, đánh giá nghiên cứu",
    "scripts/audit": "Kiểm dữ liệu, nhãn, nguồn", "scripts/db": "Migration, quyền, đồng bộ PostgreSQL",
    "scripts/ops": "Kiểm môi trường, sổ, truy cập",
    "tools": "CLI: python -m tools …", "data": "Dữ liệu (nhiều thư mục lớn không nằm trong Git)",
    "data/raw": "Dữ liệu nguồn theo lĩnh vực", "data/external": "10 nguồn bị ghim cho scheduler/chạy bóng (README)",
    "data/derived": "Dữ liệu dẫn xuất (EC hợp nhất 20261129 = phục vụ)", "data/live": "Kho dữ liệu sống (scheduler ghi)",
    "data/prospective": "Sổ phát hành V2 (append-only)", "data/holdout": "Protocol đóng băng",
    "data/models": "Registry, biên cửa sông", "data/metadata": "Trạm, cống, nguồn, lược đồ, path_map.csv",
    "data/spatial": "Ranh giới, mạng sông, tuyến", "data/research": "Snapshot phục vụ, mẫu EC tháng, nhật ký tìm nguồn",
    "data/staging": "Dữ liệu mới, chưa xác minh", "data/archive": "Phiên bản đã bị thay thế",
    "runs": "Artifact mô hình", "runs/daily_ec": "Mô hình ngày V1/V2 (khóa)", "runs/multivariate_ec": "Mô hình tháng (khóa)",
    "outputs": "Bằng chứng theo đề tài: tháng, ngày, không gian, chất lượng, nghiệm thu, vận hành", "tests": "Test Python và Node",
    "docs": "Tài liệu: hub ở gốc; operations, research, thesis, system, history",
    "reports": "Báo cáo sinh ra (UAT, dọn repo, bộ dựng Word 19/11)",
    "config": "Cấu hình lớp ngày, nguồn", "archive": "Lưu trữ có MANIFEST.json",
}

SCHEMAS = [
    ("public", 24, 5, "Phục vụ web: trạm, EC MRC, cống, ranh giới, ngưỡng, đặc trưng tháng, cache",
     "measurement_site, conductivity_observation, source_dataset, data_source, irrigation_gate, gate_rule_profile, admin_boundary, alert_threshold_profile, data_freshness_policy, monthly_feature, salinity_*, water_level_observation, discharge_observation, tide_*, workspace_cache_version; view v_station_latest, v_station_training, v_monthly_coverage"),
    ("dss_reference", 10, 1, "Lưu trữ hỗ trợ quyết định; webgis_writer chỉ INSERT",
     "multivariate_prediction_log, gate_simulation_drafts, forecast_slot, forecast_slot_event, forecast_issue, forecast_score, field_measurement, field_measurement_review, ec_threshold_presets; view v_field_measurement_status"),
    ("webgis_research", 6, 0, "Snapshot nghiên cứu", "site, ec_observation, experiment, gate_catalog, snapshot, source"),
    ("research_evidence", 2, 0, "Lô bản tin 09–10/2026; không migration nào trong repo tạo; không module nào đọc", "salinity_batch, reported_salinity_observation"),
    ("webgis_security", 3, 0, "Audit và tài khoản (reader chỉ thấy audit_log)", "audit_log, …"),
]

BENCHMARKS = [
    ("Tháng – Mỹ Tho, khóa EC 2019–2021 (36 tháng)", "RF khí tượng + thủy văn 57,81 / 133,82", "Giữ EC cuối 80,20 / 191,23", "Hồi cứu, đã xem khi chọn"),
    ("Tháng – Mỹ Tho, khóa EC 2021–2023 (36)", "16,57 / 31,21", "19,13 / 42,57", "Hồi cứu"),
    ("Tháng – Mỹ Tho, khóa EC 2022–2023 (24)", "12,19 / 25,43", "10,76 / 16,46 (thắng)", "Hồi cứu"),
    ("Ngày V2 – Vàm Giồng h7", "Ridge MAE 200", "Persistence 282", "Chọn trên tập kiểm: lạc quan"),
    ("Ngày V4 – Rạch Mương h1/h3/h7", "176,3 / 225,5 / 235,9", "190,4 / 239,9 / 254,4", "Rolling origin; chạy bóng"),
    ("Ngày V5 gộp 14 trạm h1/h3/h7", "118,7 / 182,2 / 229,4", "117,4 / 189,6 / 246,0", "Skill âm khi đổi mùa ở RM h1/h3"),
    ("Biên cửa sông V2 tuyến tính (47 cặp 2024)", "Long Hải 629,83; Vàm Giồng 629,92; Vàm Kênh 1.391,42", "Quy tắc cũ 1.191,73; 947,29; 2.587,99", "Đang phục vụ"),
]

TASKS = [
    ("TLCN_DailyEC", "09:00, 17:00", "scripts/prospective/run_cycle.ps1", "D:\\Study\\TLCN", "data/live, data/prospective"),
    ("TLCN_V4Collect", "09:20, 17:20", "TLCN-v4 scripts/v4/collect_v4.py", "D:\\Study\\TLCN-v4", "TLCN-v4/data/live_v4"),
    ("TLCN_V4Shadow", "09:30, 17:30", "TLCN-v4 scripts/v4/run_shadow_v4.py", "D:\\Study\\TLCN-v4", "TLCN-v4/data/prospective_v4"),
    ("TLCN_V5Shadow", "09:40, 17:40", "TLCN-v5 scripts/v5/run_shadow_v5.py", "D:\\Study\\TLCN-v5", "TLCN-v5/data/prospective_v5"),
    ("TLCN_WeeklySnapshot", "Chủ nhật 20:00", "scripts/prospective/commit_snapshot.ps1", "D:\\Study\\TLCN", "commit trên collectData (không push)"),
]

FLOWS = [
    ("Quan trắc: PostgreSQL → WebGIS", ["Trình duyệt workspace.js", "api/workspace.py, main.py", "services/workspace.py", "repositories/workspace.py → database.py (read-only)", "dongthap_gis (postgres) hoặc workspace.json (snapshot)"]),
    ("Nội suy tháng", ["mrc_ec_monthly_samples.csv (3 mốc)", "spatial_inputs.monthly_inputs() lấp tháng có cờ", "spatial_simulation: biên cửa sông V2", "river_interpolation.interpolate_anchors()", "simulation_frame() → bản đồ; sau cống không tô"]),
    ("Nội suy ngày", ["ec_unified_20261129 + ec_peak_events", "config/spatial_daily_strict.json (v5, routes_v1, route_decision)", "daily_anchors.evaluate_on_route()", "lớp ngày nghiêm ngặt (STRICT/RESEARCH)"]),
    ("Dự báo tháng", ["Form multivariate-forecast.js", "POST /api/v1/multivariate/predict", "ERA5 t−2 + Kratie/Tân Châu t−2 (≥20 ngày/tháng)", "multivariate_ec.load_model() kiểm SHA-256", "predict_month() → EC + P10–P90 giữa cây"]),
    ("Dự báo ngày V2/V4/V5", ["data/live (V2 thu)", "V2: run_daily_cycle.py → daily_issue_log", "V4: collect_v4 → live_v4 → run_shadow_v4", "V5: run_shadow_v5 (cắt về miền học)", "Sổ riêng + neo hash từng luồng"]),
    ("Kiểm định triển vọng", ["Phát hành trước khi nhãn xuất hiện", "Nhãn = max(AM, PM) thấy lần đầu", "Đủ trước 00:00 D+4 → COMPLETE, nếu không PARTIAL", "Chấm MAE, bỏ sót ≥625", "Snapshot tuần → Git → chủ dự án push"]),
    ("Hồ sơ cống", ["Phần A: xu thế dự báo + nội suy", "Phần B: EC, mực nước đo 2 phía, thời điểm, nguồn, cơ khí", "gate_intake_rules.evaluate(), gates.evaluate()", "Kết luận rà soát (không phải lệnh)", "Lưu nháp vào dss_reference"]),
]

RUN = [
    ("🟢", "Xem trạng thái tác vụ", "Get-ScheduledTask TLCN* | Get-ScheduledTaskInfo | Format-Table TaskName, LastRunTime, LastTaskResult, NextRunTime"),
    ("🟡", "Chạy web chính (cổng 8000)", "Set-Location 'D:\\Study\\TLCN'; .\\start.ps1"),
    ("🟢", "Preflight nghiệm thu (8016)", "Set-Location 'D:\\Study\\TLCN-acc'; $env:ACC_APP_DSN='host=127.0.0.1 port=5432 user=acc_app_reader dbname=dongthap_gis_acc'; .\\.venv\\Scripts\\python.exe scripts\\acc\\serve_8016.py preflight"),
    ("🟢", "Kiểm sổ V2/V4/V5", ".\\.venv\\Scripts\\python.exe -X utf8 scripts\\ops\\verify_issue_logs.py"),
    ("🟢", "Test nhanh", ".\\.venv\\Scripts\\python.exe -m tools check smoke"),
    ("🟢", "Test Node", "node --test tests/*.test.mjs"),
    ("🟢", "Test Python đầy đủ (~2 phút)", ".\\.venv\\Scripts\\python.exe -m unittest discover -s tests -p \"test_*.py\""),
    ("🟡", "Kiểm 90 tài sản khóa", ".\\.venv\\Scripts\\python.exe -I -B scripts\\spatial\\check_locked_assets.py --out after.json --compare outputs\\operations\\consolidation_20261201\\locked_assets_before.json"),
]

DOCS = [
    ("README.md", "Điểm bắt đầu: RUN / SETUP / REBUILD"), ("PROJECT_MAP.md", "File nào làm gì"),
    ("docs/SYSTEM_ARCHITECTURE.md", "10 sơ đồ Mermaid"), ("docs/SOURCE_OF_TRUTH.md", "Bản nào là gốc"),
    ("docs/DATA_CATALOG.csv", "Danh mục tài sản dữ liệu (cột lifecycle)"), ("docs/DATABASE_GUIDE.md", "CSDL chính và nghiệm thu"),
    ("docs/RESEARCH_GUIDE.md", "Kết quả chính thức và bản đã thay"), ("docs/OPERATIONS_GUIDE.md", "Vận hành, sự cố, sao lưu"),
    ("docs/ARCHIVE_INDEX.md", "Thu hồi, lưu trữ, khôi phục"), ("docs/workspace_inventory.csv", "Kiểm kê thư mục"),
    ("CLAUDE.md", "Quy tắc khoa học, mô hình"), ("docs/thesis/tong_quan_du_an_2026-12-01.md", "Tổng quan không đường dẫn"),
    ("docs/operations/INC-20261201-SCHEDULER-01.md", "Sự cố scheduler đang mở"),
]


def git_files():
    out = subprocess.run(["git", "-c", "core.quotepath=off", "ls-files"], cwd=ROOT, capture_output=True, text=True, encoding="utf-8").stdout
    return [f for f in out.split("\n") if f and not f.startswith(EXCLUDE) and "/." not in f]


def build_tree(files):
    tree = {}
    for f in files:
        node = tree
        parts = f.split("/")
        for p in parts[:-1]:
            node = node.setdefault(p + "/", {})
        node.setdefault("__files__", []).append(parts[-1])
    return tree


def render_tree(node, prefix=""):
    items = []
    for name in sorted(k for k in node if k != "__files__"):
        path = prefix + name.rstrip("/")
        sub = node[name]
        count = sum(1 for f in git_count(sub))
        note = TREE_NOTES.get(path, "")
        note_html = f' <span class="note">{html.escape(note)}</span>' if note else ""
        items.append(f'<li><details><summary><span class="dir">{html.escape(name)}</span> <span class="cnt">{count}</span>'
                     f'{note_html}</summary><ul>{render_tree(sub, path + "/")}</ul></details></li>')
    files = node.get("__files__", [])
    for f in sorted(files)[:60]:
        p = prefix + f
        items.append(f'<li class="file"><span>{html.escape(f)}</span>'
                     f'<button class="cp" data-p="{html.escape(p)}" title="Sao chép đường dẫn">⧉</button></li>')
    if len(files) > 60:
        items.append(f'<li class="file more">… và {len(files) - 60} tệp khác (dùng ô tìm kiếm)</li>')
    return "".join(items)


# Status of each folder in the physical tree (longest prefix wins). Owner vocabulary:
# ACTIVE = in use by web/scheduler/acceptance, FROZEN = locked, RESEARCH = evidence/experiments,
# HISTORY = superseded or historical, PINNED = kept at its old path on purpose, STAGING = unverified.
STATUS = {
    "backend": "ACTIVE", "frontend": "ACTIVE", "sql": "ACTIVE", "tests": "ACTIVE", "tools": "ACTIVE", "config": "ACTIVE",
    "data": "ACTIVE", "data/raw": "ACTIVE", "data/external": "PINNED", "data/derived": "ACTIVE",
    "data/derived/ec_unified_20261129": "FROZEN", "data/derived/ec_unified_20261130": "RESEARCH",
    "data/derived/pipeline_v1": "HISTORY", "data/metadata": "ACTIVE", "data/spatial": "ACTIVE", "data/models": "ACTIVE",
    "data/research": "ACTIVE", "data/research/source_discovery": "RESEARCH", "data/research/audit": "RESEARCH",
    "data/holdout": "FROZEN", "data/live": "ACTIVE", "data/prospective": "ACTIVE", "data/staging": "STAGING",
    "data/archive": "HISTORY", "data/raw/salinity_models": "RESEARCH", "data/raw/supplied/user_v3_review_20261015": "HISTORY",
    "runs": "RESEARCH", "runs/daily_ec": "FROZEN", "runs/multivariate_ec": "FROZEN",
    "outputs": "RESEARCH", "outputs/operations": "ACTIVE",
    "scripts": "ACTIVE", "scripts/evaluation": "RESEARCH", "scripts/audit": "RESEARCH", "scripts/tuning": "HISTORY",
    "scripts/open_items": "HISTORY", "scripts/spatial": "RESEARCH",
    "docs": "ACTIVE", "docs/research": "RESEARCH", "docs/history": "HISTORY", "docs/thesis": "ACTIVE",
    "reports": "HISTORY", "archive": "HISTORY",
}
STATUS_LABEL = {"ACTIVE": "hiện hành", "FROZEN": "đóng băng", "RESEARCH": "nghiên cứu", "HISTORY": "lịch sử",
                "PINNED": "ghim tại chỗ", "STAGING": "chờ xác minh", "OWNER": "chưa theo dõi (chủ dự án)"}
SKIP_DIRS = {".git", ".venv", ".venv-api", "node_modules", "__pycache__", "tmp", ".claude", ".vscode", ".security",
             "dist", ".pytest_cache", ".github"}

# Important data groups: official file, version, module that reads it (checked for existence when the page is built).
DATA_GROUPS = [
    ("EC ngày nhiều trạm (nhãn, bản đồ ngày)", "data/derived/ec_unified_20261129/ec_unified.csv", "20261129, khóa",
     "backend/domain/daily_ec.py; backend/services/spatial_simulation.py"),
    ("Sự kiện đỉnh triều (nhãn đã sửa)", "data/derived/ec_peak_events_20261201/tide_peak_event.csv", "20261201",
     "config/spatial_daily_strict.json → backend/domain/daily_anchors.py"),
    ("Mẫu EC tháng MRC (nhãn mô hình tháng)", "data/research/mrc_ec_monthly_samples.csv", "snapshot workspace",
     "backend/services/spatial_inputs.py; scripts/training/train_mytho_hydrology_primary.py"),
    ("EC MRC gốc Tân Châu, Mỹ Tho", "data/raw/observations/mrc_conductivity", "tải từ MRC, giấy phép phi thương mại",
     "scripts/processing/build_research_workspace.py"),
    ("Danh tính trạm", "data/metadata/station_master_v2.csv", "v2, khóa", "scripts/db/load_acceptance.py; scripts/processing/build_ec_unified_20261129.py"),
    ("Tọa độ trạm", "data/metadata/stations/station_location_v5_20261201/station_location_v5.csv", "v5 (v3/v4 trong data/archive)",
     "config/spatial_daily_strict.json → backend/services/spatial_simulation.py"),
    ("Danh mục cống", "data/raw/supplied/salinity_gate_compilation/03_sluice_gates_190_and_27_verified_gis.csv", "bộ chủ dự án cung cấp; DB public.irrigation_gate",
     "backend/services/spatial_simulation.py GATE_CATALOG"),
    ("Hành lang sông Tiền", "data/spatial/river_network/tien_river_corridor.geojson", "OSM tinh chỉnh", "backend/services/spatial_simulation.py"),
    ("Tuyến sông cho lớp ngày", "data/spatial/river_network/routes_v1", "v1 + route_decision_20261201", "backend/domain/daily_anchors.py"),
    ("Ranh giới hành chính", "data/spatial/boundaries/dong_thap_province_63.geojson", "63 tỉnh (tham khảo)", "backend/services/workspace.py boundaries()"),
    ("Mô hình EC tháng", "data/models/multivariate_registry.json", "Mỹ Tho 20261108T_HYDROLOGY_PRIMARY_V1", "backend/domain/multivariate_ec.py"),
    ("Mô hình EC ngày", "data/models/daily_registry.json", "20261129T_DAILY_V2_SERVING_5PCT",
     "backend/domain/daily_ec.py; scripts/prospective/run_daily_cycle.py"),
    ("Biên cửa sông", "data/models/estuary_boundary_v2.json", "v2 tuyến tính", "backend/services/spatial_simulation.py"),
    ("Khí tượng tháng", "data/external/multivariate_weather", "ERA5, ghim tại chỗ", "backend/repositories/multivariate_inputs.py"),
    ("Thủy văn tháng (Kratie, Tân Châu)", "data/external/mrc_kratie_discharge_20261029", "+ data/raw/hydrology/tien_manual_long_20261029, data/external/tien_manual_2024_2026_20261029",
     "backend/repositories/hydrology_inputs.py"),
    ("Protocol kiểm định triển vọng", "data/holdout/prospective_2026_27_protocol_v2.json", "V2, commit 4474c16, khóa", "scripts/prospective/run_daily_cycle.py"),
    ("Sổ phát hành V2 và neo", "data/prospective/daily_issue_log.csv", "chỉ ghi thêm; neo ở log_anchors.csv", "scripts/prospective/anchor_log.py; backend/services/daily_forecast.py"),
    ("Kho dữ liệu sống", "data/live/ec_live_2026_27.csv", "mùa 2026–27, chỉ ghi thêm", "scripts/live/collect_live.py; TLCN-v4/v5 (đọc)"),
    ("Snapshot workspace", "data/research/workspace.json", "chế độ snapshot", "backend/repositories/workspace.py"),
    ("Ánh xạ đường dẫn cũ → mới", "data/metadata/path_map.csv", "02/12/2026", "backend/paths.py"),
]


def status_of(path):
    best = ""
    for key in STATUS:
        if (path == key or path.startswith(key + "/")) and len(key) > len(best):
            best = key
    return STATUS.get(best, "")


def disk_tree(tracked):
    tracked_dirs = set()
    for f in tracked:
        parts = f.split("/")
        for i in range(1, len(parts)):
            tracked_dirs.add("/".join(parts[:i]))

    def summarize(path):
        n = size = 0
        for dirpath, dirnames, filenames in os.walk(path):
            dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
            for name in filenames:
                n += 1
                try:
                    size += os.path.getsize(os.path.join(dirpath, name))
                except OSError:
                    pass
        return n, size

    def render(path, rel, depth):
        items = []
        try:
            entries = [e for e in os.scandir(path) if e.is_dir() and e.name not in SKIP_DIRS and not e.name.startswith(".")]
        except OSError:
            return ""
        for e in sorted(entries, key=lambda x: x.name):
            r = f"{rel}/{e.name}" if rel else e.name
            n, size = summarize(e.path)
            st = status_of(r) if r in tracked_dirs else "OWNER"
            badge = f' <span class="sb sb-{st}">{STATUS_LABEL.get(st, st)}</span>' if st else ""
            note = TREE_NOTES.get(r, "")
            note_html = f' <span class="note">{html.escape(note)}</span>' if note else ""
            meta = f'<span class="cnt">{n} tệp · {size / 1e6:,.1f} MB</span>'
            inner = render(e.path, r, depth + 1) if depth < 3 else ""
            head = (f'<span class="dir">{html.escape(e.name)}/</span> {meta}{badge}{note_html}'
                    f'<button class="cp" data-p="{html.escape(r)}" title="Sao chép đường dẫn">⧉</button>')
            if inner:
                items.append(f'<li class="dn" data-p="{html.escape(r)}"><details><summary>{head}</summary><ul>{inner}</ul></details></li>')
            else:
                items.append(f'<li class="dn" data-p="{html.escape(r)}">{head}</li>')
        return "".join(items)

    return render(str(ROOT), "", 1)


def data_groups():
    rows = []
    for name, path, version, module in DATA_GROUPS:
        ok = (ROOT / path).exists()
        flag = "" if ok else ' <span class="sb sb-HISTORY">thiếu</span>'
        rows.append((html.escape(name), code(path) + flag, html.escape(version), html.escape(module)))
    return table(["Nhóm dữ liệu", "Tệp chính thức", "Phiên bản", "Module dùng"], rows)


def git_count(node):
    for k, v in node.items():
        if k == "__files__":
            yield from v
        else:
            yield from git_count(v)


def read_csv(path):
    with path.open(encoding="utf-8-sig") as s:
        return list(csv.DictReader(s))


def log_status():
    try:
        from scripts.prospective.anchor_log import verify_anchors
        from scripts.prospective.run_daily_cycle import verify_log
    except Exception as exc:
        return [("—", f"không kiểm được: {type(exc).__name__}", "", "")]
    logs = [("V2", ROOT / "data/prospective/daily_issue_log.csv", ROOT / "data/prospective/log_anchors.csv"),
            ("V4", Path(r"D:\Study\TLCN-v4\data\prospective_v4\shadow_issue_log.csv"), Path(r"D:\Study\TLCN-v4\data\prospective_v4\log_anchors.csv")),
            ("V5", Path(r"D:\Study\TLCN-v5\data\prospective_v5\shadow_issue_log.csv"), Path(r"D:\Study\TLCN-v5\data\prospective_v5\log_anchors.csv"))]
    rows = []
    for name, log, anc in logs:
        if not log.exists():
            rows.append((name, "chưa có sổ", str(log), ""))
            continue
        try:
            if name == "V2":
                verify_log(log)
            verify_anchors(log, anc)
            n = sum(1 for _ in log.open(encoding="utf-8")) - 1
            rows.append((name, f"hợp lệ — {n} dòng", str(log), str(anc)))
        except Exception as exc:
            rows.append((name, f"LỖI: {exc}", str(log), str(anc)))
    return rows


def table(headers, rows, cls=""):
    head = "".join(f"<th>{html.escape(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f'<div class="tw"><table class="{cls}"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def code(p):
    return f'<code>{html.escape(p)}</code><button class="cp" data-p="{html.escape(p)}" title="Sao chép">⧉</button>'


def main():
    vn = datetime.now(timezone(timedelta(hours=7)))
    head = subprocess.run(["git", "log", "-1", "--format=%h %ci"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    branch = subprocess.run(["git", "branch", "--show-current"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    files = git_files()
    catalog = read_csv(ROOT / "docs/DATA_CATALOG.csv")
    inventory = read_csv(ROOT / "docs/workspace_inventory.csv")
    mreg = json.loads((ROOT / "data/models/multivariate_registry.json").read_text(encoding="utf-8"))["models"]
    dreg = json.loads((ROOT / "data/models/daily_registry.json").read_text(encoding="utf-8"))["models"]

    fn_rows = [(html.escape(a), html.escape(b), "<br>".join(code(p) for p in ps)) for a, b, ps in FUNCTIONS]
    flows = "".join(
        f'<div class="flow"><h4>{html.escape(t)}</h4><ol>' + "".join(f"<li>{html.escape(s)}</li>" for s in steps) + "</ol></div>"
        for t, steps in FLOWS)
    cat_rows = [(html.escape(r["asset_id"]), html.escape(r["kind"]), f'<span class="st st-{html.escape(r["status"])}">{html.escape(r["status"])}</span>'
                 + (f' <span class="sb sb-PINNED" title="{html.escape(r["quality_flag"])}">cờ chất lượng</span>' if r.get("quality_flag") else ""),
                 html.escape(r["source_of_truth"]), html.escape(r["runtime_dependency"]), html.escape(r["size_mb"]),
                 html.escape(r["observation_row_count"]), html.escape(r["role"]), code(r["canonical_path"]))
                for r in catalog]
    inv_rows = [(code(r["directory"]), html.escape(r["purpose"]), html.escape(r["branch"]), f'<b>{html.escape(r["decision"])}</b>',
                 html.escape(r["status_after"]), html.escape(r["reason_and_condition"])) for r in inventory]
    model_rows = [(f"Tháng – {k}", code(v["model_path"].rsplit("/", 1)[0]), html.escape(v["model_sha256"][:12] + "…"))
                  for k, v in mreg.items()]
    model_rows += [(f"Ngày V2 – {k}", code(v["model_path"].rsplit("/", 1)[0]), html.escape(v.get("model_sha256", "")[:12] + "…"))
                   for k, v in dreg.items()]
    model_rows += [("Ngày V4 (bóng)", code(r"D:\Study\TLCN-v4\data\prospective_v4\shadow_protocol_v4.json"), "protocol khóa"),
                   ("Ngày V5 (bóng)", code(r"D:\Study\TLCN-v5\runs\daily_ec_v5_candidates"), "trong 90 tài sản khóa")]
    run_rows = [(s, html.escape(t), code(c)) for s, t, c in RUN]
    file_index = json.dumps(files, ensure_ascii=False)
    fn_index = json.dumps([[a, b, ps] for a, b, ps in FUNCTIONS], ensure_ascii=False)

    page = TEMPLATE.format(
        generated=vn.strftime("%d/%m/%Y %H:%M"), head=html.escape(head), branch=html.escape(branch),
        nfiles=len(files), ncat=len(catalog),
        tree=render_tree(build_tree(files)), disk=disk_tree(files), groups=data_groups(),
        legend="".join(f'<span class="sb sb-{k}">{v}</span> ' for k, v in STATUS_LABEL.items()),
        functions=table(["Chức năng", "Mô tả", "File"], fn_rows, "fn"),
        flows=flows,
        schemas=table(["Schema", "Bảng", "View", "Vai trò", "Đối tượng"],
                      [(f"<code>{a}</code>", b, c, html.escape(d), html.escape(e)) for a, b, c, d, e in SCHEMAS]),
        catalog=table(["Tài sản", "Loại", "Trạng thái", "Gốc?", "Runtime", "MB", "Số quan trắc", "Vai trò", "Đường dẫn chính"], cat_rows, "cat"),
        models=table(["Mô hình", "Artifact", "SHA-256"], model_rows),
        bench=table(["Phép so", "Mô hình (MAE / RMSE, mS/m)", "Mốc so sánh", "Ghi chú"], [tuple(html.escape(x) for x in r) for r in BENCHMARKS]),
        tasks=table(["Tác vụ", "Giờ", "Chạy", "Thư mục", "Ghi vào"], [tuple(html.escape(x) for x in r) for r in TASKS]),
        logs=table(["Sổ", "Kiểm lúc tạo trang", "Sổ", "Neo"], [(a, html.escape(b), code(c) if c else "", code(d) if d else "") for a, b, c, d in log_status()]),
        run=table(["Mức", "Việc", "Lệnh (PowerShell)"], run_rows),
        inventory=table(["Thư mục", "Mục đích", "Nhánh", "Quyết định", "Trạng thái", "Lý do / điều kiện"], inv_rows),
        docs="".join(f'<li><a href="{html.escape(p)}">{html.escape(p)}</a> — {html.escape(d)}</li>' for p, d in DOCS),
        file_index=file_index, fn_index=fn_index,
    )
    out = ROOT / "PROJECT_OVERVIEW.html"
    out.write_text(page, encoding="utf-8")
    print(f"wrote {out} ({out.stat().st_size // 1024} KB, {len(files)} files indexed, {len(catalog)} catalog rows)")


TEMPLATE = """<!doctype html>
<html lang="vi"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Tổng quan dự án WebGIS EC</title>
<style>
:root{{--bg:#f7f8fa;--card:#fff;--ink:#1d2430;--mut:#5d6b7e;--line:#e2e6ec;--acc:#0f6e8c;--acc2:#e8f4f8;--ok:#1d7a46;--warn:#9a6700;--bad:#b42318}}
@media (prefers-color-scheme:dark){{:root{{--bg:#11151b;--card:#181e26;--ink:#e6ebf2;--mut:#9aa7b8;--line:#2a333f;--acc:#5cc4e0;--acc2:#16313b;--ok:#4cc38a;--warn:#e0b341;--bad:#f97066}}}}
*{{box-sizing:border-box}}body{{margin:0;font:15px/1.55 system-ui,"Segoe UI",Roboto,sans-serif;background:var(--bg);color:var(--ink)}}
header{{padding:20px 24px;border-bottom:1px solid var(--line);background:var(--card)}}h1{{margin:0;font-size:22px}}
.sub{{color:var(--mut);font-size:13px}}.wrap{{display:flex;gap:0}}nav{{position:sticky;top:0;align-self:flex-start;width:220px;min-width:220px;height:100vh;overflow:auto;padding:16px;border-right:1px solid var(--line)}}
nav a{{display:block;padding:5px 8px;border-radius:6px;color:var(--ink);text-decoration:none;font-size:14px}}nav a:hover{{background:var(--acc2)}}
main{{flex:1;min-width:0;padding:16px 24px 80px}}section{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px 20px;margin:0 0 18px}}
h2{{font-size:18px;margin:0 0 10px}}h4{{margin:0 0 6px;font-size:14px}}code{{font:12.5px ui-monospace,Consolas,monospace;background:var(--acc2);padding:1px 5px;border-radius:4px;word-break:break-all}}
.tw{{overflow-x:auto}}table{{border-collapse:collapse;width:100%;font-size:13.5px}}th,td{{border-bottom:1px solid var(--line);padding:6px 8px;text-align:left;vertical-align:top}}th{{position:sticky;top:0;background:var(--card);font-weight:600}}
.cp{{border:0;background:none;cursor:pointer;color:var(--acc);font-size:13px;padding:0 4px}}.cp.done{{color:var(--ok)}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(260px,1fr));gap:12px}}.box{{border:1px solid var(--line);border-radius:8px;padding:12px}}
.box b{{display:block;font-size:13px;color:var(--mut);font-weight:500}}.box span{{font-size:20px;font-weight:600}}
.flow{{border-left:3px solid var(--acc);padding:4px 12px;margin:10px 0}}.flow ol{{margin:4px 0 0;padding-left:20px}}.flow li{{margin:2px 0}}
input[type=search]{{width:100%;padding:9px 12px;border:1px solid var(--line);border-radius:8px;background:var(--bg);color:var(--ink);font-size:14px}}
#res li{{list-style:none;padding:3px 0;border-bottom:1px dashed var(--line)}}#res{{padding:0;max-height:420px;overflow:auto}}
.tree ul{{list-style:none;padding-left:16px;margin:2px 0}}.tree>ul{{padding-left:0}}.dir{{font-weight:600}}.cnt{{color:var(--mut);font-size:12px}}.note{{color:var(--mut);font-size:12.5px}}
.sb{{font-size:11px;padding:0 6px;border-radius:9px;border:1px solid var(--line);margin-left:4px;white-space:nowrap}}
.sb-ACTIVE{{color:var(--ok);border-color:var(--ok)}}.sb-FROZEN{{color:var(--acc);border-color:var(--acc)}}.sb-RESEARCH{{color:var(--warn);border-color:var(--warn)}}
.sb-HISTORY,.sb-OWNER{{color:var(--mut)}}.sb-PINNED,.sb-STAGING{{color:var(--bad);border-color:var(--bad)}}
.file span{{font:12.5px ui-monospace,Consolas,monospace}}.more{{color:var(--mut)}}summary{{cursor:pointer}}
.st{{font-size:11.5px;padding:1px 6px;border-radius:10px;border:1px solid var(--line);white-space:nowrap}}.st-FROZEN_SERVING,.st-SERVING,.st-SERVING_INPUT,.st-LIVE_APPEND{{color:var(--ok);border-color:var(--ok)}}
.st-ACCEPTANCE{{color:var(--warn);border-color:var(--warn)}}.st-LEGACY,.st-HISTORICAL_COPY{{color:var(--bad);border-color:var(--bad)}}
.two{{display:grid;grid-template-columns:1fr 1fr;gap:12px}}.warn{{border-left:3px solid var(--warn);padding:6px 12px;background:var(--acc2);border-radius:4px}}
@media (max-width:860px){{nav{{display:none}}.two{{grid-template-columns:1fr}}main{{padding:12px 16px 60px}}}}
</style></head><body>
<header><h1>Tổng quan dự án WebGIS quan trắc và dự báo xâm nhập mặn Đồng Tháp – Tiền Giang</h1>
<div class="sub">Trang tĩnh, chạy offline. Sinh lúc {generated} (giờ Việt Nam) từ nhánh <code>{branch}</code>, commit {head}. Sinh lại: <code>.venv\\Scripts\\python.exe -X utf8 scripts\\utilities\\build_project_overview.py</code></div></header>
<div class="wrap"><nav>
<a href="#tong-quan">Tổng quan</a><a href="#tim">Tìm file</a><a href="#chuc-nang">Chức năng → file</a><a href="#cau-truc">Cấu trúc thực tế</a><a href="#nhom-du-lieu">Nhóm dữ liệu chính</a><a href="#cay">Cây tệp Git</a><a href="#luong">Luồng nghiệp vụ</a>
<a href="#he-thong">Chính và nghiệm thu</a><a href="#csdl">CSDL</a><a href="#du-lieu">Dữ liệu</a><a href="#mo-hinh">Mô hình, benchmark</a>
<a href="#lich">Scheduler, sổ</a><a href="#chay">Chạy và kiểm thử</a><a href="#worktree">Worktree</a><a href="#tai-lieu">Tài liệu</a></nav>
<main>
<section id="tong-quan"><h2>Tổng quan hệ thống</h2>
<div class="grid">
<div class="box"><b>WebGIS + quan trắc</b><span>5 tab</span><div class="sub">Tổng quan, Quan trắc, Dự báo, Chất lượng dữ liệu, Hồ sơ cống</div></div>
<div class="box"><b>Dự báo tháng</b><span>3 trạm MRC</span><div class="sub">Mỹ Tho chính: RF khí tượng + thủy văn (20261108T_HYDROLOGY_PRIMARY_V1)</div></div>
<div class="box"><b>Dự báo ngày</b><span>V2 + bóng V4, V5</span><div class="sub">Rạch Mương, Vàm Kênh, Vàm Giồng; h = 1, 3, 7</div></div>
<div class="box"><b>Kiểm định triển vọng</b><span>01/12/2026 → 31/05/2027</span><div class="sub">Sổ append-only, chuỗi hash, neo hash</div></div>
<div class="box"><b>Dữ liệu</b><span>{ncat} tài sản</span><div class="sub">đơn vị tài sản (thư mục/tệp), không phải {ncat} bộ quan trắc độc lập</div></div>
<div class="box"><b>Mã nguồn trong Git</b><span>{nfiles} tệp</span><div class="sub">không gồm dữ liệu lớn bị ignore (FES 11 GB…)</div></div>
</div>
<p class="warn">Khung cấm thao tác trong <code>D:\\Study\\TLCN</code>: <b>08:45–09:45 và 16:45–17:45</b> giờ Việt Nam. Bản đồ là nội suy một chiều; màu cống không phải trạng thái đóng/mở thật; hồ sơ cống chỉ rà soát, không phát lệnh.</p>
</section>
<section id="tim"><h2>Tìm file theo từ khóa hoặc chức năng</h2>
<input id="q" type="search" placeholder="Ví dụ: interpolation, daily, gate, registry, nội suy, cống…" autocomplete="off">
<ul id="res"></ul></section>
<section id="chuc-nang"><h2>Chức năng → file</h2>{functions}</section>
<section id="cau-truc" class="tree"><h2>Cấu trúc thực tế trên đĩa (3 cấp)</h2><p class="sub">Đếm cả tệp không nằm trong Git (dữ liệu lớn, nguồn hạn chế). Bỏ qua <code>.git</code>, môi trường Python, <code>node_modules</code>, <code>tmp</code>. Nhãn: {legend}. Đường dẫn cũ trước 02/12/2026: <a href="data/metadata/path_map.csv">data/metadata/path_map.csv</a>.</p>
<input id="tq" type="search" placeholder="Lọc thư mục… (ví dụ: hydrology, spatial, archive)" autocomplete="off"><p><button id="tx" type="button">Mở hết</button> <button id="tc" type="button">Thu gọn</button></p><ul id="dt">{disk}</ul></section>
<section id="nhom-du-lieu"><h2>Nhóm dữ liệu chính: tệp chính thức, phiên bản, module dùng</h2>{groups}</section>
<section id="cay" class="tree"><h2>Cây tệp trong Git</h2><ul>{tree}</ul></section>
<section id="luong"><h2>Luồng nghiệp vụ</h2><div class="two">{flows}</div><p class="sub">Sơ đồ đầy đủ (Mermaid): <a href="docs/SYSTEM_ARCHITECTURE.md">docs/SYSTEM_ARCHITECTURE.md</a></p></section>
<section id="he-thong"><h2>Hệ thống chính và nghiệm thu</h2>
<div class="two"><div class="box"><h4>Chính</h4><ul><li>Thư mục <code>D:\\Study\\TLCN</code>, nhánh <code>collectData</code></li><li>Web cổng 8000 (<code>start.ps1</code>), khởi động khi cần</li><li>CSDL <code>dongthap_gis</code>, migration 00–40; 41 chưa áp dụng</li><li>Lớp ngày đọc CSV (config <code>spatial_daily_strict.json</code>)</li></ul></div>
<div class="box"><h4>Nghiệm thu</h4><ul><li>Thư mục <code>D:\\Study\\TLCN-acc</code>, nhánh <code>acceptance/wp-cd-20261201</code></li><li>Web cổng 8016 (<code>scripts/acc/serve_8016.py</code>)</li><li>CSDL <code>dongthap_gis_acc</code>, thêm migration 42–50</li><li>Chức năng ở đây <b>chưa</b> triển khai lên hệ thống chính</li></ul></div></div></section>
<section id="csdl"><h2>CSDL <code>dongthap_gis</code> (catalog chỉ đọc 01/12/2026)</h2>{schemas}<p class="sub">Chi tiết: <a href="docs/DATABASE_GUIDE.md">DATABASE_GUIDE.md</a></p></section>
<section id="du-lieu"><h2>Data Catalog và Source of Truth</h2><p class="sub">Xem bản nào là gốc: <a href="docs/SOURCE_OF_TRUTH.md">SOURCE_OF_TRUTH.md</a>. CSV đầy đủ (37 cột, gồm <code>lifecycle</code> và <code>quality_flag</code>): <a href="docs/DATA_CATALOG.csv">DATA_CATALOG.csv</a>. "Số quan trắc" chỉ ghi khi đã xác minh tệp quan trắc chính.</p>
<input id="cq" type="search" placeholder="Lọc catalog…" autocomplete="off">{catalog}</section>
<section id="mo-hinh"><h2>Mô hình đang dùng</h2>{models}<h4 style="margin-top:14px">Benchmark chính (hồi cứu, không phải kiểm định mù)</h4>{bench}<p class="sub">Chỉ so trong cùng giao thức. Chi tiết: <a href="docs/RESEARCH_GUIDE.md">RESEARCH_GUIDE.md</a></p></section>
<section id="lich"><h2>Scheduler và sổ phát hành</h2>{tasks}<h4 style="margin-top:14px">Sổ phát hành</h4>{logs}<p class="sub">Xử lý sự cố: <a href="docs/OPERATIONS_GUIDE.md">OPERATIONS_GUIDE.md</a> mục 4.</p></section>
<section id="chay"><h2>Chạy hệ thống và kiểm thử an toàn</h2><p class="sub">🟢 chỉ đọc · 🟡 ghi tệp tạm hoặc báo cáo · 🔴 ghi dữ liệu/CSDL/artifact (không có ở đây; xem README mục REBUILD)</p>{run}</section>
<section id="worktree"><h2>Thư mục và worktree</h2>{inventory}</section>
<section id="tai-lieu"><h2>Tài liệu hiện hành</h2><ul>{docs}</ul></section>
</main></div>
<script>
const FILES={file_index};const FNS={fn_index};
function copy(t,b){{const ok=()=>{{b.classList.add('done');b.textContent='✓';setTimeout(()=>{{b.classList.remove('done');b.textContent='⧉'}},1200)}};
 if(navigator.clipboard&&window.isSecureContext){{navigator.clipboard.writeText(t).then(ok,()=>fb(t,ok))}}else fb(t,ok)}}
function fb(t,ok){{const a=document.createElement('textarea');a.value=t;document.body.appendChild(a);a.select();try{{document.execCommand('copy');ok()}}catch(e){{}}a.remove()}}
const BASE=String.fromCharCode(68,58,92)+'Study'+String.fromCharCode(92)+'TLCN'+String.fromCharCode(92);
function abs(p){{p=p.split('/').join(String.fromCharCode(92));return /^[A-Za-z]:/.test(p)?p:BASE+p}}
document.addEventListener('click',e=>{{const b=e.target.closest('.cp');if(b){{e.preventDefault();copy(abs(b.dataset.p),b)}}}});
const fold=s=>s.normalize('NFD').replace(/[\\u0300-\\u036f]/g,'').replace(/đ/g,'d').toLowerCase();
const q=document.getElementById('q'),res=document.getElementById('res');
q.addEventListener('input',()=>{{const t=fold(q.value.trim());res.innerHTML='';if(t.length<2)return;const out=[];
 for(const [a,b,ps] of FNS){{if(fold(a+' '+b+' '+ps.join(' ')).includes(t))out.push('<li><b>'+a+'</b> — '+b+': '+ps.map(p=>'<code>'+p+'</code>').join(' ')+'</li>')}}
 let n=0;for(const f of FILES){{if(fold(f).includes(t)){{out.push('<li><code>'+f+'</code><button class="cp" data-p="'+f+'">⧉</button></li>');if(++n>=150)break}}}}
 res.innerHTML=out.join('')||'<li>Không thấy.</li>'}});
const cq=document.getElementById('cq');cq.addEventListener('input',()=>{{const t=fold(cq.value);document.querySelectorAll('table.cat tbody tr').forEach(r=>{{r.style.display=fold(r.textContent).includes(t)?'':'none'}})}});
const tq=document.getElementById('tq'),dn=[...document.querySelectorAll('#dt li.dn')];
tq.addEventListener('input',()=>{{const t=fold(tq.value.trim());
 if(!t){{dn.forEach(li=>{{li.style.display=''}});return}}
 dn.forEach(li=>{{li.style.display='none'}});
 dn.forEach(li=>{{if(fold(li.dataset.p).includes(t)){{let n=li;while(n&&n.id!=='dt'){{if(n.tagName==='LI')n.style.display='';if(n.tagName==='DETAILS')n.open=true;n=n.parentElement}}}}}})}});
document.getElementById('tx').addEventListener('click',()=>document.querySelectorAll('#dt details').forEach(d=>d.open=true));
document.getElementById('tc').addEventListener('click',()=>document.querySelectorAll('#dt details').forEach(d=>d.open=false));
</script></body></html>
"""

if __name__ == "__main__":
    main()
