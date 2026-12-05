"""Add the redesigned (AFTER_REDESIGN) WebGIS interface screenshots to the thesis figure library and mark the five older ones BEFORE_REDESIGN.

The new screenshots come from the running system (frontend/dist, test server, 1536 x 864) saved in outputs/ui_redesign/after/final_*.png.
They are real screenshots: nothing here is a wireframe or concept. Old files are never deleted or overwritten.
Idempotent. Run after build_all.py (which rebuilds the catalog from the registry and would drop these rows), then it re-runs make_index.py.
Usage: python scripts/figures/add_ui_after.py"""
import csv
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIG = ROOT / 'outputs/thesis/figures'
SRC = ROOT / 'outputs/ui_redesign/after'
GROUP = '10_webgis_interface'
OLD = ['FIG-WEBGIS-00%d' % i for i in range(1, 6)]
STATUS = 'NỘI BỘ (Private Data by Default). Ảnh chứa dữ liệu riêng tư của kho nghiên cứu; không commit, không đăng lên Internet khi chưa được chủ dự án duyệt.'
CHAPTER = 'Chương về giao diện và chức năng hệ thống'
# id, file, title_vi, title_en, caption, what it shows (meaning), limits
NEW = [
    ('FIG-WEBGIS-101', 'final_overview.png', 'Giao diện sau redesign: Tổng quan', 'Redesigned interface: Overview',
     'Tổng quan sau redesign: khung ứng dụng một hàng 48 px, thanh bên sáu không gian, bốn chỉ số trạng thái dữ liệu và lối vào các không gian nghiệp vụ.',
     'Dữ liệu là lịch sử đã thu thập, không phải trạng thái thời gian thực.', 'Ảnh chụp 1536 × 864 từ máy chủ thử nghiệm chế độ snapshot, danh tính kiểm thử.'),
    ('FIG-WEBGIS-102', 'final_observations.png', 'Giao diện sau redesign: Quan trắc (không gian bản đồ)', 'Redesigned interface: Observations map workspace',
     'Không gian bản đồ Quan trắc: bản đồ chiếm vùng làm việc, thanh bộ lọc phía trên, lớp bản đồ và chi tiết trạm là ngăn thu gọn, timeline cố định phía dưới.',
     'EC mô phỏng dọc sông là nội suy tuyến tính từng chặng giữa các mốc quan trắc, không phải phép đo tại chỗ.', 'Nhãn trạm chính và vệt sáng hoạt họa có thể chồng nhau ở mức zoom xa.'),
    ('FIG-WEBGIS-103', 'final_forecasts.png', 'Giao diện sau redesign: Dự báo (luồng mặc định)', 'Redesigned interface: Forecast default flow',
     'Màn Dự báo tháng sau redesign: luồng mặc định chọn trạm, tháng rồi chạy; nguồn đầu vào và nhập tay khí tượng nằm trong chế độ nâng cao.',
     'Màn hình hiển thị trạng thái thiếu đầu vào thủy văn thay vì tự điền giá trị.', 'Ảnh không có kết quả dự báo vì máy chủ thử nghiệm thiếu dữ liệu thủy văn tháng đích.'),
    ('FIG-WEBGIS-104', 'final_hydro_link.png', 'Giao diện sau redesign: Liên kết độ mặn (bản đồ và bảng EC trong ngày)', 'Redesigned interface: Salinity link (map and daily EC)',
     'Không gian Liên kết độ mặn: dải chỉ số sáu lớp, bản đồ tuyến sông có điểm neo và bảng EC trong ngày; lớp thiếu dữ liệu chỉ là ô nét đứt.',
     'Phân biệt quan trắc cùng ngày, miền hỗ trợ nội suy, cao trình đáy khảo sát 2018 và lớp không có dữ liệu.', 'Cao trình đáy 2018 không phải quan trắc đồng thời với ngày đang xem.'),
    ('FIG-WEBGIS-105', 'final_hydro_link_profile.png', 'Giao diện sau redesign: hồ sơ cao trình đáy và EC dọc tuyến', 'Redesigned interface: bed profile and EC along the route',
     'Hồ sơ cao trình đáy 2018 trong miền nội suy của ngày, với vạch EC trạm tại đúng khoảng cách dọc sông từ cửa biển; cột cam là đoạn khảo sát có nguy cơ gắn nhầm nhánh.',
     'Đồng bộ theo khoảng cách dọc sông; không nối trung vị thành mặt cắt giả.', 'Chưa có zoom và chọn khoảng bằng kéo trên biểu đồ.'),
    ('FIG-WEBGIS-106', 'final_riverbed.png', 'Giao diện sau redesign: Cao trình đáy sông', 'Redesigned interface: Riverbed profile',
     'Màn Cao trình đáy sông: chọn tuyến và nguồn, tóm tắt độ phủ theo đoạn khảo sát, biểu đồ cao trình, mật độ điểm và bản đồ liên kết.',
     'Thống kê dọc tuyến theo đoạn khảo sát 1 km, không phải mặt cắt ngang; giữ năm khảo sát và datum.', 'Biểu mẫu chọn khoảng chưa gọn ở bề rộng 1536 px.'),
    ('FIG-WEBGIS-107', 'final_coastal.png', 'Giao diện sau redesign: Mực nước ven biển', 'Redesigned interface: Coastal water level',
     'Màn Mực nước ven biển: chọn điểm GTSM, năm, khoảng ngày, quan trắc đối chiếu, bật/tắt từng chuỗi và biểu đồ mực nước, chỉ triều.',
     'Không ghép datum và không dịch chuỗi thời gian.', 'Chưa có preset khoảng thời gian.'),
    ('FIG-WEBGIS-108', 'final_tide.png', 'Giao diện sau redesign: Truyền triều', 'Redesigned interface: Tidal propagation',
     'Màn Truyền triều: mặc định so sánh Vũng Tàu với Mỹ Thuận; bốn nhóm phân tích là tab con; cảnh báo hồi cứu, đồng hồ Hull và độ lệch pha luôn hiện.',
     'Độ lệch pha không phải thời gian vận chuyển muối; đồng hồ Hull UTC+7 là giả thuyết.', 'Chưa có zoom và bật/tắt chuỗi bằng chú giải.'),
    ('FIG-WEBGIS-109', 'final_dataquality.png', 'Giao diện sau redesign: Quản lý dữ liệu, độ phủ', 'Redesigned interface: Data management, coverage',
     'Ma trận độ phủ năm × đại lượng trong không gian Quản lý dữ liệu, cạnh các tab chất lượng và tiếp nhận, ước tính lịch sử.',
     'Mỗi cột có đơn vị đếm riêng; màu chỉ cho biết có hay không có dữ liệu, không so độ lớn giữa các đại lượng.', 'Chưa hiện số mẫu và tỷ lệ thiếu khi chọn ô.'),
    ('FIG-WEBGIS-110', 'final_gates.png', 'Giao diện sau redesign: Hồ sơ cống', 'Redesigned interface: Gate dossier',
     'Màn Hồ sơ cống: thanh bốn bước (chọn công trình, nhập số đo, đánh giá, xem và lưu), danh mục cống có nguồn, phần A ngữ cảnh xu thế và phần B số đo hiện trường.',
     'Công cụ chỉ rà soát điều kiện, không phát lệnh đóng/mở cống; quy tắc DSS không đổi.', 'Thanh bốn bước hiện là lối đi nhanh, chưa kiểm tra từng bước.'),
]


def main():
    now = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
    rows = list(csv.DictReader((FIG / 'figure_catalog.csv').open(encoding='utf-8-sig', newline='')))
    fields = list(rows[0].keys())
    caps = json.loads((FIG / 'captions.json').read_text(encoding='utf-8'))
    rows = [r for r in rows if not r['id'].startswith('FIG-WEBGIS-1')]
    for r in rows:
        if r['id'] in OLD:
            r['origin'] = 'BEFORE_REDESIGN'
            r['title_vi'] = r['title_vi'] if r['title_vi'].startswith('[Trước redesign]') else '[Trước redesign] ' + r['title_vi']
    for fid, name, tvi, ten, cap, meaning, limits in NEW:
        src = SRC / name
        if not src.exists():
            sys.exit('missing screenshot: %s' % src)
        dest = FIG / GROUP / ('%s_after.png' % fid)
        shutil.copyfile(src, dest)
        rows.append({'id': fid, 'group': GROUP, 'title_vi': tvi, 'title_en': ten, 'priority': 'CORE_THESIS', 'chapter': CHAPTER, 'keywords': 'giao diện|redesign|WebGIS',
                     'sources': 'Hệ thống WebGIS đang chạy cục bộ (frontend/dist), máy chủ thử nghiệm snapshot, danh tính kiểm thử', 'inputs': 'outputs/ui_redesign/after/' + name,
                     'script': 'scripts/figures/add_ui_after.py', 'research_version': 'V2/V4/V5 không đổi; giao diện redesign 02-03/12/2026', 'publication_status': STATUS,
                     'png': '%s/%s_after.png' % (GROUP, fid), 'pdf': '', 'svg': '', 'slide_png': '%s/%s_after.png' % (GROUP, fid), 'generated_at_utc': now,
                     'origin': 'AFTER_REDESIGN', 'kind': 'screenshot'})
        caps[fid] = {'caption_vi': cap + ' Nhãn: AFTER_REDESIGN, VERIFIED_IMPLEMENTATION (ảnh hệ thống thật đang chạy, không phải wireframe).', 'method': 'Chụp màn hình bằng trình duyệt tự động, viewport 1536 × 864.',
                     'meaning': meaning, 'findings': '', 'limits': limits + ' Độ phân giải 1536 × 864 (chưa xuất tỷ lệ 2×).', 'refs': [], 'latex': ''}
    for fid in OLD:
        c = caps.get(fid)
        if c and not c.get('caption_vi', '').startswith('[BEFORE_REDESIGN]'):
            c['caption_vi'] = '[BEFORE_REDESIGN] Giao diện trước redesign, giữ làm bằng chứng lịch sử. ' + c.get('caption_vi', '')
    with (FIG / 'figure_catalog.csv').open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    (FIG / 'captions.json').write_text(json.dumps(caps, ensure_ascii=False, indent=1), encoding='utf-8')
    subprocess.run([sys.executable, str(ROOT / 'scripts/figures/make_index.py')], check=True)


if __name__ == '__main__':
    main()
