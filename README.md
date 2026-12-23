# Con nước sông Tiền — WebGIS Giám sát, Dự báo Xâm nhập mặn và Bảo mật Cơ sở dữ liệu

Hệ thống WebGIS phục vụ theo dõi độ mặn thực đo, dự báo xu thế 7 ngày tới, rà soát điều kiện lấy nước tại cống và kiểm soát phân quyền/bảo mật cơ sở dữ liệu ở hạ lưu sông Tiền (Đồng Tháp – Tiền Giang).

> **Lưu ý về nhánh `main`:** Nhánh mặc định `main` chỉ lưu **mã nguồn sạch** (khoảng **7,7 MB**) để thuận tiện nộp bài, duyệt code và chạy CI. Toàn bộ dữ liệu lớn (`data/`), kết quả mô hình đã huấn luyện (`runs/`), báo cáo nghiên cứu (`outputs/`, `reports/`) và tài liệu đồ án (`docs/`) được lưu riêng trên nhánh **`TinBranch`** và bản sao lưu PostgreSQL (`dongthap_gis`).

---

## 1. Tính năng chính

- **Bản đồ mặn & quan trắc trực tuyến**
  - Bản đồ tương tác sông Tiền, tuyến kênh, mạng lưới trạm quan trắc và công trình cống.
  - Theo dõi chuỗi 7 ngày thực đo kết hợp 7 ngày dự báo, sóng mặn 24 giờ theo con nước, thủy triều và các yếu tố khí tượng (mưa, nhiệt độ, gió).
  - Tra cứu điểm bất kỳ trên bản đồ kèm so sánh với ngưỡng chịu mặn tham khảo theo nhóm cây trồng (ranh xâm nhập mặn, cây ăn trái, lúa theo giai đoạn).
  - Nút **Tải nhanh Excel** dữ liệu 30 ngày của trạm đang chọn dành riêng cho cán bộ.
- **Quản lý cống & hỗ trợ rà soát lấy nước**
  - Tra cứu công trình thủy lợi qua ô tìm kiếm thông minh (mặc định ưu tiên các cống đã định vị, hỗ trợ tìm trên toàn bộ danh mục).
  - Theo dõi xu thế mặn gần cống và rà soát số đo thực tế hai phía trong – ngoài cống (hỗ trợ ra quyết định, không tự động phát lệnh đóng/mở cống).
  - Quy trình đề xuất và phê duyệt công trình mới kèm bản đồ định vị tọa độ.
- **Phiếu đo độ mặn thực địa & cập nhật bản tin (`#field-intake`)**
  - Nhập kết quả đo theo **độ mặn (`g/L`)** hoặc **độ dẫn điện (`EC`)**.
  - Chọn vị trí trực quan trên bản đồ OpenLayers, dán liên kết/tọa độ Google Maps hoặc lấy GPS thiết bị.
  - Quy trình kiểm duyệt 2 bước có trigger chống tự duyệt tại tầng cơ sở dữ liệu.
  - Chức năng đồng bộ bản tin quan trắc thủ công chỉ dành riêng cho **Cán bộ kiểm tra** (`INSPECTOR`).
- **Kho dữ liệu & xuất báo cáo**
  - Lọc dữ liệu đa trạm theo ngày/tuần/tháng, trực quan hóa bằng biểu đồ so sánh có chú thích rõ ràng và xuất báo cáo Excel, CSV, PDF.
- **Theo dõi & đối chiếu mô hình**
  - Đối chiếu số liệu thực đo với dự báo theo từng trạm, theo dõi độ tin cậy và lịch sử phát hành dự báo.

---

## 2. Kiến trúc & Bảo mật cơ sở dữ liệu

### Công nghệ sử dụng

| Tầng | Công nghệ chính |
|---|---|
| **Frontend** | HTML/CSS/JavaScript (ES Modules), OpenLayers 6, Vite 5 |
| **Backend API** | Python 3.12, FastAPI, Uvicorn, Pydantic v2, `psycopg` 3 (`psycopg-pool`), PyJWT |
| **Cơ sở dữ liệu & Bảo mật** | PostgreSQL 17 + PostGIS, Role tối thiểu quyền (`webgis_reader`, `webgis_writer`, `meteo_etl_loader`, `prospective_loader`), Row-Level Security (RLS), schema `webgis_security`, Trigger chống tự duyệt phiếu đo, Audit Log chỉ ghi thêm |
| **Dự báo & Phân tích** | `scikit-learn`, `pandas`, `numpy`, `openpyxl` |

### Phân quyền 3 vai trò (RBAC)

| Vai trò | Mã quyền | Phạm vi chính |
|---|---|---|
| Khách | `PUBLIC` | Xem bản đồ mặn, trạm công khai, phiếu đo đã duyệt, thông tin công trình và mô hình công khai. |
| Cán bộ đo | `FIELD_STAFF` | Gửi phiếu đo độ mặn thực địa, đề xuất công trình, rà soát hồ sơ cống, tải nhanh Excel dữ liệu trạm và xem kho dữ liệu. |
| Cán bộ kiểm tra | `INSPECTOR` | Toàn bộ quyền cán bộ đo cộng thêm duyệt/từ chối phiếu đo & đề xuất công trình (không tự duyệt phiếu của mình) và chạy đồng bộ bản tin thủ công. |

---

## 3. Cấu trúc mã nguồn

```text
.
├── backend/                  # FastAPI: api/, auth/, domain/, repositories/, services/, schemas.py, security.py
├── frontend/                 # Ứng dụng WebGIS Vite + OpenLayers (index/workspace/station/research.html, src/, public/)
├── sql/                      # 61 script khởi tạo & migration PostgreSQL/PostGIS, RLS, Audit Log (00 → 58)
├── scripts/                  # Pipeline dữ liệu, migration CSDL, ETL khí tượng, huấn luyện/đánh giá mô hình, vận hành
├── tools/                    # CLI tiện ích (khởi tạo bảo mật, kiểm thử nhanh, huấn luyện, xử lý dữ liệu)
├── config/                   # Cấu hình định tuyến không gian, registry và thông số pipeline (JSON/YAML)
├── tests/                    # Kiểm thử đơn vị & tích hợp (Python unittest và Node.js test runner)
├── .github/workflows/ci.yml  # Workflow CI kiểm tra frontend, backend và Docker build
├── .env.example              # Mẫu biến môi trường (không chứa mật khẩu thật)
├── Dockerfile                # Cấu hình đóng gói container (chế độ PostgreSQL)
├── requirements-prototype.txt
├── requirements-forecast-multivariate.txt
├── requirements-dev.txt
├── requirements.txt
├── run_webgis.py             # Entrypoint chạy server FastAPI + phục vụ frontend/dist
├── run_gate_advisor.py       # Entrypoint tiện ích rà soát cống
├── run_deploy_tunnel.ps1     # Script triển khai tunnel cục bộ (không chứa secret)
└── start.ps1                 # Script PowerShell build frontend và khởi động nhanh trên Windows
```

---

## 4. Hướng dẫn cài đặt & khởi chạy cục bộ

### Yêu cầu môi trường

- **Python** 3.12+
- **Node.js** 20+ (khuyến nghị Node 22)
- **PostgreSQL** 16 hoặc 17 kèm extension **PostGIS**

### Bước 1: Cài đặt thư viện

```powershell
# Tạo và cài đặt môi trường Python (phục vụ API & dự báo)
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-prototype.txt

# (Tùy chọn) Cài đầy đủ công cụ ETL & kiểm thử mở rộng
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt

# Cài đặt gói frontend
npm --prefix frontend ci
```

### Bước 2: Cấu hình biến môi trường

Sao chép `.env.example` thành `.env` và điền thông tin kết nối PostgreSQL cùng khóa ký JWT cục bộ (**không commit tệp `.env`**):

```powershell
Copy-Item .env.example .env
```

Các biến quan trọng: `PGHOST`, `PGPORT`, `PGDATABASE`, `WEBGIS_DB_USER`, `WEBGIS_DB_PASSWORD`, `DSS_PGUSER`, `DSS_PGPASSWORD`, `WEBGIS_AUTH_SECRET`, `WEBGIS_ALLOWED_HOSTS`, `WEBGIS_SECURITY_ENABLED=true`.

### Bước 3: Khởi tạo cơ sở dữ liệu & bảo mật (chỉ khi dựng CSDL mới)

1. Tạo cơ sở dữ liệu PostgreSQL (mặc định `dongthap_gis`) và bật extension `postgis`.
2. Áp dụng các script schema & migration trong thư mục `sql/` (từ `sql/00_preflight_v1.sql` đến `sql/58_field_measurement_salinity_unit.sql`) cùng công cụ hỗ trợ trong `scripts/db/`.
3. Thiết lập role tối thiểu quyền và khóa ký JWT:

   ```powershell
   .\.venv\Scripts\python.exe -m tools.security_setup roles --apply
   .\.venv\Scripts\python.exe -m tools.security_setup auth-secret --apply
   ```

4. Khi cần nạp bộ tệp vận hành vào bảng `web_files` trong PostgreSQL (lấy từ nhánh `TinBranch` hoặc bản sao lưu):

   ```powershell
   .\.venv\Scripts\python.exe scripts/db/sync_web_data.py --apply
   ```

### Bước 4: Build & chạy ứng dụng

Trên Windows (tự build `frontend/dist` rồi chạy FastAPI):

```powershell
.\start.ps1
```

Hoặc chạy thủ công từng bước:

```powershell
npm --prefix frontend run build
.\.venv\Scripts\python.exe run_webgis.py --mode postgres --port 8000
```

Sau khi khởi động:
- Giao diện WebGIS: `http://127.0.0.1:8000/workspace.html`
- Tài liệu API (Swagger): `http://127.0.0.1:8000/docs`

---

## 5. Kiểm thử

Các lệnh kiểm thử hoạt động độc lập trên nhánh `main` (chỉ cần mã nguồn, không cần bộ dữ liệu 2,4 GB):

```powershell
# Kiểm thử unit frontend (auth & logic biểu mẫu)
node --test frontend/src/auth/auth-service.test.js frontend/src/features/gate-simulation-draft.test.js

# Build kiểm tra frontend production
npm --prefix frontend run build

# Kiểm tra cú pháp toàn bộ backend & tools
.\.venv\Scripts\python.exe -m compileall -q backend tools run_webgis.py run_gate_advisor.py
```

Các bộ kiểm thử tích hợp mở rộng trong `tests/test_*.py` và `tests/gated_waterways.test.mjs` yêu cầu kết nối PostgreSQL kiểm thử (`WEBGIS_TEST_PG_DSN`) và dữ liệu không gian từ nhánh `TinBranch`.

---

## 6. Tổ chức nhánh Git & Lưu ý kỹ thuật

### Tổ chức nhánh

| Nhánh | Nội dung |
|---|---|
| `main` (mặc định) | Chỉ chứa mã nguồn sạch, SQL migration, cấu hình, kiểm thử và hướng dẫn sử dụng. |
| `TinBranch` | Nhánh phát triển đầy đủ kèm dữ liệu (`data/`), mô hình (`runs/`), báo cáo (`outputs/`, `reports/`) và tài liệu đồ án (`docs/`). |

### Giới hạn khoa học & vận hành

1. Giá trị nội suy trên sông/kênh chỉ mang tính tham khảo; cần đo kiểm trực tiếp tại điểm lấy nước trước khi sử dụng.
2. Quy đổi độ mặn `g/L ≈ 0,0064 × EC (mS/m)` chỉ là hệ số quy đổi tham khảo.
3. Trạng thái và khuyến nghị tại mục **Quản lý cống** chỉ phục vụ rà soát hỗ trợ quyết định, không tự động điều khiển đóng/mở cống.
