# Con nước sông Tiền — WebGIS Giám sát, Dự báo Xâm nhập mặn và Bảo mật Cơ sở dữ liệu

Hệ thống WebGIS phục vụ theo dõi độ mặn thực đo, dự báo xu thế 7 ngày tới, rà soát điều kiện lấy nước tại cống và kiểm soát phân quyền/bảo mật cơ sở dữ liệu ở hạ lưu sông Tiền (Đồng Tháp mới).

> **Lưu ý:** Kho mã nguồn **`dongthap-salinity-webgis`** chỉ chứa **mã nguồn sạch** (~3,5 MB lịch sử Git, giữ nguyên các commit code của hai thành viên) để thuận tiện nộp bài, duyệt mã nguồn và chạy CI. Dữ liệu quan trắc lớn (`data/`), mô hình đã huấn luyện (`runs/`), báo cáo nghiên cứu (`outputs/`, `reports/`), tài liệu đồ án (`docs/`) và bản sao lưu cơ sở dữ liệu PostgreSQL (`dongthap_gis`) được quản lý tách biệt khỏi Git.

---

## 1. Tính năng chính

- **Bản đồ mặn & quan trắc trực tuyến**
  - Bản đồ tương tác sông Tiền, mạng kênh nội đồng, lớp lưới raster 250 m, mạng lưới trạm quan trắc và công trình cống.
  - Theo dõi chuỗi 7 ngày thực đo kết hợp 7 ngày dự báo, sóng mặn 24 giờ theo con nước, thủy triều và các yếu tố khí tượng (mưa, nhiệt độ, gió).
  - Tra cứu điểm bất kỳ trên bản đồ kèm đối chiếu ba bộ ngưỡng độ mặn tham khảo (`g/L`): ranh xâm nhập mặn (1 & 4 g/L), cây ăn trái (0,5 & 1 g/L) và lúa theo giai đoạn (1 & 2 g/L).
  - Nút **Tải nhanh Excel** dữ liệu 30 ngày của trạm đang chọn dành riêng cho cán bộ.
- **Quản lý cống & hỗ trợ rà soát lấy nước**
  - Tra cứu công trình thủy lợi qua ô tìm kiếm gộp (mặc định ưu tiên các cống đã định vị, hỗ trợ tìm trên toàn bộ danh mục).
  - Theo dõi xu thế mặn gần cống và rà soát số đo thực tế hai phía trong – ngoài cống (hỗ trợ ra quyết định, không tự động phát lệnh đóng/mở cống).
  - Quy trình đề xuất và phê duyệt công trình mới kèm bản đồ xem trước tọa độ.
- **Phiếu đo độ mặn thực địa & cập nhật bản tin (`#field-intake`)**
  - Nhập kết quả đo theo **độ mặn (`g/L`)** hoặc **độ dẫn điện (`EC`)**.
  - Chọn vị trí trực quan trên bản đồ OpenLayers, dán liên kết/tọa độ Google Maps hoặc lấy GPS thiết bị.
  - Quy trình kiểm duyệt 2 bước có trigger chống tự duyệt tại tầng cơ sở dữ liệu.
  - Chức năng đồng bộ bản tin quan trắc thủ công chỉ dành riêng cho **Cán bộ kiểm tra** (`INSPECTOR`).
- **Kho dữ liệu & xuất báo cáo**
  - Lọc dữ liệu đa trạm theo ngày/tuần/tháng (mở trực tiếp mặc định nạp 3 trạm tham chiếu; chuyển từ thẻ trạm ở Bản đồ mặn giữ duy nhất trạm vừa chọn), xem biểu đồ có chú thích và xuất Excel (2 trang tính), CSV, PDF.
- **Theo dõi & đối chiếu mô hình**
  - Đối chiếu số liệu thực đo với dự báo theo từng trạm, theo dõi sai số/tỷ lệ bỏ sót cảnh báo (FNR), kiểm tra SHA-256 và chạy thử cấu hình Random Forest (Model Lab) trên tập kiểm định.

---

## 2. Kiến trúc & Bảo mật cơ sở dữ liệu

### Công nghệ sử dụng

| Tầng | Công nghệ chính |
|---|---|
| **Frontend** | HTML/CSS/JavaScript (ES Modules), OpenLayers 6, Vite 5 |
| **Backend API** | Python 3.12, FastAPI, Uvicorn, Pydantic v2, `psycopg` 3 (`psycopg-pool`), PyJWT |
| **Cơ sở dữ liệu & Bảo mật** | PostgreSQL 17 + PostGIS 3.6, Role tối thiểu quyền (`webgis_reader`, `webgis_writer`, `meteo_etl_loader`, `prospective_loader`), Row-Level Security (RLS), schema `webgis_security`, Trigger chống tự duyệt phiếu đo, Audit Log chỉ ghi thêm |
| **Dự báo & Phân tích** | `scikit-learn`, `SciPy`, `pandas`, `numpy`, `Pillow`, `httpx`, `openpyxl` |

### Phân quyền 3 vai trò (RBAC)

| Vai trò | Mã quyền | Phạm vi chính |
|---|---|---|
| Khách | `PUBLIC` | Xem bản đồ mặn, trạm công khai, phiếu đo đã duyệt, thông tin công trình và cột trái Quản lý cống (không thấy thuật ngữ kỹ thuật hay dữ liệu nội bộ). |
| Cán bộ đo | `FIELD_STAFF` | Toàn bộ quyền công khai cộng thêm Tổng quan, Kho dữ liệu, tải nhanh Excel 30 ngày, rà soát cống, gửi phiếu đo độ mặn thực địa, đề xuất công trình và xem/chạy thử Mô hình. |
| Cán bộ kiểm tra | `INSPECTOR` | Toàn bộ tab nghiệp vụ, duyệt/từ chối phiếu đo (không tự duyệt phiếu của mình), duyệt đề xuất công trình, duyệt tài khoản cán bộ và đồng bộ bản tin thủ công. Không tự động kế thừa quyền gửi phiếu đo của `FIELD_STAFF`. |

---

## 3. Cấu trúc mã nguồn

```text
.
├── backend/                  # FastAPI: api/, auth/, domain/, repositories/, services/, schemas.py, security.py
├── frontend/                 # Ứng dụng WebGIS Vite + OpenLayers (index/workspace/station/research.html, src/, public/)
├── sql/                      # 40 script khởi tạo & migration vận hành PostgreSQL/PostGIS, RLS, Audit Log (kèm sql/README.md phân nhóm)
├── scripts/                  # Pipeline dữ liệu, migration CSDL, ETL khí tượng, huấn luyện/đánh giá mô hình, vận hành
├── tools/                    # CLI tiện ích (khởi tạo bảo mật, kiểm thử nhanh, huấn luyện, xử lý dữ liệu)
├── config/                   # Cấu hình định tuyến không gian, registry và thông số pipeline (JSON/YAML)
├── tests/                    # Kiểm thử đơn vị & tích hợp (Python pytest/unittest và Node.js test runner)
├── .github/workflows/ci.yml  # Workflow CI kiểm tra frontend và backend
├── .env.example              # Mẫu biến môi trường (không chứa mật khẩu thật)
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

### Bước 1: Tải mã nguồn & cài đặt thư viện

```powershell
git clone https://github.com/TimmyVonAtaraxia/dongthap-salinity-webgis.git
cd dongthap-salinity-webgis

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

### Bước 3: Khởi tạo cơ sở dữ liệu & bảo mật (khi dựng CSDL mới)

1. Tạo cơ sở dữ liệu PostgreSQL (mặc định `dongthap_gis`) và bật extension `postgis`.
2. Áp dụng các script schema & migration trong thư mục `sql/` (từ `sql/00_preflight_v1.sql` đến `sql/58_field_measurement_salinity_unit.sql`) hoặc khôi phục từ bản sao lưu PostgreSQL `dongthap_gis` đi kèm đồ án.
3. Thiết lập role tối thiểu quyền và khóa ký JWT:

   ```powershell
   .\.venv\Scripts\python.exe -m tools.security_setup roles --apply
   .\.venv\Scripts\python.exe -m tools.security_setup auth-secret --apply
   ```

4. Khi cần nạp bộ tệp dữ liệu và mô hình vận hành vào bảng `dss_reference.web_file` trong PostgreSQL (từ gói dữ liệu bàn giao ngoài Git):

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

Các lệnh kiểm thử độc lập từ mã nguồn (không yêu cầu gói dữ liệu lớn):

```powershell
# Kiểm thử unit frontend (auth, logic biểu mẫu và tiện ích WebGIS)
node --test frontend/src/auth/auth-service.test.js frontend/src/features/gate-simulation-draft.test.js tests/*.test.mjs

# Build kiểm tra frontend production
npm --prefix frontend run build

# Kiểm tra cú pháp toàn bộ backend & tools
.\.venv\Scripts\python.exe -m compileall -q backend tools run_webgis.py run_gate_advisor.py
```

Bộ kiểm thử phía máy chủ trong `tests/test_*.py` (72 tệp, 542 hàm kiểm thử) kiểm tra API, xác thực, phân quyền, RLS, nội suy, phiếu đo, rà soát cống và mô hình; một số test tích hợp yêu cầu kết nối PostgreSQL kiểm thử (`WEBGIS_TEST_PG_DSN`).

---

## 6. Lưu ý vận hành & Giới hạn khoa học

- Kho Git này chỉ lưu **mã nguồn sạch** để thuận tiện duyệt code và triển khai; toàn bộ dữ liệu lớn và artifact mô hình được nạp vào bảng `dss_reference.web_file` của PostgreSQL/PostGIS và đồng bộ vào bộ đệm cục bộ khi khởi động.
- Giá trị nội suy trên sông và mạng kênh chỉ mang tính tham khảo (*ước tính*); cần đo kiểm trực tiếp tại điểm lấy nước trước khi sử dụng.
- Quy đổi độ mặn `g/L ≈ 0,0064 × EC (mS/m)` chỉ là hệ số quy đổi tham khảo.
- Trạng thái và khuyến nghị tại mục **Quản lý cống** chỉ phục vụ rà soát hỗ trợ quyết định, không tự động điều khiển đóng/mở cống.
