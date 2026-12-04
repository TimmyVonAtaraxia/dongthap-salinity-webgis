"""10 WebGIS interface screenshots, captured from the running system (local preview server on port 8019 serving frontend/dist and the real private stores;
only the authentication dependency is replaced by a fixed test identity). Screenshots are cropped to the hydrology workspace; no browser chrome, no credentials.
Raw captures live in outputs/thesis/figures/_raw_screens/full_<name>.png (full page, 1900 px wide)."""
import matplotlib.pyplot as plt
from PIL import Image

from common import A4_W, OUT, register, style

RAW = OUT / '_raw_screens'
# (left, top, right, bottom) in page pixels of the hydrology section, measured when the screenshot was taken
CROPS = {'riverbed': (130, 128, 1754, 1251), 'coastal': (130, 128, 1754, 2046), 'tide': (130, 128, 1754, 1900), 'availability': (130, 128, 1754, 2268), 'link': (130, 128, 1754, 1922)}
SRC = ['Hệ thống WebGIS đang chạy cục bộ (frontend/dist, backend FastAPI, kho dữ liệu riêng tư)']
COMMON_LIM = ('Ảnh chụp từ hệ thống thật chạy cục bộ ở chế độ snapshot, tài khoản kiểm tra giả lập (không phải tài khoản thật); '
              'chứa dữ liệu nghiên cứu riêng tư nên chỉ dùng nội bộ hoặc trong báo cáo học thuật có ghi nguồn.')


def _shot(name):
    im = Image.open(RAW / f'full_{name}.png').convert('RGB').crop(CROPS[name])
    style()
    h = A4_W * im.height / im.width
    fig, ax = plt.subplots(figsize=(A4_W, h))
    ax.imshow(im); ax.axis('off'); ax.grid(False); fig.subplots_adjust(0, 0, 1, 1)
    return fig


def _reg(fid, name, priority, title_vi, title_en, desc, findings, kw):
    @register(fid, '10_webgis_interface', title_vi=title_vi, title_en=title_en, sources=SRC, priority=priority, chapter='Chương về giao diện và chức năng hệ thống', keywords=kw, kind='screenshot',
              method='Ảnh chụp màn hình độ phân giải cao của giao diện thật (Playwright, viewport 1900 px), cắt vùng không gian phân tích thủy văn; không có thanh công cụ trình duyệt.',
              meaning=desc, findings=findings, limits=COMMON_LIM, refs=[], inputs=['frontend/src/features/hydro', 'backend/api/hydro.py'], origin='NEW_SCREENSHOT')
    def fn(slide=False, _n=name):
        return _shot(_n)
    fn.__name__ = f'ui_{name}'
    return fn


_reg('FIG-WEBGIS-001', 'riverbed', ['CORE_THESIS'], 'Giao diện Riverbed Profile: cao trình đáy theo bin 1 km, bản đồ liên kết và cảnh báo nhầm nhánh', 'Riverbed Profile interface',
     'Chọn tuyến, nguồn và khoảng chainage; bin chọn trên biểu đồ hiện tọa độ, nguồn, năm khảo sát, đơn vị và datum, đồng thời đánh dấu vị trí trên bản đồ.',
     'Biểu đồ hộp phân vị, cờ nhầm nhánh và mật độ điểm; ghi rõ không phải mặt cắt ngang.', ['Riverbed Profile', 'giao diện'])
_reg('FIG-WEBGIS-002', 'coastal', ['CORE_THESIS'], 'Giao diện Coastal Water Level Explorer: GTSM, FES2022b và quan trắc Hull', 'Coastal Water Level Explorer interface',
     'Chọn điểm GTSM ngoài khơi, năm và khoảng thời gian; hiển thị mực nước tổng, chỉ triều suy ra, nước dâng, FES và Hull (dị thường), kèm số liệu đối chiếu và định nghĩa bốn loại mực nước.',
     'Khoảng thiếu không điền; đồng hồ Hull có hai biến thể và nhãn giả thuyết.', ['Coastal Water Level Explorer', 'giao diện'])
_reg('FIG-WEBGIS-003', 'tide', ['CORE_THESIS'], 'Giao diện Tidal Propagation Explorer (phần đầu): cảnh báo, chuỗi giờ ven biển – nội địa và biên độ M2', 'Tidal Propagation Explorer interface (upper part)',
     'Hiển thị hộp “Điều cần đọc trước”, điều khiển năm/mùa/biến thể đồng hồ, chuỗi mực nước giờ, tỷ lệ biên độ và độ lệch pha có khoảng bootstrap.',
     'Giới hạn khoa học được nêu trước khi hiển thị kết quả; trạm Bình Đại và Bến Trại bị loại.', ['Tidal Propagation Explorer', 'giao diện'])
_reg('FIG-WEBGIS-004', 'availability', ['CORE_THESIS'], 'Giao diện Data Availability Explorer: ma trận độ phủ và khả năng sử dụng theo năm', 'Data Availability Explorer interface',
     'Ma trận có/không có dữ liệu theo năm và đại lượng, chi tiết một năm với khả năng sử dụng cho từng bài toán và EC theo kiểu tổng hợp.',
     'Không cộng các đại lượng khác đơn vị; 2016/2018 giàu thủy văn nhưng thiếu độ mặn theo ngày, 2025–2026 ngược lại.', ['Data Availability Explorer', 'giao diện'])
_reg('FIG-WEBGIS-005', 'link', ['CORE_THESIS', 'DEFENSE'], 'Giao diện liên kết với Salinity Explorer: các lớp dữ liệu của một ngày và một tuyến', 'Salinity link interface',
     'Chọn ngày và tuyến để xem EC theo ngày, neo, miền hỗ trợ, cao trình đáy 2018, triều và lưu lượng; lớp thiếu hiển thị là không có dữ liệu.',
     'Ngày 15/01/2026 có 5/6 lớp có dữ liệu; lưu lượng Hull không có sau 2018.', ['Salinity Explorer', 'giao diện'])
