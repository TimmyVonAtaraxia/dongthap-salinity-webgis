"""01 Study area and 02 data inventory / 03 data quality figures."""
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

import data as D
from common import A4_W, C, ROOT, RESULTS, figure, panel_labels, register, results, scale_north, verified

SRC_LOC = ['station_location_v5 (chủ dự án duyệt 01/12/2026)', 'GRIT routes_v1']


@register('FIG-AREA-001', '01_study_area', title_vi='Khu vực nghiên cứu: mạng sông, hai tuyến, điểm GTSM, điểm FES2022b và phạm vi khảo sát đáy', title_en='Study area: river network, routes, GTSM and FES2022b points and bathymetry extents',
          sources=['GRIT (Wang et al.)', 'GTSM v3 (Copernicus C3S)', 'FES2022b (AVISO)', 'Hull / PANGAEA (phạm vi khảo sát)'], priority=['CORE_THESIS', 'DEFENSE'], chapter='Chương mở đầu / khu vực nghiên cứu',
          keywords=['khu vực nghiên cứu', 'Cửa Tiểu', 'Cửa Đại', 'GTSM', 'FES'], method='Mạng sông GRIT (nền), hai tuyến routes_v1, 14 điểm GTSM (hai điểm đại diện tô vàng), ba điểm lưới FES2022b và khung phạm vi khảo sát Hull và PANGAEA. Hệ WGS84 (EPSG:4326), vẽ phẳng kinh–vĩ độ; thước tỷ lệ theo xích đạo tương đương ở vĩ độ 10,3°.',
          meaning='Định vị các lớp dữ liệu thủy triều và đáy sông so với hai cửa Cửa Tiểu và Cửa Đại.', findings='Các điểm GTSM nằm 16–19 km ngoài khơi hai cửa; khảo sát Hull phủ cả Tiền và Hậu, PANGAEA chỉ đoạn Sa Đéc – Vĩnh Long.',
          limits='Điểm GTSM và FES là điểm lưới mô hình, không phải trạm; không có ảnh nền (chỉ mạng GRIT) nên không biểu diễn đường bờ chính xác.', refs=['Wang et al., GRIT'], inputs=['routes_v1', 'gtsm_reanalysis_v3_mouths_20261202', 'fes2022b_mouths_20261129'])
def area_001(slide=False):
    fig, ax = figure(A4_W if not slide else 10, 4.6 if not slide else 5.6)
    for f in D.network_lines():
        c = np.array(f['geometry']['coordinates']); ax.plot(c[:, 0], c[:, 1], color='#c8d1d6', lw=.5, zorder=1)
    cols = {'CUA_TIEU': '#0b4f6c', 'CUA_DAI': '#E69F00'}
    for rid, f in D.routes().items():
        c = np.array(f['geometry']['coordinates']); ax.plot(c[:, 0], c[:, 1], color=cols[rid], lw=1.8, zorder=3, label='Tuyến Cửa Tiểu – Mỹ Thuận' if rid == 'CUA_TIEU' else 'Tuyến Cửa Đại – Mỹ Thuận')
    p = D.gtsm_points()
    rep = p.station.isin(['16651', '16652']); ax.scatter(p.lon[~rep], p.lat[~rep], s=14, marker='s', color='white', edgecolor=C['model'], lw=.9, zorder=4, label='Điểm GTSM khác')
    ax.scatter(p.lon[rep], p.lat[rep], s=26, marker='s', color='#fde68a', edgecolor=C['model'], lw=1.1, zorder=5, label='GTSM 16651, 16652 (đại diện ngoài khơi)')
    for r in p[rep].itertuples(): ax.annotate(r.station, (r.lon, r.lat), xytext=(4, 4), textcoords='offset points', fontsize=6.5)
    fes = pd.read_csv(verified('fes2022b_mouths_20261129', 'hourly_tide.csv', base=ROOT / 'data/external'), usecols=['station_id', 'grid_lon', 'grid_lat'], encoding='utf-8-sig').drop_duplicates()
    ax.scatter(fes.grid_lon, fes.grid_lat, s=30, marker='^', color=C['fes'], zorder=5, label='Điểm lưới FES2022b')
    for (nm, (x0, x1, y0, y1), col, ls) in (('Hull 2018', (105.0967, 106.7498, 9.5063, 10.835), C['model'], '-'), ('PANGAEA 2018', (105.7634, 105.9399, 10.2718, 10.3105), '#c2410c', '--')):
        ax.add_patch(plt.Rectangle((x0, y0), x1 - x0, y1 - y0, fill=False, ec=col, lw=1, ls=ls, zorder=2, label=f'Khung khảo sát đáy {nm}'))
    ax.set_xlim(104.95, 107.5); ax.set_ylim(9.3, 11.0); ax.set_xlabel('Kinh độ (°E, WGS84)'); ax.set_ylabel('Vĩ độ (°N, WGS84)'); ax.grid(False)
    ax.legend(frameon=True, framealpha=.92, loc='upper right', fontsize=6.2); scale_north(ax, 105.05, 9.38, km=50)
    return fig


@register('FIG-AREA-002', '01_study_area', title_vi='Chất lượng tọa độ của các vị trí trạm trong bộ tọa độ v5', title_en='Coordinate quality of station locations in the v5 location set',
          sources=SRC_LOC, priority=['CORE_THESIS'], chapter='Chương về dữ liệu không gian', keywords=['tọa độ', 'VERIFIED', 'APPROXIMATE', 'neo'],
          method='Đếm các vị trí trong station_location_v5.csv (103 dòng) theo coordinate_quality (trái) và theo loại điểm (phải); neo nội suy chỉ tính khi anchor_eligibility khác NONE.',
          meaning='Cho thấy số vị trí đạt VERIFIED rất nhỏ, vì vậy tập neo nghiêm ngặt rỗng và lớp nghiên cứu phải dùng thêm tọa độ gần đúng.', findings='5 vị trí VERIFIED, 8 APPROXIMATE; 47 chờ xét; 10 vị trí đủ điều kiện làm neo nghiên cứu nếu được duyệt, 93 chưa.',
          limits='Tọa độ MRC lấy từ cổng thông tin, không có biên bản khảo sát; chất lượng ghi theo quyết định 01/12/2026.', refs=[], inputs=['station_location_v5_20261201'])
def area_002(slide=False):
    s = pd.read_csv(ROOT / 'data/metadata/stations/station_location_v5_20261201/station_location_v5.csv')
    fig, axes = figure(A4_W if not slide else 11, 2.8 if not slide else 4.4, ncols=3)
    order = ['VERIFIED', 'APPROXIMATE', 'PENDING', 'UNKNOWN', 'REJECTED']; cq = s.coordinate_quality.value_counts().reindex(order).fillna(0)
    axes[0].barh(range(len(cq)), cq.values, color=[C['observed'], C['converted'], '#9aa5b1', '#9aa5b1', '#c2410c']); axes[0].set_yticks(range(len(cq))); axes[0].set_yticklabels(cq.index); axes[0].invert_yaxis(); axes[0].set_xlabel('Số vị trí')
    for i, v in enumerate(cq.values): axes[0].text(v + 1, i, f'{int(v)}', va='center', fontsize=7)
    lk = s.location_kind.value_counts(); axes[1].barh(range(len(lk)), lk.values, color=C['model']); axes[1].set_yticks(range(len(lk))); axes[1].set_yticklabels(lk.index, fontsize=6.3); axes[1].invert_yaxis(); axes[1].set_xlabel('Số vị trí')
    ae = s.anchor_eligibility.value_counts(); axes[2].bar(range(len(ae)), ae.values, color=['#9aa5b1', C['converted']][:len(ae)]); axes[2].set_xticks(range(len(ae))); axes[2].set_xticklabels(['Chưa đủ điều kiện\n(NONE)' if k == 'NONE' else 'RESEARCH nếu\nđược duyệt' for k in ae.index], fontsize=6.5); axes[2].set_ylabel('Số vị trí')
    for i, v in enumerate(ae.values): axes[2].text(i, v + 1, str(int(v)), ha='center', fontsize=7)
    panel_labels(axes, x=-0.2); fig.tight_layout()
    return fig


# ---- data inventory ---------------------------------------------------------------------------------------

@register('FIG-DATA-001', '02_data_inventory', title_vi='Ma trận độ phủ dữ liệu theo năm và đại lượng (có hay không có dữ liệu)', title_en='Data availability matrix by year and quantity (presence only)',
          sources=['MRC', 'bản tin Tiền Giang / ODM', 'Hull', 'GTSM v3', 'FES2022b', 'UHSLC', 'Hull/PANGAEA bathymetry'], priority=['CORE_THESIS', 'DEFENSE'], chapter='Chương về dữ liệu',
          keywords=['độ phủ', 'ma trận', 'đồng thời'], method='Từ bảng simultaneity_matrix_by_year.csv: mỗi ô có/không có dữ liệu cho một đại lượng trong một năm; màu theo loại (quan trắc, mô hình, khảo sát một lần). Không cộng các đại lượng khác đơn vị và không mã hóa độ lớn.',
          meaning='Cho thấy năm 2016 và 2018 giàu thủy văn nhưng thiếu độ mặn theo ngày, trong khi 2025–2026 có độ mặn bản tin nhưng thiếu lưu lượng, mực nước Hull và GTSM.', findings='EC theo ngày chỉ từ 2021; lưu lượng/mực nước Hull đến 2018; GTSM 2016, 2018, 2021–2024; không có chuỗi EC theo giờ ở năm nào.',
          limits='Số liệu từ các nguồn khác đơn vị đếm; không có nghĩa đồng thời theo giờ. Ma trận phản ánh dữ liệu đã thu thập, không phải mọi dữ liệu tồn tại.', refs=[], inputs=['hydro_explorer_results_20261202 (simultaneity_matrix_by_year.csv)'])
def data_001(slide=False):
    m = results('simultaneity_matrix_by_year.csv'); m = m[m.year >= 2005].sort_values('year')
    cols = [('EC_MRC_monthly_rows(MY_THO,TAN_CHAU,MY_THUAN)', 'EC MRC (mẫu tháng)', 'obs'), ('EC_dense_daily_rows(bulletins,ODM)', 'EC/độ mặn theo ngày', 'obs'), ('HullQ_unique_hours_all_stations', 'Lưu lượng Hull', 'obs'),
            ('HullWL_hours_all_stations', 'Mực nước Hull', 'obs'), ('UHSLC_VungTau_hours', 'UHSLC Vũng Tàu', 'obs'), ('FES2022b_hours(2 mouths proxies)', 'FES2022b (mô hình)', 'model'),
            ('GTSM_v3_point_hours(14 pts x 2 vars)', 'GTSM v3 (mô hình)', 'model'), ('Bathymetry_Hull_2018_single_beam', 'Đáy Hull 2018', 'surv'), ('Bathymetry_PANGAEA_2018_multibeam(EGM2008)', 'Đáy PANGAEA 2018', 'surv')]
    colour = {'obs': C['observed'], 'model': C['model'], 'surv': C['converted']}
    fig, ax = figure(A4_W if not slide else 11, 3.6 if not slide else 5.2)
    for j, (k, lab, kind) in enumerate(cols):
        for i, v in enumerate(m[k].fillna(0)):
            ax.add_patch(plt.Rectangle((j, i), .94, .94, fc=colour[kind] if v > 0 else '#f1f3f5', ec='white', lw=.6))
    ax.set_xlim(0, len(cols)); ax.set_ylim(0, len(m)); ax.invert_yaxis(); ax.set_xticks(np.arange(len(cols)) + .47); ax.set_xticklabels([c[1] for c in cols], rotation=40, ha='right', fontsize=6.6)
    ax.set_yticks(np.arange(len(m)) + .47); ax.set_yticklabels(m.year.astype(int), fontsize=6.3); ax.grid(False); ax.spines[:].set_visible(False); ax.xaxis.tick_top(); ax.tick_params(axis='x', labeltop=True, labelbottom=False, rotation=0)
    plt.setp(ax.get_xticklabels(), rotation=40, ha='left')
    h = [plt.Rectangle((0, 0), 1, 1, fc=colour[k]) for k in ('obs', 'model', 'surv')] + [plt.Rectangle((0, 0), 1, 1, fc='#f1f3f5')]
    ax.legend(h, ['Quan trắc', 'Mô hình (không phải quan trắc)', 'Khảo sát một lần', 'Không có dữ liệu'], frameon=False, loc='upper center', bbox_to_anchor=(.5, -.02), ncol=4, fontsize=6.8)
    fig.tight_layout()
    return fig


@register('FIG-DATA-002', '02_data_inventory', title_vi='Số dòng EC/độ mặn hợp nhất theo năm và kiểu tổng hợp', title_en='Unified EC/salinity rows by year and aggregation type', sources=['bộ EC hợp nhất ec_unified_20261129 (MRC, bản tin Tiền Giang, ODM, ...)'],
          priority=['CORE_THESIS'], chapter='Chương về dữ liệu', keywords=['EC', 'kiểu tổng hợp', 'số dòng'], method='Đếm dòng của ec_unified.csv (13.769 dòng quan trắc) theo năm và cột aggregation. Số dòng không phải số mẫu độc lập; các kiểu tổng hợp khác nhau không đồng nghĩa.',
          meaning='Minh họa độ lệch giữa giai đoạn dài ít dữ liệu (mẫu tháng 1985–2020) và giai đoạn gần đây dày (2021–2026).', findings='Trước 2021 chỉ 24–36 dòng mỗi năm; 2024–2026 có 2.417 đến 5.092 dòng mỗi năm, chủ yếu đỉnh triều sáng/chiều và giá trị lúc 7 giờ.',
          limits='Không phải số mẫu huấn luyện; nguồn và kiểu tổng hợp khác nhau, có thể trùng nội dung giữa lần đăng lại (đã xử lý trong bộ hợp nhất).', refs=[], inputs=['data/derived/ec_unified_20261129/ec_unified.csv (đóng băng)'])
def data_002(slide=False):
    d = pd.read_csv(ROOT / 'data/derived/ec_unified_20261129/ec_unified.csv', usecols=['observation_date', 'aggregation']); d['year'] = d.observation_date.str[:4].astype(int)
    pv = d.groupby(['year', 'aggregation']).size().unstack(fill_value=0)
    names = {'sample': 'Mẫu tháng/lẻ', 'period_max': 'Max kỳ', 'at_07h': 'Giá trị lúc 07 giờ', 'max_to_morning': 'Max đến sáng', 'tidal_peak_am': 'Đỉnh triều sáng', 'tidal_peak_pm': 'Đỉnh triều chiều'}
    pal = ['#9aa5b1', '#CC79A7', '#56B4E9', '#009E73', '#E69F00', '#D55E00']
    fig, axes = figure(A4_W if not slide else 11, 3.0 if not slide else 4.6, ncols=2, gridspec_kw={'width_ratios': [3, 1.6]})
    bottom = np.zeros(len(pv))
    for i, c in enumerate(names):
        if c in pv: axes[0].bar(pv.index, pv[c], bottom=bottom, color=pal[i], label=names[c], width=.85); bottom += pv[c].to_numpy()
    axes[0].set_ylabel('Số dòng'); axes[0].legend(frameon=False, fontsize=6.3, ncol=2); axes[0].set_xlabel('Năm')
    z = pv.loc[2021:]; bottom = np.zeros(len(z))
    for i, c in enumerate(names):
        if c in z: axes[1].bar(z.index, z[c], bottom=bottom, color=pal[i], width=.85); bottom += z[c].to_numpy()
    axes[1].set_xlabel('Năm (phóng to 2021–2026)'); axes[1].set_xticks(z.index)
    panel_labels(axes); fig.tight_layout()
    return fig


@register('FIG-DATA-003', '02_data_inventory', title_vi='Độ phủ quan trắc EC theo trạm và năm (số ngày có số liệu)', title_en='EC observation coverage by station and year (days with data)', sources=['bộ EC hợp nhất ec_unified_20261129'],
          priority=['SUPPORTING', 'APPENDIX'], chapter='Phụ lục về dữ liệu', keywords=['heatmap', 'trạm', 'năm', 'số ngày'], method='Số ngày khác nhau có ít nhất một dòng EC, theo trạm và năm, cho 30 trạm có nhiều ngày nhất. Màu thang tuyến tính 0–365; ô trắng là không có số liệu.',
          meaning='Hiển thị sự phân mảnh của quan trắc: trạm nào có dữ liệu trong năm nào.', findings='Chỉ ba trạm MRC có chuỗi nhiều năm (mẫu thưa); các trạm bản tin chỉ có từ 2024–2026.', limits='Số ngày có dòng EC, không bảo đảm đủ hai đỉnh triều; kiểu tổng hợp khác nhau; tên trạm là mã trong bộ hợp nhất.', refs=[], inputs=['data/derived/ec_unified_20261129/ec_unified.csv'])
def data_003(slide=False):
    d = pd.read_csv(ROOT / 'data/derived/ec_unified_20261129/ec_unified.csv', usecols=['station', 'observation_date']); d['year'] = d.observation_date.str[:4].astype(int)
    g = d.groupby(['station', 'year']).observation_date.nunique().unstack(fill_value=0)
    top = g.sum(axis=1).sort_values(ascending=False).head(30).index; g = g.loc[top, [y for y in g.columns if y >= 2015]]
    fig, ax = figure(A4_W if not slide else 11, 6.2 if not slide else 6.0)
    im = ax.imshow(np.where(g.values > 0, g.values, np.nan), aspect='auto', cmap='YlGnBu', vmin=0, vmax=365); ax.set_xticks(range(g.shape[1])); ax.set_xticklabels(g.columns, fontsize=6.5); ax.set_yticks(range(len(g))); ax.set_yticklabels([s[:34] for s in g.index], fontsize=5.8); ax.grid(False)
    fig.colorbar(im, ax=ax, shrink=.7, label='Số ngày có số liệu'); ax.set_xlabel('Năm'); fig.tight_layout()
    return fig


@register('FIG-QUAL-001', '03_data_quality', title_vi='Dòng quan trắc giữ lại, bản trùng và dòng bị từ chối trong bộ EC hợp nhất', title_en='Retained, duplicate and rejected rows in the unified EC set', sources=['bộ EC hợp nhất ec_unified_20261129'],
          priority=['SUPPORTING'], chapter='Chương về chất lượng dữ liệu', keywords=['trùng lặp', 'từ chối', 'hợp nhất'], method='Số dòng trong ec_unified.csv, duplicates.csv và rejected.csv (cùng thư mục đóng băng). duplicates.csv và rejected.csv không phải quan trắc.',
          meaning='Cho thấy quy mô xử lý trùng lặp khi hợp nhất các nguồn.', findings='13.769 dòng giữ lại, 5.994 dòng trùng và 159 dòng bị từ chối.', limits='Không nêu lý do từ chối theo từng dòng (xem rejected.csv); tỷ lệ phụ thuộc vào quy tắc hợp nhất ngày 29/11/2026.', refs=[], inputs=['data/derived/ec_unified_20261129'])
def qual_001(slide=False):
    base = ROOT / 'data/derived/ec_unified_20261129'
    n = {k: sum(1 for _ in open(base / f, encoding='utf-8-sig')) - 1 for k, f in (('Giữ lại (quan trắc)', 'ec_unified.csv'), ('Bản trùng', 'duplicates.csv'), ('Bị từ chối', 'rejected.csv'))}
    fig, ax = figure(A4_W if not slide else 9, 2.3 if not slide else 3.8)
    ax.barh(list(n), list(n.values()), color=[C['observed'], '#9aa5b1', '#c2410c']); ax.invert_yaxis(); ax.set_xlabel('Số dòng')
    for i, v in enumerate(n.values()): ax.text(v + 80, i, f'{v:,}'.replace(',', '.'), va='center', fontsize=8)
    ax.set_xlim(0, max(n.values()) * 1.15); fig.tight_layout()
    return fig
