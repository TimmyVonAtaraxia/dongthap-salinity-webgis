<p align="center">
  <img src=".github/assets/banner.png" alt="Con nước sông Tiền: WebGIS theo dõi và dự báo xâm nhập mặn tại Đồng Tháp" width="100%">
</p>

<p align="center">
  <a href="https://github.com/TimmyVonAtaraxia/dongthap-salinity-webgis/actions/workflows/ci.yml"><img src="https://github.com/TimmyVonAtaraxia/dongthap-salinity-webgis/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/Python-3.12-0f7f80?logo=python&logoColor=white" alt="Python 3.12">
  <img src="https://img.shields.io/badge/FastAPI-0f7f80?logo=fastapi&logoColor=white" alt="FastAPI">
  <img src="https://img.shields.io/badge/PostgreSQL-17-0b2b3c?logo=postgresql&logoColor=white" alt="PostgreSQL 17">
  <img src="https://img.shields.io/badge/PostGIS-3.6-0b2b3c" alt="PostGIS 3.6">
  <img src="https://img.shields.io/badge/OpenLayers-6-0b2b3c?logo=openlayers&logoColor=white" alt="OpenLayers 6">
</p>

<p align="center">
  <a href="#tính-năng">Tính năng</a> &nbsp;·&nbsp;
  <a href="#kiến-trúc">Kiến trúc</a> &nbsp;·&nbsp;
  <a href="#phân-quyền">Phân quyền</a> &nbsp;·&nbsp;
  <a href="#cài-đặt">Cài đặt</a> &nbsp;·&nbsp;
  <a href="#kiểm-thử">Kiểm thử</a> &nbsp;·&nbsp;
  <a href="#giới-hạn">Giới hạn</a>
</p>

Vào mùa khô, nước mặn theo triều đi sâu vào hạ lưu sông Tiền. **Con nước sông Tiền** cho người dân và cán bộ thủy lợi biết độ mặn hôm nay, xu thế 7 ngày tới và các điều kiện cần kiểm tra trước khi lấy nước qua cống.

## Tính năng

### Bản đồ mặn

Xem số đo tại trạm, dự báo từng ngày và lớp ước tính trên mạng kênh. Người dùng tìm theo xã hoặc trạm, rồi chọn bộ ngưỡng phù hợp: ranh mặn (1 và 4 g/L), cây ăn trái (0,5 và 1 g/L), lúa theo giai đoạn (1 và 2 g/L).

<p align="center">
  <img src=".github/assets/ban-do-man.webp" alt="Màn hình Bản đồ mặn với các trạm và lớp ước tính trên mạng kênh" width="100%">
</p>

<table>
  <tr>
    <td width="50%" valign="top">
      <h3>Thẻ trạm</h3>
      <p>Độ mặn 7 ngày qua và 7 ngày tới, sóng mặn 24 giờ, thủy triều, mưa, nhiệt độ và gió.</p>
      <img src=".github/assets/the-tram.webp" alt="Thẻ trạm Vàm Kênh với biểu đồ 7 ngày qua và 7 ngày tới" width="100%">
    </td>
    <td width="50%" valign="top">
      <h3>Quản lý cống</h3>
      <p>Đối chiếu số đo hai phía cống với các điều kiện lấy nước. Hệ thống không phát lệnh đóng, mở cống.</p>
      <img src=".github/assets/quan-ly-cong.webp" alt="Màn hình Quản lý cống với kết luận tại trạm gần cống và biểu đồ mặn 14 ngày" width="100%">
    </td>
  </tr>
</table>

### Dành cho cán bộ

| Màn hình | Công dụng |
|:--|:--|
| **Phiếu đo và Bản tin** | Gửi số đo theo g/L hoặc EC kèm vị trí trên bản đồ, duyệt phiếu, đồng bộ bản tin |
| **Kho dữ liệu** | Lọc nhiều trạm theo ngày, tuần, tháng và xuất Excel, CSV, PDF |
| **Mô hình** | So dự báo với số đo, xem sai số và tỷ lệ bỏ sót, chạy thử cấu hình Random Forest |

## Kiến trúc

<p align="center">
  <img src=".github/assets/kien-truc.png" alt="Dữ liệu đi từ nguồn, qua PostgreSQL và FastAPI, đến giao diện web" width="100%">
</p>

<details>
<summary><b>Công nghệ sử dụng</b></summary>

| Tầng | Công nghệ |
|:--|:--|
| Giao diện | JavaScript (ES Modules), OpenLayers 6, Vite 5 |
| Dịch vụ | Python 3.12, FastAPI, Uvicorn, Pydantic 2, psycopg 3, PyJWT |
| Cơ sở dữ liệu | PostgreSQL 17, PostGIS 3.6, Row-Level Security |
| Dự báo và phân tích | scikit-learn, SciPy, pandas, NumPy |

</details>

<details>
<summary><b>Cấu trúc mã nguồn</b></summary>

```text
backend/     API, xác thực, nghiệp vụ và truy cập dữ liệu
frontend/    Ứng dụng web Vite và OpenLayers
sql/         Lược đồ, migration, RLS và nhật ký kiểm toán
scripts/     Thu thập dữ liệu, nạp CSDL, huấn luyện và đánh giá mô hình
tools/       Tiện ích dòng lệnh, gồm thiết lập bảo mật
config/      Cấu hình không gian và pipeline
tests/       Kiểm thử Python và Node.js
```

Danh sách và vai trò từng script SQL nằm ở [sql/README.md](sql/README.md).

</details>

## Phân quyền

| Chức năng | Khách | Cán bộ đo | Cán bộ kiểm tra |
|:--|:-:|:-:|:-:|
| Bản đồ mặn, trạm công khai, Quản lý cống | ✓ | ✓ | ✓ |
| Tổng quan, Kho dữ liệu, Mô hình | – | ✓ | ✓ |
| Gửi phiếu đo thực địa | – | ✓ | – |
| Duyệt phiếu đo, công trình và tài khoản | – | – | ✓ |
| Đồng bộ bản tin thủ công | – | – | ✓ |

- **Lọc theo từng dòng:** PostgreSQL chỉ trả cho khách những dòng công khai.
- **Không tự duyệt:** Người gửi phiếu đo không thể duyệt phiếu của chính mình.
- **Có nhật ký:** Nhật ký kiểm toán chỉ cho ghi thêm.

## Cài đặt

Cần có Python 3.12, Node.js 22 và PostgreSQL 16 hoặc 17 kèm PostGIS.

> [!IMPORTANT]
> Kho này chỉ chứa mã nguồn. Dữ liệu quan trắc, mô hình đã huấn luyện và bản sao lưu CSDL `dongthap_gis` được bàn giao riêng. Thiếu các gói này, ứng dụng không có số liệu để hiển thị.

**1. Tải mã nguồn và cài thư viện**

```powershell
git clone https://github.com/TimmyVonAtaraxia/dongthap-salinity-webgis.git
cd dongthap-salinity-webgis
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-prototype.txt
npm --prefix frontend ci
```

**2. Tạo tệp cấu hình**

```powershell
Copy-Item .env.example .env
```

Điền thông tin kết nối PostgreSQL vào `.env`. Không đưa tệp này lên Git.

**3. Chuẩn bị cơ sở dữ liệu**

Khôi phục bản sao lưu `dongthap_gis` đi kèm đồ án, sau đó tạo các vai trò CSDL và khóa ký phiên đăng nhập:

```powershell
.\.venv\Scripts\python.exe -m tools.security_setup roles --apply
.\.venv\Scripts\python.exe -m tools.security_setup auth-secret --apply
```

**4. Khởi động**

```powershell
.\start.ps1
```

Mở `http://127.0.0.1:8000/workspace.html` để dùng ứng dụng, hoặc `http://127.0.0.1:8000/docs` để xem tài liệu API.

<details>
<summary><b>Dựng CSDL mới, nạp dữ liệu và chạy thủ công</b></summary>

**Dựng CSDL từ đầu.** Tạo CSDL `dongthap_gis`, bật extension `postgis`, rồi áp dụng các script theo hướng dẫn ở [sql/README.md](sql/README.md).

**Nạp gói dữ liệu và mô hình.** Lệnh này ghi thật vào bảng `dss_reference.web_file`:

```powershell
.\.venv\Scripts\python.exe scripts/db/sync_web_data.py --apply
```

**Chạy thủ công từng bước:**

```powershell
npm --prefix frontend run build
.\.venv\Scripts\python.exe run_webgis.py --mode postgres --port 8000
```

**Các biến môi trường chính:** `PGHOST`, `PGPORT`, `PGDATABASE`, `WEBGIS_DB_USER`, `WEBGIS_DB_PASSWORD`, `DSS_PGUSER`, `DSS_PGPASSWORD`, `WEBGIS_AUTH_SECRET`, `WEBGIS_ALLOWED_HOSTS`, `WEBGIS_SECURITY_ENABLED`.

**Công cụ thu thập dữ liệu và kiểm thử mở rộng:** Cài thêm `requirements-dev.txt`.

</details>

## Kiểm thử

```powershell
# Kiểm thử giao diện
node --test frontend/src/auth/auth-service.test.js frontend/src/features/gate-simulation-draft.test.js tests/*.test.mjs

# Build giao diện
npm --prefix frontend run build

# Kiểm tra cú pháp máy chủ
.\.venv\Scripts\python.exe -m compileall -q backend tools run_webgis.py run_gate_advisor.py
```

Phần máy chủ có 542 hàm kiểm thử trong 72 tệp `tests/test_*.py`. Một số bài cần PostgreSQL thử nghiệm qua biến `WEBGIS_TEST_PG_DSN` hoặc gói dữ liệu ngoài Git.

## Giới hạn

> [!WARNING]
> Số liệu trên sông và mạng kênh là **ước tính**. Hãy đo trực tiếp tại điểm lấy nước trước khi sử dụng.

- Quy đổi `g/L ≈ 0,0064 × EC (mS/m)` chỉ để tham khảo, không thay cho số đo độ mặn.
- Hệ thống chưa biết cống đang đóng hay mở. Khi cống đóng, nước bên trong có thể nhạt hơn giá trị ước tính.
- Kết quả ở Quản lý cống chỉ hỗ trợ rà soát. Quyết định vận hành thuộc về đơn vị quản lý.

<p align="center">
  <sub>Nền bản đồ © Esri và cộng đồng GIS. Dữ liệu sông © OpenStreetMap contributors, giấy phép ODbL. Ảnh chụp ngày 24/12/2026 ở chế độ khách.</sub>
</p>
