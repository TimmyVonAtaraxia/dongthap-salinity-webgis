# WebGIS quan trắc và dự báo xâm nhập mặn Đồng Tháp – Tiền Giang

Cập nhật 01/12/2026 (nhánh `collectData`). Đây là điểm bắt đầu duy nhất cho người tiếp quản. Trang trực quan, chạy offline: [PROJECT_OVERVIEW.html](PROJECT_OVERVIEW.html).

## Hệ thống gồm những gì

| Thành phần | Làm gì | Ở đâu |
|---|---|---|
| WebGIS và quan trắc | Bản đồ sông Tiền, trạm, cống. Xem lịch sử EC từ PostgreSQL hoặc snapshot | `frontend/`, `backend/api/workspace.py`, `backend/repositories/workspace.py` |
| Dự báo EC tháng | Random Forest tại Tân Châu, Mỹ Thuận, Mỹ Tho; khí tượng và thủy văn tháng t−2. Mô hình chính Mỹ Tho: `20261108T_HYDROLOGY_PRIMARY_V1` | `backend/domain/multivariate_ec.py`, `data/models/multivariate_registry.json`, `runs/multivariate_ec/` |
| Dự báo EC ngày (V2 phục vụ) | EC đỉnh triều h = 1, 3, 7 ngày tại Rạch Mương, Vàm Kênh, Vàm Giồng; persistence trừ khi mô hình qua cổng 5% | `backend/services/daily_forecast.py`, `data/models/daily_registry.json`, `runs/daily_ec/` |
| Nội suy không gian | Tháng: tuyến tính từng chặng qua 3 trạm MRC, cộng biên cửa sông V2. Ngày: neo theo tuyến (`routes_v1`), lớp nghiêm ngặt | `backend/domain/river_interpolation.py`, `daily_anchors.py`, `backend/services/spatial_simulation.py`, `config/spatial_daily_strict.json` |
| CSDL quan hệ | `dongthap_gis` (chính) và `dongthap_gis_acc` (nghiệm thu), PostgreSQL 17 + PostGIS | `sql/`, [docs/DATABASE_GUIDE.md](docs/DATABASE_GUIDE.md) |
| Hỗ trợ quyết định (DSS) | Hồ sơ cống: phần A là xu thế dự báo, phần B là điều kiện đo thực tế. Chỉ rà soát, không phát lệnh đóng/mở | `backend/domain/gates.py`, `gate_intake_rules.py`, `frontend/src/features/gate-*.js` |
| Kiểm định triển vọng | Mùa 01/12/2026–31/05/2027. V2 phát hành chính; V4, V5 chạy bóng. Sổ chỉ ghi thêm, có chuỗi hash và neo hash | `scripts/prospective/`, `data/prospective/`, `D:\Study\TLCN-v4`, `D:\Study\TLCN-v5` |

## Tài liệu trung tâm

| Cần gì | Mở |
|---|---|
| File nào làm gì, hàm nào, chạy gì | [PROJECT_MAP.md](PROJECT_MAP.md) |
| Sơ đồ kiến trúc và 10 luồng | [docs/SYSTEM_ARCHITECTURE.md](docs/SYSTEM_ARCHITECTURE.md) |
| Bản nào là gốc | [docs/SOURCE_OF_TRUTH.md](docs/SOURCE_OF_TRUTH.md) |
| Danh mục tài sản dữ liệu (cột `lifecycle`: ACTIVE, FROZEN, RESEARCH, STAGING, SUPERSEDED, LEGACY, REPRODUCIBLE, DUPLICATE_CANDIDATE) | [docs/DATA_CATALOG.csv](docs/DATA_CATALOG.csv) |
| Đường dẫn cũ (trước 02/12/2026) nay ở đâu | [data/metadata/path_map.csv](data/metadata/path_map.csv) |
| CSDL | [docs/DATABASE_GUIDE.md](docs/DATABASE_GUIDE.md) |
| Kết quả nghiên cứu chính thức và bản đã thay | [docs/RESEARCH_GUIDE.md](docs/RESEARCH_GUIDE.md) |
| Vận hành, scheduler, sự cố, sao lưu | [docs/OPERATIONS_GUIDE.md](docs/OPERATIONS_GUIDE.md) |
| Thư mục trên máy, worktree | [docs/workspace_inventory.csv](docs/workspace_inventory.csv), [docs/ARCHIVE_INDEX.md](docs/ARCHIVE_INDEX.md) |
| Quy tắc khoa học, mô hình, giới hạn | [CLAUDE.md](CLAUDE.md), [docs/thesis/tong_quan_du_an_2026-12-01.md](docs/thesis/tong_quan_du_an_2026-12-01.md) |

**Ký hiệu mức độ an toàn của lệnh:**

- 🟢 **chỉ đọc**: an toàn để chạy bất cứ lúc nào ngoài khung cấm.
- 🟡 **ghi tệp tạm hoặc báo cáo**: ghi tệp nhưng không chạm dữ liệu hay mô hình.
- 🔴 **ghi dữ liệu, CSDL hoặc artifact**: chỉ chạy khi chủ động muốn thay đổi.

**Khung cấm:** không thao tác trong `D:\Study\TLCN` lúc **08:45–09:45 và 16:45–17:45** (giờ Việt Nam). Lúc đó các tác vụ dự báo đang chạy.

## Cấu trúc thư mục

```text
backend/  frontend/  sql/  tests/  tools/  config/     mã ứng dụng, migration, test, CLI, cấu hình
data/
  raw/<lĩnh vực>/<bộ dữ liệu>   nguồn gốc: observations, hydrology, meteorology, tides, oceanography,
                                terrain, climate, spatial, salinity_models, supplied
  external/                     10 nguồn bị ghim cho scheduler/chạy bóng đến sau 31/05/2027
  derived/  metadata/  spatial/  models/  research/  holdout/  live/  prospective/  staging/  archive/
runs/                           artifact mô hình (khóa)
outputs/                        bằng chứng: monthly_research, daily_research, spatial, data_quality,
                                acceptance, operations
scripts/                        prospective, live (scheduler); collection, processing, training,
                                evaluation, audit, spatial, db, ops, acc, tuning, utilities
docs/                           hub ở gốc; operations, research, thesis, system, history
reports/  archive/              báo cáo sinh ra; tệp lưu trữ có MANIFEST
```

Mỗi thư mục lớn có `README.md` riêng: [data/](data/README.md), [data/external/](data/external/README.md), [outputs/](outputs/README.md), [scripts/](scripts/README.md). Các ngoại lệ vẫn ở vị trí cũ được ghi rõ lý do trong các README đó.

---

## 1. RUN: chạy hệ thống hiện có

Không cần build dữ liệu hay huấn luyện lại để chạy hoặc kiểm tra hệ thống.

### Web chính (cổng 8000, CSDL `dongthap_gis`)

```powershell
Set-Location 'D:\Study\TLCN'
.\start.ps1
```

- **Mức độ:** 🟡. Lệnh build `frontend/dist`, rồi chạy FastAPI. Chỉ đọc CSDL và tệp dữ liệu.
- **Địa chỉ:** mở `http://127.0.0.1:8000/workspace.html`. Dừng bằng `Ctrl+C`.
- **Tùy chọn.**
  - `-Mode snapshot`: đọc `data/research/workspace.json` thay cho PostgreSQL.
  - `-SkipBuild`: bỏ bước build, chỉ dùng khi `frontend/dist` đã mới.
  - `-Port 8016`: đổi cổng. Không dùng khi môi trường nghiệm thu đang chạy.
- **Trạng thái 01/12/2026 22:30.** Không có tiến trình nào giữ cổng 8000. Web không chạy thường trực mà khởi động khi cần. Lần chạy thử ở cổng tạm 8099 trả 200 cho `/api/v1/health`, `/ready`, `/stations`, `/workspace.html`.

### Môi trường nghiệm thu (cổng 8016, CSDL `dongthap_gis_acc`)

```powershell
Set-Location 'D:\Study\TLCN-acc'
$env:ACC_APP_DSN = 'host=127.0.0.1 port=5432 user=acc_app_reader dbname=dongthap_gis_acc'
.\.venv\Scripts\python.exe scripts\acc\serve_8016.py preflight
.\.venv\Scripts\python.exe scripts\acc\serve_8016.py serve
```

- **Mức độ:** 🟢 với `preflight`, 🟡 với `serve`.
- **Mật khẩu** lấy từ tệp pgpass của chủ dự án, không ghi trong lệnh.
- **Đây là môi trường nghiệm thu.** Các chức năng ở đây (lớp ngày đọc `dongthap_gis_acc`, migration 42–50) **chưa** triển khai lên `dongthap_gis`.

### Tác vụ tự động

Năm tác vụ `TLCN_*` của Windows Task Scheduler tự chạy hằng ngày và mỗi Chủ nhật. Không cần khởi động tay. Xem trạng thái (🟢):

```powershell
Get-ScheduledTask TLCN* | Get-ScheduledTaskInfo | Format-Table TaskName, LastRunTime, LastTaskResult, NextRunTime
```

Chi tiết: [docs/OPERATIONS_GUIDE.md](docs/OPERATIONS_GUIDE.md).

### Kiểm thử an toàn

Các lệnh sau chạy trên snapshot hoặc dữ liệu giả, không ghi CSDL, không huấn luyện:

| Lệnh | Mức độ | Thời gian |
|---|---|---|
| `.venv\Scripts\python.exe -m tools check smoke` | 🟢 test cốt lõi | ~1 phút |
| `node --test tests/*.test.mjs` | 🟢 | vài giây (208 test) |
| `.venv\Scripts\python.exe -m unittest discover -s tests -p "test_*.py"` | 🟢 (một số test tạo tệp tạm trong thư mục tạm của hệ thống) | ~2 phút (554 test, 43 bỏ qua) |
| `npm.cmd --prefix frontend run build` | 🟡 ghi `frontend/dist` | ~20 giây |
| `.venv\Scripts\python.exe -X utf8 -m scripts.prospective.anchor_log` | 🟢 kiểm chuỗi hash và neo sổ V2 | vài giây |
| `.venv\Scripts\python.exe -I -B scripts\spatial\check_locked_assets.py --out <tệp>.json --compare outputs\operations\consolidation_20261201\locked_assets_before.json` | 🟡 ghi tệp báo cáo hash 90 tài sản khóa | vài giây |
| `.venv\Scripts\python.exe scripts\ops\check_webgis_setup.py` | 🟡 kiểm cấu hình và kết nối, ghi báo cáo vào `runs/setup_checks/` | vài giây |

---

## 2. SETUP: cài máy mới

1. **Python 3.12 và Node.js.** Môi trường đang phục vụ dùng Python 3.12.5.
2. **Tạo môi trường Python** theo đúng phiên bản đã nghiệm thu (🟡 ghi `.venv`):

   ```powershell
   python -m venv .venv
   .venv\Scripts\python.exe -m pip install -r requirements-prototype.txt -r requirements-forecast-multivariate.txt -r backend/requirements-api.txt -c requirements-lock-serving-20261201.txt
   npm.cmd --prefix frontend ci
   ```

   - `requirements-lock-serving-20261201.txt` là danh sách gói chính xác của môi trường đang chạy (pandas 2.3.3, scikit-learn 1.9.1, FastAPI 0.141.1…).
   - `requirements.txt` ghi `pandas>=3.0`, mâu thuẫn với bản đã nghiệm thu. **Không dùng file này** để tạo môi trường phục vụ.
   - **Không nâng cấp** `.venv-api` đang chạy trên máy chính. `.venv` là junction trỏ tới `.venv-api`.
3. **Cấu hình.** Chép `.env.example` thành `.env`, rồi điền thông tin kết nối. **Không commit, không in nội dung `.env`.**
4. **CSDL mới.** 🔴 Các lệnh `--apply` ghi CSDL. Chỉ làm khi dựng một CSDL mới, theo [docs/operations/run_guide.md](docs/operations/run_guide.md) và [docs/database-security.md](docs/database-security.md):
   - `scripts/db/apply_dss_storage.py --apply`;
   - `python -m tools security roles --apply`;
   - `python -m tools security field-keys --apply`;
   - `scripts/db/apply_dss_migration.py ... --apply`.

   Không chạy các lệnh này trên `dongthap_gis` đang phục vụ.
5. **Dữ liệu lớn không nằm trong Git** (FES2022b 11 GB, nhiều bộ trong `data/external/`). Chép từ bản sao lưu và kiểm SHA-256 theo `manifest.json` của từng bộ.
6. **Tác vụ tự động.** Đăng ký bằng `scripts/prospective/register_task.ps1` (🔴 sửa Task Scheduler). Chủ dự án tự chạy.

---

## 3. REBUILD: tái tạo dữ liệu hoặc huấn luyện

**Tất cả lệnh trong mục này đều 🔴: chúng có thể ghi đè dữ liệu dẫn xuất, artifact mô hình hoặc registry.** Không chạy để "kiểm tra" hệ thống.

Không chạy các lệnh này với tài sản khóa: protocol, registry, `runs/daily_ec`, `data/derived/ec_unified_20261129`, `station_master_v2`, ứng viên V5. Muốn đổi mô hình phục vụ thì tạo version mới, đánh giá cùng giao thức, rồi chủ dự án quyết định.

| Việc | Lệnh | Ghi vào |
|---|---|---|
| Dựng lại snapshot workspace | `scripts/processing/build_research_workspace.py --fit`, rồi `scripts/processing/import_research_workspace.py --apply` | `data/research/`, schema `webgis_research` |
| Huấn luyện mô hình tháng | `python -m tools model train --apply` (không `--apply` thì chỉ in kế hoạch) | `runs/multivariate_ec/`, `data/models/multivariate_registry.json` |
| Đóng gói mô hình Mỹ Tho | `scripts/training/train_mytho_hydrology_primary.py` | `runs/multivariate_ec/mytho/` |
| Đóng gói RF_compact cũ | `python -m tools model package-rf --lag 5` hoặc `--lag 35` | `runs/local_ec_backtest/` |
| Hồi cứu rolling | `python -m tools backtest rolling` | `outputs/` |
| Cập nhật khí tượng | `python -m tools weather update` | `data/external/multivariate_weather/` |
| Tải FES2022b | `python -m tools source fes --download` | `data/raw/tides/fes2022b/` (11 GB) |
| Mô hình ngày | `scripts/training/train_daily_ec_v2_20261129.py` | `runs/daily_ec/` (**tài sản khóa**: không chạy trong mùa) |
| Thí nghiệm nghiên cứu | `scripts/experiment_*`, `scripts/evaluate_*` | `outputs/<thí nghiệm>/` |
| Danh mục dữ liệu | `scripts/utilities/build_data_catalog.py` | `docs/DATA_CATALOG.csv` (🟡) |

**Tên script cũ.** Lệnh chuyển vào `tools/` ngày 17/11 (commit `9e0551d`). Manifest cũ trong `runs/` và `outputs/` giữ đường dẫn cũ làm bằng chứng. Ánh xạ:

| Tên cũ | Hiện tại |
|---|---|
| `scripts/train_multivariate_ec.py` | `python -m tools model train` |
| `scripts/backtest_asof_ec.py` | `python -m tools backtest rolling` |
| `scripts/update_multivariate_weather.py` | `python -m tools weather update` |
| `scripts/verify_mrc_export.py` | `python -m tools observation verify-mrc <ZIP>` |
| `scripts/setup_security.py`, `setup_field_keys.py` | `python -m tools security roles` / `field-keys` |
| `scripts/pack_rf_compact_run.py`, `pack_rf_compact_lag30.py` | `python -m tools model package-rf --lag 5` / `--lag 35` |
| `scripts/check.ps1` | `python -m tools check smoke` / `full` |
| `scripts/utilities/START_FES_DOWNLOAD.cmd` | `python -m tools source fes --download` |

---

## 4. Giới hạn cần nói đúng

- **Mô hình tháng Mỹ Tho** được học trên dữ liệu tới 12/2023. Điểm đánh giá là hồi cứu, chưa phải kiểm định mù.
- **Mẫu 692 mS/m ngày 15/03/2020** là đúng theo xác nhận của chủ dự án. Không loại mẫu này.
- **Dự báo ngày.** Persistence rất khó vượt với hai mùa nhãn. Kết quả chạy bóng tới hạn nộp đồ án (30/12/2026) chỉ là sơ bộ.
- **Bản đồ** là nội suy một chiều, không phải mô hình lan truyền mặn.
  - Đoạn sau cống không có EC đo.
  - Màu cống không phản ánh trạng thái đóng/mở thật.
- **Quy đổi.** g/L ≈ 0,0064 × EC (mS/m) chỉ là quy đổi tham khảo. Màu cảnh báo luôn dựa trên EC. Ngưỡng cây trồng mẫu chưa được xác nhận.
- **RIA2** chỉ là điểm tham khảo, không làm neo nội suy.
