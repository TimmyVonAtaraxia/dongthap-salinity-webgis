"""05 Tidal propagation figures (Hull stations, 2016 and 2018)."""
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

import data as D
from common import A4_W, C, figure, headroom, panel_labels, register, results

SRC_HULL = ['Hull / Vasilopoulos et al. (bảng mực nước và lưu lượng 2016, 2018; CC BY-NC-SA 4.0)']
STN = [('Anthuan', 'An Thuận'), ('Trande', 'Trần Đề'), ('Mythuan', 'Mỹ Thuận'), ('Cantho', 'Cần Thơ'), ('Vamnao', 'Vàm Nao')]
PROP_LIM = ('Hull UTC+7 là giả thuyết chưa được tài liệu xác nhận; tọa độ máy đo chưa xác minh nên không có vị trí; datum chưa biết; Bình Đại và Bến Trại không dùng (không độc lập); '
            'độ trễ pha không phải thời gian vận chuyển nước hay muối; các trạm thuộc nhánh khác nhau không tạo thành một tuyến truyền triều liên tục; hồi cứu, không phải dự báo vận hành.')


def _dots(ax, h, win, meas, series):
    for yr, col, off, lab in series:
        xs, ys, lo, hi = [], [], [], []
        for i, (k, _) in enumerate(STN):
            r = h[(h.source == f'Hull_{k}') & (h.year == yr) & (h.window == win)] if yr else h[(h.source == f'Hull_{k}') & (h.window == win)]
            if r.empty:
                continue
            r = r.iloc[0]; xs.append(i + off)
            if meas == 'ratio':
                ys.append(r.amp_ratio_to_ref); lo.append(r.amp_ci_lo / r.ref_amplitude_m); hi.append(r.amp_ci_hi / r.ref_amplitude_m)
            else:
                ys.append(r.phase_lag_h_vs_ref); lo.append(r.lag_ci_lo); hi.append(r.lag_ci_hi)
        ax.errorbar(xs, ys, yerr=[np.array(ys) - np.array(lo), np.array(hi) - np.array(ys)], fmt='o', color=col, label=lab, capsize=2, ms=4)
    ax.set_xticks(range(len(STN))); ax.set_xticklabels([n for _, n in STN], rotation=20)


@register('FIG-PROP-001', '05_tidal_propagation', title_vi='Tỷ lệ biên độ và độ lệch pha M2 so với Vũng Tàu theo trạm, hai năm', title_en='M2 amplitude ratio and phase lag relative to Vung Tau by station',
          sources=SRC_HULL, priority=['CORE_THESIS', 'DEFENSE'], chapter='Chương về truyền triều', keywords=['M2', 'tỷ lệ biên độ', 'độ lệch pha', 'bootstrap'],
          method='Thành phần M2 của từng trạm Hull chia cho M2 tại Vũng Tàu; độ lệch pha quy ra giờ. Thanh = khoảng bootstrap theo khối 72 giờ (2,5–97,5 %); khoảng của tỷ lệ chỉ phản ánh biên độ trạm, giữ biên độ tham chiếu cố định. Đồng hồ Hull như công bố.',
          meaning='Mô tả sự suy giảm biên độ M2 và độ lệch pha từ ven biển vào nội địa theo từng trạm và năm.', findings='Tỷ lệ M2 giảm từ khoảng 0,98 ở An Thuận xuống 0,47 ở Vàm Nao; độ lệch pha tăng vào nội địa.',
          limits=PROP_LIM, refs=[], inputs=['hydro_explorer_results_20261202 (published)'])
def prop_001(slide=False):
    h = results('published/harmonics_vs_hull_vungtau.csv'); h = h[h.constituent == 'M2']
    fig, axes = figure(A4_W if not slide else 11, 3.0 if not slide else 4.6, ncols=2)
    for ax, meas in zip(axes, ('ratio', 'lag')):
        _dots(ax, h, 'year', meas, ((2016, C['year16'], -.09, '2016'), (2018, C['year18'], .09, '2018'))); ax.legend(frameon=False)
    axes[0].set_ylabel('Tỷ lệ biên độ M2 so với Vũng Tàu'); axes[0].axhline(1, color=C['grey'], lw=0.7, ls=':')
    axes[1].set_ylabel('Độ lệch pha M2 (giờ)'); axes[1].set_title('không phải thời gian vận chuyển nước hay muối', fontsize=6.5, color=C['grey'])
    panel_labels(axes); fig.tight_layout()
    return fig


@register('FIG-PROP-002', '05_tidal_propagation', title_vi='So sánh mùa khô và mùa lũ: tỷ lệ biên độ M2', title_en='Dry versus flood season M2 amplitude ratio', sources=SRC_HULL, priority=['CORE_THESIS'],
          chapter='Chương về truyền triều', keywords=['mùa khô', 'mùa lũ', 'M2'], method='Cùng phép phân tích điều hòa trên cửa sổ tháng 2–4 (mùa khô) và 8–10 (mùa lũ) của từng năm; đồng hồ Hull như công bố.',
          meaning='Cho thấy dòng chảy sông mùa lũ làm tắt triều nội địa.', findings='Tỷ lệ M2 ở Vàm Nao giảm từ 0,60–0,63 (mùa khô) xuống 0,17–0,28 (mùa lũ); Cần Thơ từ 0,75–0,87 xuống 0,54–0,62; Mỹ Thuận từ 0,91–0,93 xuống 0,71–0,79.',
          limits=PROP_LIM, refs=[], inputs=['hydro_explorer_results_20261202 (published)'])
def prop_002(slide=False):
    h = results('published/harmonics_vs_hull_vungtau.csv'); h = h[h.constituent == 'M2']
    fig, axes = figure(A4_W if not slide else 11, 3.0 if not slide else 4.4, ncols=2, sharey=True)
    for ax, yr in zip(axes, (2016, 2018)):
        hy = h[h.year == yr]
        for win, col, off, lab in (('2-4', C['dry'], -.1, 'Mùa khô (2–4)'), ('8-10', C['flood'], .1, 'Mùa lũ (8–10)')):
            _dots(ax, hy, win, 'ratio', ((None, col, off, lab),))
        ax.set_title(str(yr)); ax.axhline(1, color=C['grey'], lw=0.7, ls=':')
    axes[0].set_ylabel('Tỷ lệ biên độ M2 so với Vũng Tàu'); axes[0].legend(frameon=False); panel_labels(axes); fig.tight_layout()
    return fig


@register('FIG-PROP-003', '05_tidal_propagation', title_vi='Lưu lượng Tân Châu và biên độ triều nội địa (hồi cứu)', title_en='Tan Chau discharge and inland tidal range (retrospective)', sources=SRC_HULL,
          priority=['CORE_THESIS', 'DEFENSE'], chapter='Chương về truyền triều và lưu lượng', keywords=['ln Q', 'R2', 'MAE', 'kiểm tra chéo', 'mùa'],
          method='(a) Biên độ ngày Cần Thơ theo biên độ ngày Vũng Tàu, tô màu theo mùa. (b) Tỷ lệ nội địa/ven biển theo ln Q Tân Châu (Q trung bình trượt 25 giờ căn giữa, theo ngày), đường hồi quy tuyến tính. (c) MAE (m) kiểm tra chéo hai năm cho bốn cấu hình: chỉ ven biển, + ln Q, + mùa, + mùa + ln Q.',
          meaning='Biên độ ven biển một mình giải thích kém biên độ nội địa; thêm ln Q hoặc thành phần mùa giảm sai số kiểm tra chéo, nhưng với hai năm ln Q không tách được khỏi chu kỳ mùa.',
          findings='Cần Thơ: R² chỉ biên độ ven biển 0,35–0,40, thêm ln Q 0,77–0,86; ΔR² của ln Q khi đã có mùa chỉ 0,016–0,017; MAE kiểm tra chéo giảm từ 0,20–0,21 m xuống 0,09–0,12 m.',
          limits='R² trên biên độ ngày nội địa (m), trong mẫu; không phải độ chính xác dự báo độ mặn. Phần dư tự tương quan 0,76–0,85 (n hiệu dụng 29–50 trong 364 ngày). ' + PROP_LIM,
          refs=[], inputs=['hull_vmd_waterlevel_2016_2018_20261202', 'hull_vmd_discharge_2001_2018_20261202', 'hydro_explorer_results_20261202'])
def prop_003(slide=False):
    wl = D.hull_wl(); q = D.hull_q()

    def daily(col, yr):
        s = wl[col].dropna(); s = s[s.index.year == yr]
        r = s.groupby(s.index.date).agg(lambda x: x.max() - x.min() if x.count() >= 20 else np.nan); r.index = pd.to_datetime(r.index)
        return r
    pts = []
    for yr in (2016, 2018):
        qf = q['TanChau'].dropna(); qf = qf[qf.index.year == yr]
        qd = qf.rolling(25, center=True, min_periods=20).mean().groupby(qf.index.date).mean(); qd.index = pd.to_datetime(qd.index)
        d = pd.concat([daily('Cantho', yr), daily('Vungtau', yr), qd], axis=1, keys=['inland', 'coast', 'q']).dropna(); d['year'] = yr; pts.append(d)
    d = pd.concat(pts); month = d.index.month
    season = np.where((month >= 2) & (month <= 4), 'dry', np.where((month >= 8) & (month <= 10), 'flood', 'other'))
    colors = {'dry': C['dry'], 'flood': C['flood'], 'other': '#9aa5b1'}; lab = {'dry': 'Mùa khô (2–4)', 'flood': 'Mùa lũ (8–10)', 'other': 'Tháng còn lại'}
    fig, axes = figure(A4_W if not slide else 11, 2.8 if not slide else 4.4, ncols=3)
    ax = axes[0]
    for s in ('other', 'dry', 'flood'):
        m = season == s; ax.scatter(d.coast[m], d.inland[m], s=5, color=colors[s], alpha=.7, label=lab[s], linewidths=0)
    ax.set_xlabel('Biên độ ngày Vũng Tàu (m)'); ax.set_ylabel('Biên độ ngày Cần Thơ (m)'); headroom(ax, .3); ax.legend(frameon=False, fontsize=6, loc='upper left')
    ax = axes[1]; x = np.log(d.q); y = d.inland / d.coast
    for s in ('other', 'dry', 'flood'):
        m = season == s; ax.scatter(x[m], y[m], s=5, color=colors[s], alpha=.7, linewidths=0)
    b, a0 = np.polyfit(x, y, 1); xx = np.array([x.min(), x.max()]); ax.plot(xx, a0 + b * xx, color='k', lw=1, ls='--')
    ax.set_xlabel('ln Q Tân Châu (Q: m³/s)'); ax.set_ylabel('Biên độ Cần Thơ / Vũng Tàu')
    ax = axes[2]; cv = results('published/audit_discharge_range_cross_year_variants.csv'); cv = cv[(cv.variant == 'centred25') & (cv.station == 'Cantho')]
    names = [('MAE_m_coast_only', 'Chỉ ven biển', '#9aa5b1'), ('MAE_m_coast_lnQ', '+ ln Q', C['model']), ('MAE_m_coast_season', '+ mùa', C['converted']), ('MAE_m_coast_season_lnQ', '+ mùa + ln Q', C['observed'])]
    for i, (k, l, col) in enumerate(names):
        ax.bar(np.arange(2) + (i - 1.5) * .2, cv[k].to_numpy(), .2, color=col, label=l)
    ax.set_xticks(range(2)); ax.set_xticklabels([f'{int(a)}→{int(b)}' for a, b in zip(cv.train_year, cv.test_year)])
    ax.set_xlabel('Huấn luyện → kiểm tra'); ax.set_ylabel('MAE biên độ ngày (m)'); headroom(ax, .4); ax.legend(frameon=False, fontsize=6)
    panel_labels(axes, x=-0.2); fig.tight_layout()
    return fig


@register('FIG-PROP-004', '05_tidal_propagation', title_vi='Tỷ lệ giờ có lưu lượng âm theo trạm và tháng (quy ước dấu chưa xác minh)', title_en='Share of negative-discharge hours by station and month (sign convention unverified)',
          sources=SRC_HULL, priority=['SUPPORTING'], chapter='Phụ lục về lưu lượng', keywords=['lưu lượng âm', 'Tân Châu', 'quy ước dấu'],
          method='Số giờ có lưu lượng nhỏ hơn 0 chia tổng số giờ của tháng, theo trạm và năm; dữ liệu giờ Hull đã loại dòng đệm/trùng.', meaning='Mô tả mức độ xuất hiện giá trị âm trong lưu lượng Hull.',
          findings='Giá trị âm xuất hiện nhiều hơn ở các tháng mùa khô và ở các trạm gần biển.', limits='Quy ước dấu chưa được metadata Hull xác nhận: không diễn giải giá trị âm là dòng ngược. ' + PROP_LIM,
          refs=[], inputs=['hull_vmd_discharge_2001_2018_20261202'])
def prop_004(slide=False):
    q = D.hull_q(); stations = [('TanChau', 'Tân Châu'), ('ChauDoc', 'Châu Đốc'), ('MyTHuan', 'Mỹ Thuận'), ('CanTho', 'Cần Thơ'), ('VamNao', 'Vàm Nao')]
    fig, axes = figure(A4_W if not slide else 11, 2.8 if not slide else 4.4, ncols=2, sharey=True)
    for ax, yr in zip(axes, (2016, 2018)):
        M = np.full((len(stations), 12), np.nan)
        for i, (c, _) in enumerate(stations):
            if c not in q:
                continue
            s = q[c].dropna(); s = s[s.index.year == yr]
            for m, g in s.groupby(s.index.month):
                M[i, m - 1] = (g < 0).mean() * 100
        im = ax.imshow(M, aspect='auto', cmap='Oranges', vmin=0, vmax=60)
        ax.set_xticks(range(12)); ax.set_xticklabels(range(1, 13)); ax.set_yticks(range(len(stations))); ax.set_yticklabels([n for _, n in stations]); ax.set_title(str(yr)); ax.grid(False); ax.set_xlabel('Tháng')
        for i in range(len(stations)):
            for j in range(12):
                if not np.isnan(M[i, j]):
                    ax.text(j, i, f'{M[i, j]:.0f}', ha='center', va='center', fontsize=5.5, color='k')
    fig.colorbar(im, ax=axes, shrink=.8, label='Giờ có Q < 0 (%)'); panel_labels(axes, x=-0.12)
    return fig
