"""06 Bathymetry and channel geometry (Hull single-beam 2018 on Hon Dau MSL; PANGAEA 2018 on EGM2008; never merged)."""
import json

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

import data as D
from common import A4_W, C, ROOT, figure, headroom, panel_labels, register, scale_north, verified

HULL = 'terrain/riverbed_bathymetry_hull_vasilopoulos_2018_20261202'
PANG = 'terrain/riverbed_bathymetry_surveys_20261202'
SRC_H = ['Hull / Vasilopoulos et al. (cao trình đáy single-beam 2018, 559.577 điểm; CC BY-NC-SA 4.0), Hòn Dấu MSL']
SRC_P = ['PANGAEA 909665 (Jordan et al. 2019), EGM2008; CC BY 4.0']
LIM = ('Hồ sơ dọc tuyến là thống kê cao trình đáy theo bin 1 km, không phải mặt cắt ngang; chưa tính độ sâu, diện tích ướt hay vận tốc; Hull (Hòn Dấu MSL) và PANGAEA (EGM2008) không được ghép; '
       'bán kính liên kết 1000 m không đáng tin ở mọi đoạn (nguy cơ gắn nhầm nhánh).')


def _profile(route):
    return pd.read_csv(verified(HULL, f'derived/bed_profile_{route}.csv'))


@register('FIG-BATHY-001', '06_bathymetry', title_vi='Hồ sơ cao trình đáy dọc tuyến Cửa Tiểu và Cửa Đại (khảo sát Hull 2018)', title_en='Along-route bed elevation statistics, Cua Tieu and Cua Dai (Hull 2018 survey)',
          sources=SRC_H, priority=['CORE_THESIS', 'DEFENSE'], chapter='Chương về dữ liệu đáy sông', keywords=['cao trình đáy', 'chainage', 'Hull', 'Cửa Tiểu', 'Cửa Đại'],
          method='Cao trình đáy theo bin 1 km chainage GRIT từ cửa biển. Hộp: phân vị 5–95 %; vạch ngang: trung vị; vạch mảnh: giá trị thấp nhất. Trung vị không được nối thành đường. Màu cam nét đứt: bin có hơn 20 % điểm có thể thuộc nhánh khác. Panel dưới: số điểm mỗi km.',
          meaning='Cho thấy phân bố cao trình đáy khảo sát dọc hai tuyến và nơi dữ liệu kém tin cậy.', findings='Toàn bộ 100 và 101 bin có điểm khảo sát; 22 bin (Cửa Tiểu) và 25 bin (Cửa Đại) có nguy cơ gắn nhầm nhánh; đáy sâu dần về phía biển.',
          limits=LIM, refs=['Vasilopoulos et al., ResearchSquare 10.21203/rs.3.rs-81555/v1'], inputs=['riverbed_bathymetry_hull_vasilopoulos_2018_20261202'])
def bathy_001(slide=False):
    fig, axes = figure(A4_W if not slide else 11, 5.6 if not slide else 6.4, nrows=4, gridspec_kw={'height_ratios': [3, 1, 3, 1]}, sharex=False)
    for k, route in enumerate(('CUA_TIEU', 'CUA_DAI')):
        d = _profile(route); ax, ad = axes[2 * k], axes[2 * k + 1]
        amb = d.branch_ambiguity_share.fillna(0) > 0.2
        for km, r, a in zip(d.chainage_km_bin, d.itertuples(), amb):
            col = '#c2410c' if a else C['model']
            ax.plot([km + .5, km + .5], [r.z_min_hondau_m, r.z_p95_m], color=col, lw=.7)
            ax.add_patch(plt.Rectangle((km + .12, r.z_p05_m), .76, r.z_p95_m - r.z_p05_m, fc=col, alpha=.3 if not a else .22, ec=col, lw=.6, ls='--' if a else '-'))
            ax.plot([km + .12, km + .88], [r.z_median_m] * 2, color='#0b3a4d', lw=1.1)
        ax.set_ylabel('Cao trình đáy (m)'); ax.set_title(('Cửa Tiểu – Mỹ Tho – Mỹ Thuận' if route == 'CUA_TIEU' else 'Cửa Đại – Mỹ Tho – Mỹ Thuận') + ' · Hòn Dấu MSL', loc='left', fontsize=8); ax.set_xlim(-1, len(d) + 1)
        ad.bar(d.chainage_km_bin + .5, d.points, width=.8, color=np.where(amb, '#c2410c', C['model'])); ad.axhline(20, color='#8a6d00', ls='--', lw=.7); ad.set_ylabel('Điểm/km'); ad.set_xlim(-1, len(d) + 1)
        ad.set_xlabel('Chainage từ cửa biển (km)')
    panel_labels([axes[0], axes[2]], x=-0.12); fig.tight_layout()
    return fig


@register('FIG-BATHY-002', '06_bathymetry', title_vi='Độ nhạy theo bán kính liên kết GRIT và nguy cơ gắn nhầm nhánh', title_en='Sensitivity to the GRIT link radius and branch-misassignment risk',
          sources=SRC_H, priority=['CORE_THESIS'], chapter='Chương về dữ liệu đáy sông', keywords=['bán kính liên kết', 'nhầm nhánh', 'GRIT'],
          method='Số điểm được liên kết và tỷ lệ điểm có thể thuộc nhánh khác theo bán kính 300, 600, 1000 và 1500 m quanh tuyến (điểm bị coi là mơ hồ khi nhánh khác gần hơn 1,5 lần khoảng cách tới tuyến).',
          meaning='Chứng minh bán kính 1000 m không mặc nhiên đáng tin: nhiều điểm hơn đi kèm tỷ lệ nhầm nhánh cao hơn.', findings='Tỷ lệ mơ hồ tăng từ 3,7 % (300 m) lên 14,1 % (1000 m) và 21,3 % (1500 m) trên Cửa Tiểu; Cửa Đại 4,0 % → 14,8 % → 23,2 %.',
          limits=LIM, refs=[], inputs=['riverbed_bathymetry_hull_vasilopoulos_2018_20261202 (bed_profile_summary.json)'])
def bathy_002(slide=False):
    s = json.loads(verified(HULL, 'derived/bed_profile_summary.json').read_text(encoding='utf-8'))
    fig, axes = figure(A4_W if not slide else 11, 2.9 if not slide else 4.4, ncols=2)
    radii = ['300', '600', '1000', '1500']
    for route, col, off in (('CUA_TIEU', C['model'], -.18), ('CUA_DAI', C['converted'], .18)):
        rs = s[route]['radius_sensitivity']
        axes[0].bar(np.arange(4) + off, [rs[r]['points'] / 1000 for r in radii], .36, color=col, label='Cửa Tiểu' if route == 'CUA_TIEU' else 'Cửa Đại')
        axes[1].bar(np.arange(4) + off, [rs[r]['ambiguous_share'] * 100 for r in radii], .36, color=col)
    for ax in axes:
        ax.set_xticks(range(4)); ax.set_xticklabels([f'{r} m' for r in radii]); ax.set_xlabel('Bán kính liên kết quanh tuyến')
    axes[0].set_ylabel('Số điểm được liên kết (nghìn)'); axes[1].set_ylabel('Điểm có thể thuộc nhánh khác (%)'); axes[0].legend(frameon=False)
    axes[1].axvline(2, color=C['grey'], lw=.6, ls=':'); axes[1].text(2, axes[1].get_ylim()[1] * .94, 'mặc định 1000 m', rotation=90, va='top', ha='right', fontsize=6.5, color=C['grey'])
    panel_labels(axes); fig.tight_layout()
    return fig


@register('FIG-BATHY-003', '06_bathymetry', title_vi='Bản đồ mật độ điểm khảo sát Hull 2018 và các bin có nguy cơ gắn nhầm nhánh', title_en='Hull 2018 survey point density and branch-risk bins on the river network',
          sources=SRC_H + ['GRIT (Wang et al.), mạng sông routes_v1'], priority=['CORE_THESIS', 'DEFENSE'], chapter='Chương về dữ liệu đáy sông', keywords=['bản đồ', 'mật độ khảo sát', 'nhầm nhánh'],
          method='Lưới 6 giây cung mật độ 559.577 điểm (hệ EPSG:32648 chuyển về kinh vĩ độ để vẽ), mạng GRIT nền, hai tuyến Cửa Tiểu và Cửa Đại. Chấm đỏ: tâm bin có nguy cơ gắn nhầm nhánh (> 20 %). Thước tỷ lệ theo xích đạo tương đương ở vĩ độ 10,3°.',
          meaning='Cho thấy phạm vi và độ dày khảo sát và nơi gắn bin vào tuyến kém chắc chắn.', findings='Khảo sát phủ toàn bộ hai tuyến và nhiều nhánh phụ; các bin rủi ro tập trung quanh chỗ phân lưu và nhánh song song.',
          limits=LIM + ' Hệ tọa độ vẽ: WGS84 (EPSG:4326); nền là mạng GRIT, không phải ảnh nền.', refs=['Wang et al., GRIT (Global River Topology)'], inputs=['riverbed_bathymetry_hull_vasilopoulos_2018_20261202', 'data/spatial/river_network/routes_v1'])
def bathy_003(slide=False):
    import geopandas as gpd
    from pyproj import Transformer
    shp = next((ROOT / 'data/raw' / HULL / 'extracted').rglob('*.shp'))
    g = gpd.read_file(shp, columns=['X_WGS84_UT', 'Y_WGS84_UT'], ignore_geometry=True)
    lon, lat = Transformer.from_crs(32648, 4326, always_xy=True).transform(g.X_WGS84_UT.to_numpy(), g.Y_WGS84_UT.to_numpy())
    fig, ax = figure(A4_W if not slide else 10, 4.6 if not slide else 5.6)
    hb = ax.hexbin(lon, lat, gridsize=170, bins='log', cmap='Blues', mincnt=1, linewidths=0, extent=(105.0, 106.8, 9.45, 10.85))
    for f in D.network_lines():
        c = np.array(f['geometry']['coordinates']); ax.plot(c[:, 0], c[:, 1], color='#b6c2c9', lw=.4, zorder=1)
    routes = D.routes(); cols = {'CUA_TIEU': '#0b4f6c', 'CUA_DAI': '#E69F00'}
    for rid, f in routes.items():
        c = np.array(f['geometry']['coordinates']); ax.plot(c[:, 0], c[:, 1], color=cols[rid], lw=1.2, zorder=3, label='Tuyến Cửa Tiểu' if rid == 'CUA_TIEU' else 'Tuyến Cửa Đại')
        d = _profile(rid); ch = np.array(f['properties']['chainage_km'], float)
        for r in d.itertuples():
            if pd.notna(r.branch_ambiguity_share) and r.branch_ambiguity_share > .2:
                ax.plot(np.interp(r.chainage_km_bin + .5, ch, c[:, 0]), np.interp(r.chainage_km_bin + .5, ch, c[:, 1]), 'o', color='#c2410c', ms=2.4, zorder=4)
    ax.plot([], [], 'o', color='#c2410c', ms=3, label='Bin có nguy cơ gắn nhầm nhánh'); ax.legend(frameon=True, framealpha=.9, loc='lower left', fontsize=6.5)
    ax.set_xlim(105.0, 106.85); ax.set_ylim(9.45, 10.85); ax.set_xlabel('Kinh độ (°E, WGS84)'); ax.set_ylabel('Vĩ độ (°N, WGS84)'); ax.grid(False)
    scale_north(ax, 106.35, 9.52, km=25); fig.colorbar(hb, ax=ax, shrink=.7, label='Số điểm trong ô lục giác (log)')
    return fig


@register('FIG-BATHY-004', '06_bathymetry', title_vi='Cao trình đáy khảo sát PANGAEA 2018 theo chainage Cửa Tiểu (EGM2008)', title_en='PANGAEA 2018 bed elevation by Cua Tieu chainage (EGM2008)',
          sources=SRC_P, priority=['SUPPORTING'], chapter='Chương về dữ liệu đáy sông', keywords=['PANGAEA', 'EGM2008', 'Sa Đéc'],
          method='Cao trình ô 10 m (lấy mẫu từ lưới 1 m) liên kết đường GRIT gần nhất tối đa 800 m, thống kê theo bin 1 km chainage từ Cửa Tiểu. Nhiều đường GRIT trong cùng một km hiển thị cạnh nhau, không gộp.',
          meaning='Cho thấy phạm vi khảo sát đa tia 2018 đoạn Sa Đéc – Vĩnh Long (khoảng 20 km), vượt ra ngoài đầu mút tuyến Mỹ Thuận.', findings='Bảng gồm 40 dòng (đường GRIT × bin) trong chainage 94–117 km; đáy sâu nhất xấp xỉ −50 m tại các hố xói.',
          limits=LIM + ' Datum EGM2008; không so trực tiếp với Hull.', refs=['Jordan et al. (2019), Sci. Rep. 9, 17823'], inputs=['riverbed_bathymetry_surveys_20261202'])
def bathy_004(slide=False):
    d = pd.read_csv(verified(PANG, 'derived/bed_elevation_by_grit_line_chainage_201805.csv'))
    fig, ax = figure(A4_W if not slide else 10, 3.0 if not slide else 4.6)
    for km, g in d.groupby('chainage_cua_tieu_km_bin'):
        n = len(g)
        for i, r in enumerate(g.itertuples()):
            x = km + (i + .5) / n
            ax.plot([x, x], [r.bed_elev_egm2008_m_min, r.p95], color=C['model'], lw=.7)
            ax.add_patch(plt.Rectangle((x - .35 / n, r.p05), .7 / n, r.p95 - r.p05, fc=C['model'], alpha=.3, ec=C['model'], lw=.5))
            ax.plot([x - .35 / n, x + .35 / n], [r.median] * 2, color='#0b3a4d', lw=1)
    ax.set_xlabel('Chainage từ Cửa Tiểu (km)'); ax.set_ylabel('Cao trình đáy (m, EGM2008)'); ax.set_xlim(d.chainage_cua_tieu_km_bin.min() - 1, d.chainage_cua_tieu_km_bin.max() + 2)
    ax.axvline(99.8, color='#c2410c', ls=':', lw=1); ax.text(99.9, ax.get_ylim()[0] * .92, 'đầu mút tuyến Mỹ Thuận (99,8 km)', rotation=90, fontsize=6.5, color='#c2410c', va='bottom')
    fig.tight_layout()
    return fig


@register('FIG-BATHY-005', '06_bathymetry', title_vi='Chênh lệch trung vị giữa Hull và PANGAEA tại vị trí trùng nhau theo độ sâu (chẩn đoán)', title_en='Hull minus PANGAEA median difference at coincident locations by depth (diagnostic only)',
          sources=SRC_H + SRC_P, priority=['SUPPORTING', 'APPENDIX'], chapter='Phụ lục về dữ liệu đáy sông', keywords=['Hull', 'PANGAEA', 'datum', 'chẩn đoán'],
          method='Hiệu số cao trình Hull trừ PANGAEA tại 12.961 vị trí trùng nhau, trung vị theo nhóm độ sâu (nguồn: bed_datum_diagnostic.json). Chỉ có tóm tắt đã lưu; histogram và scatter cấp điểm chưa được xuất vì cần tính lại từ hai nguồn gốc.',
          meaning='Cho biết độ lớn chênh lệch hai hệ độ cao ở các nhóm độ sâu.', findings='Trung vị chênh lệch khoảng −0,96 m (p05 −1,72, p95 −0,45), hệ số tương quan cao trình 0,997; chênh lệch hầu như ổn định theo độ sâu.',
          limits='Đây là CHẨN ĐOÁN, không phải phép chuyển datum đã hiệu chuẩn và không được dùng để ghép hai nguồn. Hai khảo sát khác thời điểm, thiết bị và cách lấy mẫu.', refs=[], inputs=['riverbed_bathymetry_hull_vasilopoulos_2018_20261202 (bed_datum_diagnostic.json)'])
def bathy_005(slide=False):
    d = json.loads(verified(HULL, 'derived/bed_datum_diagnostic.json').read_text(encoding='utf-8'))
    fig, axes = figure(A4_W if not slide else 10, 2.8 if not slide else 4.4, ncols=2)
    bins = list(d['by_depth_bin']); vals = [d['by_depth_bin'][b]['median_diff'] for b in bins]; ns = [d['by_depth_bin'][b]['n'] for b in bins]
    axes[0].bar(range(len(bins)), vals, color=C['grey']); axes[0].set_xticks(range(len(bins))); axes[0].set_xticklabels([f'{b}\nn={n:,}'.replace(',', '.') for b, n in zip(bins, ns)], fontsize=6.3)
    axes[0].set_ylabel('Trung vị Hull − PANGAEA (m)'); axes[0].set_xlabel('Nhóm độ sâu (cao trình, m)'); axes[0].axhline(d['diff_hondau_minus_egm2008_m']['median'], color='k', ls='--', lw=.8)
    q = d['diff_hondau_minus_egm2008_m']
    axes[1].errorbar([0], [q['median']], yerr=[[q['median'] - q['p05']], [q['p95'] - q['median']]], fmt='o', color=C['grey'], capsize=4)
    axes[1].set_xlim(-1, 1); axes[1].set_xticks([0]); axes[1].set_xticklabels([f'toàn bộ n={d["n"]:,}'.replace(',', '.')]); axes[1].set_ylabel('Hull − PANGAEA (m): trung vị, p05–p95')
    axes[1].text(0.5, 0.05, 'CHẨN ĐOÁN, không phải\nphép chuyển datum', transform=axes[1].transAxes, ha='center', fontsize=7, color='#9a3412')
    panel_labels(axes); fig.tight_layout()
    return fig
