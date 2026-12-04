"""09 System architecture diagrams (conceptual; facts taken from CLAUDE.md, the code layout and the 02/12/2026 design). These are drawings, not data."""
import textwrap

import matplotlib.pyplot as plt
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch

from common import A4_W, C, figure, register

TXT = '#14333d'


def box(ax, x, y, w, h, text, fc='#eef4f6', ec='#7aa0ad', fs=7, bold=False, ls='-'):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle='round,pad=0.01,rounding_size=0.012', fc=fc, ec=ec, lw=1, ls=ls))
    width_in = ax.figure.get_figwidth() * ax.get_position().width
    per_line = max(int(w * width_in * 72 / (fs * 0.62)), 8)
    wrapped = chr(10).join(chr(10).join(textwrap.wrap(part, per_line)) if part else '' for part in text.split(chr(10)))
    ax.text(x + w / 2, y + h / 2, wrapped, ha='center', va='center', fontsize=fs, color=TXT, fontweight='bold' if bold else 'normal')


def arrow(ax, x1, y1, x2, y2, label=None, ls='-', color='#355c6b'):
    ax.add_patch(FancyArrowPatch((x1, y1), (x2, y2), arrowstyle='-|>', mutation_scale=9, lw=1, color=color, ls=ls))
    if label:
        ax.text((x1 + x2) / 2, (y1 + y2) / 2 + 0.012, label, ha='center', fontsize=6, color='#4b6a76')


def canvas(w=A4_W, h=4.0):
    fig, ax = figure(w, h)
    ax.set_xlim(0, 1); ax.set_ylim(0, 1); ax.axis('off'); ax.grid(False)
    return fig, ax


@register('FIG-ARCH-001', '09_system_architecture', title_vi='Kiến trúc tổng thể WebGIS xâm nhập mặn Đồng Tháp', title_en='Overall architecture of the Dong Thap salinity WebGIS', sources=['Mã nguồn và tài liệu dự án (CLAUDE.md, README)'],
          priority=['CORE_THESIS'], chapter='Chương về thiết kế hệ thống', keywords=['kiến trúc', 'FastAPI', 'PostGIS', 'OpenLayers'], kind='diagram',
          method='Sơ đồ khái niệm vẽ tay bằng mã; các khối tương ứng thư mục thật: data/, backend/api, backend/services, frontend/src/features, PostgreSQL/PostGIS (dongthap_gis), kho dữ liệu riêng tư và các tác vụ thu thập theo lịch.',
          meaning='Cho thấy dòng đi từ nguồn dữ liệu đến người dùng và nơi áp dụng phân quyền.', findings='Phân hệ thủy văn nghiên cứu (/api/v1/hydro) đọc kho riêng tư phía máy chủ, kiểm checksum và chỉ phục vụ qua API có phân quyền.',
          limits='Sơ đồ khái niệm, không liệt kê mọi router và bảng; trạng thái Git/triển khai có thể khác tại thời điểm đọc.', refs=[], inputs=['CLAUDE.md', 'backend/main.py'], origin='NEW_DIAGRAM')
def arch_001(slide=False):
    fig, ax = canvas(A4_W if not slide else 11, 4.4 if not slide else 5.4)
    cols = [(0.01, 'Nguồn dữ liệu', ['MRC (EC, lưu lượng, mực nước)', 'Bản tin Tiền Giang / ODM', 'ERA5, CMEMS, FES2022b', 'GTSM (Copernicus CDS)', 'Hull, PANGAEA, Zenodo']),
            (0.215, 'Thu thập & lưu trữ', ['Tác vụ theo lịch (V2, V4, V5)', 'data/raw, data/derived (đóng băng)', 'data/live (snapshot mùa 2026–27)', 'Kho riêng tư: GTSM, Hull, bảng kết quả']),
            (0.42, 'Cơ sở dữ liệu', ['PostgreSQL/PostGIS dongthap_gis', 'Schema public (quan trắc)', 'Schema dss_reference (nháp, phiếu)', 'Kiểm checksum manifest (kho riêng tư)']),
            (0.625, 'Backend FastAPI', ['/workspace, /multivariate, /daily', '/forecast-issues, /field-measurements', '/hydro (mới): đáy sông, mực nước ven biển, truyền triều, độ phủ, liên kết', 'require_role: FIELD_STAFF, INSPECTOR']),
            (0.83, 'Frontend (Vite, OpenLayers)', ['Tổng quan', 'Quan trắc, Dự báo EC', 'Thủy văn · Triều (5 phân hệ)', 'Chất lượng dữ liệu, Hồ sơ cống'])]
    for x, title, items in cols:
        ax.text(x + 0.085, 0.965, chr(10).join(textwrap.wrap(title, 16)), ha='center', va='top', fontsize=6.8, fontweight='bold', color=TXT)
        for i, t in enumerate(items):
            fc = '#fff4e5' if 'Kho riêng tư' in t or '(mới)' in t or 'checksum' in t else '#eef4f6'
            box(ax, x, 0.76 - i * 0.155, 0.17, 0.14, t, fc=fc, fs=5.2)
    for x in (0.185, 0.39, 0.595, 0.80):
        arrow(ax, x, 0.5, x + 0.03, 0.5)
    ax.text(0.5, 0.0, 'Nền cam: phần dữ liệu nghiên cứu riêng tư và phân hệ thủy văn. Dữ liệu thật không được nhúng vào frontend công khai (dist), HTML hay JSON tĩnh.', ha='center', fontsize=6.6, color='#9a3412')
    return fig


@register('FIG-ARCH-002', '09_system_architecture', title_vi='Phân biệt dữ liệu quan trắc, dự báo, nội suy và nghiên cứu hồi cứu trên giao diện', title_en='Separating observed, forecast, interpolated and retrospective research data in the interface', sources=['Mã nguồn và tài liệu dự án'],
          priority=['CORE_THESIS'], chapter='Chương về thiết kế hệ thống', keywords=['phân biệt dữ liệu', 'nhãn', 'quan trắc', 'dự báo', 'nội suy'], kind='diagram',
          method='Sơ đồ khái niệm bốn loại dữ liệu và nhãn/quy tắc hiển thị tương ứng trong WebGIS (chú giải màu, huy hiệu, ghi chú giới hạn).', meaning='Cho thấy mỗi loại dữ liệu có nhãn riêng và giới hạn diễn giải riêng, tránh nhầm quan trắc với mô hình.',
          findings='Quan trắc (xanh lục), mô hình (xanh dương), nội suy/quy đổi (vàng), nghiên cứu hồi cứu (cam) dùng một bảng màu nhất quán.', limits='Khái niệm; chi tiết nhãn nằm ở từng màn hình.', refs=[], inputs=['frontend/src/styles/hydro.css'], origin='NEW_DIAGRAM')
def arch_002(slide=False):
    fig, ax = canvas(A4_W if not slide else 11, 3.4 if not slide else 4.6)
    kinds = [('Quan trắc', C['observed'], ['EC/độ mặn MRC, bản tin, ODM', 'Mực nước, lưu lượng Hull (datum, múi giờ chưa xác minh)', 'Nhãn: nguồn, ngày lấy mẫu, kiểu tổng hợp']),
             ('Mô hình / tái phân tích', C['model'], ['GTSM, FES2022b (không phải quan trắc hay dự báo)', 'ERA5 sau sự kiện', 'Nhãn: điểm lưới, mốc thời gian UTC']),
             ('Nội suy / quy đổi', C['converted'], ['Nội suy tuyến tính dọc sông giữa hai neo', 'g/L ≈ 0,0064 × EC', 'Nhãn: miền hỗ trợ, giới hạn 20 km, không ngoại suy']),
             ('Dự báo / hồi cứu nghiên cứu', '#D55E00', ['Dự báo EC tháng, ngày (V2; V4, V5 chạy bóng)', 'Truyền triều 2016/2018 (hồi cứu)', 'Nhãn: không phải dự báo vận hành, R² không phải độ chính xác'])]
    for i, (title, col, items) in enumerate(kinds):
        x = 0.01 + i * 0.25
        ax.add_patch(plt.Rectangle((x, 0.86), 0.23, 0.08, fc=col, ec='none')); ax.text(x + .115, .90, title, ha='center', va='center', fontsize=7.2, color='white', fontweight='bold')
        for j, t in enumerate(items):
            box(ax, x, 0.66 - j * 0.22, 0.23, 0.19, t, fc='white', ec=col, fs=5.8)
    return fig


@register('FIG-ARCH-003', '09_system_architecture', title_vi='Luồng dữ liệu của phân hệ thủy văn nghiên cứu từ kho riêng tư đến giao diện', title_en='Data flow of the private hydrology research subsystem', sources=['Thiết kế phân hệ thủy văn 02/12/2026'],
          priority=['CORE_THESIS', 'DEFENSE'], chapter='Chương về thiết kế hệ thống', keywords=['kho riêng tư', 'checksum', 'phân quyền', '/hydro'], kind='diagram',
          method='Sơ đồ khái niệm: kho riêng tư (GTSM, Hull, PANGAEA, bảng kết quả) → kiểm sha256 theo manifest → dịch vụ backend → router /api/v1/hydro có require_role → năm phân hệ giao diện; trạng thái 503 khi thiếu kho hoặc sai checksum.',
          meaning='Mô tả cách bảo đảm dữ liệu riêng tư không rời máy chủ và không có dữ liệu giả khi thiếu kho.', findings='Không có dữ liệu thật trong dist, HTML hay JSON tĩnh; mọi endpoint (kể cả xuất CSV) yêu cầu đăng nhập vai trò nhân viên.', limits='Khái niệm; hiện chạy cục bộ.', refs=[], inputs=['backend/api/hydro.py', 'backend/services/hydro_private.py'], origin='NEW_DIAGRAM')
def arch_003(slide=False):
    fig, ax = canvas(A4_W if not slide else 11, 3.2 if not slide else 4.4)
    box(ax, .01, .55, .17, .3, 'Kho riêng tư\n(git-ignored)\nGTSM · Hull · PANGAEA\nbảng kết quả dẫn xuất', fc='#fff4e5', ec='#c2410c', fs=6)
    box(ax, .23, .55, .16, .3, 'Kiểm sha256\ntheo manifest\n(sai → 503)', fc='#eef4f6', fs=6.4)
    box(ax, .44, .55, .17, .3, 'Dịch vụ backend\nhydro_private, coastal,\npropagation, availability,\nlink', fc='#eef4f6', fs=6)
    box(ax, .66, .55, .15, .3, 'Router /api/v1/hydro\nrequire_role\nCache-Control: no-store', fc='#e8f3ea', ec='#2f855a', fs=6.2)
    box(ax, .86, .55, .13, .3, 'Giao diện\nThủy văn · Triều\n5 phân hệ', fc='#eef4f6', fs=6.4)
    for x in (.18, .39, .61, .81):
        arrow(ax, x, .7, x + .05, .7)
    box(ax, .44, .1, .17, .25, 'Dịch vụ salinity hiện hành\n(simulation_daily_frame)\nchỉ đọc; DSS không đổi', fc='#f4f0ff', ec='#8B5CF6', fs=5.8)
    arrow(ax, .525, .35, .525, .55, 'gọi', ls='--', color='#8B5CF6')
    ax.text(.5, .02, 'Không có tập dữ liệu thật nào được nhúng trong frontend/dist, HTML hoặc JSON tĩnh. Thiếu kho hoặc sai checksum thì API trả 503 và không có dữ liệu thay thế.', ha='center', fontsize=6.4, color='#9a3412')
    return fig


@register('FIG-ARCH-004', '09_system_architecture', title_vi='Logic nội suy EC dọc mạng sông: neo, chainage và miền hỗ trợ', title_en='Along-network EC interpolation logic: anchors, chainage and support domain', sources=['Cấu hình spatial_daily_strict.json', 'mã backend/domain/daily_anchors.py'],
          priority=['CORE_THESIS'], chapter='Chương về nội suy dọc sông', keywords=['nội suy', 'neo', 'chainage', 'miền hỗ trợ', '20 km'], kind='diagram',
          method='Sơ đồ khái niệm một tuyến: các neo có EC tại chainage từ cửa biển; nội suy tuyến tính giữa hai neo kề nhau cách không quá giới hạn kỹ thuật 20 km (chưa hiệu chuẩn); ngoài miền neo và giữa hai neo quá xa không có giá trị. Số liệu minh họa là giả định, không phải dữ liệu.',
          meaning='Giải thích vì sao có đoạn sông không có giá trị nội suy.', findings='Chỉ đoạn giữa hai neo hợp lệ mới có giá trị; không ngoại suy ra ngoài miền neo.', limits='Hình minh họa khái niệm với giá trị giả định (nêu rõ trên hình); phương pháp tuyến tính là mặc định tạm thời sau B1.', refs=[], inputs=['config/spatial_daily_strict.json'], origin='NEW_DIAGRAM')
def arch_004(slide=False):
    fig, ax = figure(A4_W if not slide else 11, 2.8 if not slide else 4.2)
    ax.axhline(0, color=C['grey'], lw=3, zorder=1)
    anchors = [(8, 'Neo A', 900), (22, 'Neo B', 500), (60, 'Neo C', 120)]
    for km, nm, v in anchors:
        ax.plot(km, 0, 'o', color='#b91c1c', ms=8, zorder=3); ax.text(km, .25, f'{nm}\n(EC minh họa {v})', ha='center', fontsize=6.5)
    ax.plot([8, 22], [0, 0], color=C['converted'], lw=6, zorder=2, solid_capstyle='butt'); ax.text(15, -.62, 'Có giá trị nội suy\n(khoảng cách 14 km ≤ 20 km)', ha='center', fontsize=6.5)
    ax.plot([22, 60], [0, 0], color='#cfd6dc', lw=6, zorder=2, ls=(0, (2, 2)), solid_capstyle='butt'); ax.text(41, -.42, 'Không có giá trị\n(hai neo cách 38 km > 20 km)', ha='center', fontsize=6.5)
    ax.text(0.5, -.2, 'ngoài\nmiền\nneo', ha='left', va='top', fontsize=5.8); ax.text(75, -.42, 'Ngoài miền neo:\nkhông ngoại suy', ha='center', fontsize=6.3)
    ax.set_xlim(0, 85); ax.set_ylim(-.8, .8); ax.set_yticks([]); ax.set_xlabel('Chainage từ cửa biển (km) — vị trí và EC là giá trị giả định để minh họa'); ax.grid(False)
    ax.spines['left'].set_visible(False)
    fig.tight_layout()
    return fig


@register('FIG-ARCH-005', '09_system_architecture', title_vi='Quy trình rà soát điều kiện xem xét lấy nước tại cống (không phát lệnh)', title_en='Gate intake screening workflow (no operational command)', sources=['CLAUDE.md mục 3, hồ sơ cống'],
          priority=['SUPPORTING'], chapter='Chương về hỗ trợ quyết định', keywords=['hồ sơ cống', 'DSS', 'rà soát'], kind='diagram',
          method='Sơ đồ khái niệm hai phần của hồ sơ cống: phần A bối cảnh xu thế từ dự báo; phần B cần EC và mực nước đo thực tế hai phía cống, thời điểm, nguồn và tình trạng cơ khí; kết quả là rà soát điều kiện.',
          meaning='Làm rõ ranh giới: công cụ rà soát, không phát lệnh đóng/mở cống.', findings='Dự báo chỉ là bối cảnh xu thế; quyết định cần số đo hiện trường.', limits='Khái niệm; không thay đổi cơ chế DSS hiện hành.', refs=[], inputs=['CLAUDE.md'], origin='NEW_DIAGRAM')
def arch_005(slide=False):
    fig, ax = canvas(A4_W if not slide else 11, 3.0 if not slide else 4.2)
    box(ax, .02, .62, .22, .28, 'Phần A\nBối cảnh xu thế\n(dự báo EC tháng/ngày,\nnội suy theo tuyến)', fc='#eef4f6', fs=6.4)
    box(ax, .02, .18, .22, .32, 'Phần B\nĐo thực tế hai phía cống:\nEC, mực nước, thời điểm,\nnguồn, tình trạng cơ khí', fc='#e8f3ea', ec='#2f855a', fs=6.2)
    box(ax, .36, .38, .22, .3, 'Rà soát điều kiện\nxem xét lấy nước\n(quy tắc ngưỡng EC)', fc='white', fs=6.6, bold=True)
    box(ax, .70, .38, .27, .3, 'Kết quả hiển thị:\nđủ / thiếu điều kiện, lý do\nKHÔNG phát lệnh đóng/mở', fc='#fff4e5', ec='#c2410c', fs=6.4)
    arrow(ax, .24, .76, .36, .58); arrow(ax, .24, .34, .36, .48); arrow(ax, .58, .53, .70, .53)
    return fig
