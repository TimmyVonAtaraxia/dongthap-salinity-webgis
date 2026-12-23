# Cấu trúc script SQL & Migration (`dongthap_gis`)

Thư mục này chỉ giữ lại **40 tệp SQL đang phục vụ trực tiếp hệ thống WebGIS Con nước sông Tiền** (đã lược bỏ các tệp migration của CSDL nghiệm thu riêng `dongthap_gis_acc` và script dữ liệu mẫu cũ). Các tệp kết thúc bằng `_down.sql` dùng để hoàn tác (rollback) khi cần.

## 1. Khởi tạo lõi & Không gian (PostGIS)

| Tệp | Vai trò |
|---|---|
| `00_preflight_v1.sql` | Kiểm tra điều kiện ban đầu (phiên bản PostgreSQL, PostGIS, tên CSDL `dongthap_gis`). |
| `01_core_schema_if_new.sql` | Tạo schema và các bảng lõi (`public.data_source`, `measurement_site`, `irrigation_gate`, ...). |
| `01_toa_do_tram_MyTho_TanChau.sql` | Cập nhật tọa độ danh mục hai trạm tham chiếu Mỹ Tho và Tân Châu. |
| `02_irrigation_gate_dong_thap.sql` | Danh mục khởi tạo công trình cống thủy lợi khu vực Đồng Tháp – Gò Công. |
| `03_admin_boundary_dong_thap.py` | Script nạp ranh giới hành chính tỉnh Đồng Tháp mới. |
| `04_research_workspace.sql` | Bảng hỗ trợ không gian làm việc và dữ liệu nghiên cứu (`dss_reference`). |
| `10_extend_realdata_schema.sql` | Mở rộng lược đồ cho quan trắc thực đo và chuỗi dữ liệu đa nguồn. |

## 2. Bảo mật, Phân quyền (RBAC) & Kiểm toán

| Tệp | Vai trò |
|---|---|
| `31_database_security.sql` | Tạo role tối thiểu quyền (`webgis_reader`, `webgis_writer`), schema `webgis_security` và bảng `audit_log` chỉ ghi thêm. |
| `36_app_user.sql` | Bảng tài khoản `webgis_security.app_user` (mật khẩu băm `scrypt`). |
| `37_app_registration.sql` | Luồng đăng ký tài khoản chờ cán bộ kiểm tra (`INSPECTOR`) duyệt. |
| `38_app_user_username_case_insensitive.sql` | Ràng buộc duy nhất tên đăng nhập không phân biệt hoa/thường. |
| `54_salinity_warehouse_rls_audit.sql` | Bật Row-Level Security (RLS) bắt buộc cho kho độ mặn theo ngày và ghi nhật ký truy cập/xuất dữ liệu. |

## 3. Nghiệp vụ WebGIS, Cống & Phiếu đo thực địa

| Tệp | Vai trò |
|---|---|
| `20_alert_threshold_gate_rule_freshness.sql` | Bộ ngưỡng cảnh báo tham khảo, quy tắc rà soát cống và chính sách độ mới dữ liệu. |
| `30_dss_storage.sql` | Bảng lưu lịch sử dự báo, bộ ngưỡng và bản nháp hồ sơ hỗ trợ quyết định. |
| `32_dss_prediction_stations.sql` / `_down.sql` | Mở rộng danh sách trạm dự báo và rollback an toàn. |
| `33_forecast_issue.sql`, `33b_forecast_issue_guard.sql` | Bảng phát hành dự báo và trigger bảo vệ tính bất biến. |
| `35_field_measurement.sql` | Bảng phiếu đo thực địa (`field_measurement`) và lịch sử duyệt chống tự duyệt. |
| `39_field_measurement_pagination.sql` | Chỉ mục tối ưu phân trang theo con trỏ cho phiếu đo thực địa. |
| `40_workspace_cache_version.sql` | Quản lý phiên bản bộ nhớ đệm `workspace_cache_version`. |
| `51_gate_submission.sql` / `_down.sql` | Tiếp nhận và duyệt đề xuất bổ sung/cập nhật công trình cống. |
| `55_gate_bulletin_warehouse.sql` / `_down.sql` | Kho bản tin độ mặn và mực nước tại công trình cống. |
| `58_field_measurement_salinity_unit.sql` | Cho phép nhập trực tiếp độ mặn theo `g/L` hoặc `EC` trên phiếu đo thực địa. |

## 4. ETL Khí tượng, Kho dữ liệu & Kho tệp `dss_reference.web_file`

| Tệp | Vai trò |
|---|---|
| `41_enrichment_observation_staging.sql` | Bảng trung gian (staging) chuẩn hóa dữ liệu quan trắc bổ sung. |
| `52_meteo_daily_etl.sql` / `_down.sql` | Schema `meteo_etl`, cột hình học tự sinh `GENERATED ALWAYS AS ... STORED` và trigger chặn sửa/xóa bản chụp dự báo khí tượng. |
| `53_prospective_store.sql` / `_down.sql` | Schema `prospective` lưu sổ phát hành và đối chiếu kiểm định theo mùa. |
| `56_web_file.sql` / `_down.sql` | Bảng `dss_reference.web_file` lưu gói tệp dữ liệu và artifact mô hình kèm SHA-256. |
| `57_salinity_daily_obs_upsert_collected_at.sql` / `_down.sql` | Ghi nhận thời điểm thu thập (`collected_at`) khi cập nhật số đo mới hằng ngày. |

## 5. Truy vấn kiểm tra & đối soát (`checks/`)

- `checks/00_kiem_tra_hien_trang.sql` — Kiểm tra hiện trạng bảng và số dòng.
- `checks/01_audit_v2.sql` — Kiểm tra ràng buộc và toàn vẹn dữ liệu.
- `checks/01_erd_query.sql` — Truy vấn đối chiếu quan hệ khóa ngoại (ERD).
- `checks/02_gate_queries.sql` — Kiểm tra danh mục và tọa độ công trình cống.
- `checks/03_webgis_readiness.sql` — Kiểm tra sẵn sàng trước khi mở dịch vụ WebGIS.
