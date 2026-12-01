# scripts/

Sắp theo vai trò ngày 02/12/2026. Bảng đổi đường dẫn nằm trong `data/metadata/path_map.csv`. Chạy script từ gốc dự án: `.venv\Scripts\python.exe scripts\<nhóm>\<tên>.py`, hoặc dùng `python -m tools ...` (xem README gốc).

| Thư mục | Vai trò | Chạy định kỳ? |
|---|---|---|
| `prospective/` | Chu kỳ phát hành dự báo ngày V2, sổ, neo, chấm điểm, snapshot tuần | **Có**, Task Scheduler (`TLCN_DailyEC`, `TLCN_WeeklySnapshot`). Không đổi tên, không di chuyển |
| `live/` | Bộ thu dữ liệu sống của chu kỳ V2 | **Có**, gọi từ `prospective/` |
| `collection/` | Tải nguồn một lần (MRC, Open-Meteo, Zenodo, GRIT, CMEMS, ERA5…). Bộ mới ghi vào `data/staging/` | Không |
| `processing/` | Chuẩn hóa và dựng bộ dữ liệu: `ec_unified_*`, `station_master_v2`, workspace snapshot, holdout, mạng sông | Không |
| `training/` | Huấn luyện và đóng gói mô hình đang phục vụ (tháng Mỹ Tho, ngày V1/V2), biên cửa sông v2, dự báo tháng | Không. Có thể ghi artifact, đọc `--help` trước |
| `evaluation/` | Thí nghiệm và đánh giá nghiên cứu (`evaluate_*`, `experiment_*`, `research_*`, `validate_*`). Không thay registry | Không |
| `audit/` | Kiểm tra dữ liệu, nhãn, thời gian, độ phủ, chất lượng nguồn | Không |
| `spatial/` | Benchmark không gian B0/B0′/B1, tuyến sông, kiểm tài sản khóa | Không |
| `db/` | Migration, quyền, đồng bộ và kiểm tra PostgreSQL. Lệnh có `--apply` ghi thật | Không |
| `ops/` | Kiểm môi trường, bằng chứng chạy, kiểm sổ, chốt truy cập | Không |
| `acc/` | Môi trường nghiệm thu cổng 8016 (`dongthap_gis_acc`) | Không |
| `tuning/` | Tuning V3 (lịch sử, V4/V5 kế thừa) | Không |
| `open_items/`, `utilities/` | Mục mở 29–30/11; catalog dữ liệu và trang tổng quan | Không |

## Còn ở gốc `scripts/` và lý do

- `normalize_tiengiang_dry_bulletins_20261129.py`, `normalize_kttv_nam_bo_salinity_20261129.py`: bộ thu sống `live/sources.py` của scheduler V2 import chúng. Chuyển vào `processing/` sau khi chấm cuối mùa (sau 31/05/2027).
- `evaluate_frozen_ec_gap.py`, `experiment_fes_ec.py`: các script thử nghiệm chưa theo dõi của chủ dự án import chúng theo tên `scripts.<tên>`.
- Các tệp `collect_*_20261129.py`, `experiment_frozen_ec_*_20261125.py`, `calibrate_estuary_boundary_20261126.py`, `probe_*`, `supplement_*`, `verify_enrichment_sources_20261129.py`: tệp chưa theo dõi của chủ dự án, không di chuyển.
