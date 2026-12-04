"""04 Coastal water level figures (GTSM, FES2022b, Hull)."""
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

import data as D
from common import A4_W, C, KIND_STYLE, figure, headroom, panel_labels, register, results

SRC_GTSM = ['GTSM v3 (Copernicus C3S CDS, DOI 10.24381/cds.a6d42d60)']
SRC_FES = ['FES2022b (AVISO), điểm đại diện cửa sông']
SRC_HULL = ['Hull / Vasilopoulos et al. (bảng mực nước 2016, 2018; CC BY-NC-SA 4.0)']
HULL_NOTE = 'Đồng hồ Hull đọc như UTC+7 là giả thuyết có hai bằng chứng độc lập, chưa được tài liệu xác nhận.'


def _window(s, start, days):
    t0 = pd.Timestamp(start)
    return s[(s.index >= t0) & (s.index < t0 + pd.Timedelta(days=days))]


@register('FIG-TIDE-001', '04_coastal_water_level', title_vi='So sánh chuỗi GTSM, FES2022b và quan trắc Hull theo giờ', title_en='Hourly GTSM, FES2022b and Hull observed water level',
          sources=SRC_GTSM + SRC_FES + SRC_HULL, priority=['CORE_THESIS', 'DEFENSE'], chapter='Chương về đối chiếu thủy triều', keywords=['GTSM', 'FES2022b', 'Hull', 'Vũng Tàu', 'đồng hồ'],
          method='Dị thường (trừ trung bình 14 ngày) của từng chuỗi, lag 0, không dịch thời gian ở panel (a) và (b); panel (c) đọc đồng hồ Hull như UTC+7 (giả thuyết khai báo).',
          meaning='Cho thấy chuỗi GTSM chỉ có triều bám sát FES về pha và khớp quan trắc Hull chỉ khi đồng hồ Hull được đọc như UTC+7.',
          findings='Ở panel (b) quan trắc Hull lệch pha khoảng 7 giờ so với GTSM (UTC); ở panel (c) hai đường chồng khít (r khoảng 0,95–0,97).',
          limits=HULL_NOTE + ' Datum ba chuỗi khác nhau nên chỉ so dị thường. FES là mô hình khác ở vị trí khác điểm GTSM 16651.',
          refs=['Muis et al. (2022) GTSM, Copernicus C3S', 'Lyard et al. (2021) FES2022'], inputs=['gtsm_reanalysis_v3_mouths_20261202', 'fes2022b_mouths_20261129', 'hull_vmd_waterlevel_2016_2018_20261202'])
def tide_001(slide=False):
    fig, axes = figure(A4_W if not slide else 11, 5.6 if not slide else 6.2, nrows=3, sharex=True)
    start, days = '2018-06-01', 14
    g16651 = D.gtsm_tide(2018)['16651']; twl = D.gtsm('total_water_level', 2018)['16651']; g39 = D.gtsm_tide(2018)['39086']
    fes = D.fes()['FES_CUA_TIEU']
    ax = axes[0]
    for s, lab, k in ((twl, 'GTSM mực nước tổng 16651 (mô hình)', 'model'), (g16651, 'GTSM chỉ triều = TWL − nước dâng (suy ra)', 'derived'), (fes, 'FES2022b triều thiên văn (mô hình khác)', 'fes')):
        w = _window(s, start, days); ax.plot(w.index, D.demean(w), label=lab, **KIND_STYLE[k])
    ax.set_title('Điểm GTSM 16651 (đại diện ngoài khơi Cửa Tiểu) và FES2022b'); ax.set_ylabel('Dị thường (m)'); headroom(ax, .7); ax.legend(loc='upper right', frameon=False)
    for ax, shift, lab, ttl in ((axes[1], 0, 'Hull Vũng Tàu, đồng hồ như công bố', 'GTSM 39086 (cách Vũng Tàu 1,7 km) và Hull, đồng hồ như công bố'),
                                (axes[2], 7, 'Hull Vũng Tàu, đồng hồ đọc như UTC+7 (giả thuyết)', 'Cùng chuỗi, đồng hồ Hull đọc như UTC+7 (giả thuyết)')):
        h = D.hull_shift(D.hull_wl(), shift)['Vungtau']
        w = _window(g39, start, days); ax.plot(w.index, D.demean(w), label='GTSM 39086 chỉ triều (UTC)', **KIND_STYLE['derived'])
        hh = _window(h, start, days); ax.plot(hh.index, D.demean(hh), label=lab, color=C['hyp'] if shift else C['observed'], lw=1.6)
        ax.set_title(ttl); ax.set_ylabel('Dị thường (m)'); headroom(ax, .45); ax.legend(loc='upper right', frameon=False)
    axes[2].set_xlabel('Thời gian (UTC, 01–14/06/2018)'); axes[2].xaxis.set_major_formatter(mdates.DateFormatter('%d/%m'))
    panel_labels(axes, x=-0.09)
    fig.tight_layout()
    return fig


@register('FIG-TIDE-002', '04_coastal_water_level', title_vi='Tương quan và phần dư GTSM với mực nước Hull Vũng Tàu sau loại trung bình', title_en='GTSM versus Hull Vung Tau: scatter and residuals (anomalies)',
          sources=SRC_GTSM + SRC_HULL, priority=['CORE_THESIS'], chapter='Chương về đối chiếu thủy triều', keywords=['scatter', 'phần dư', 'RMSE', 'GTSM 39086'],
          method='Điểm GTSM 39086 (chỉ triều) so với Hull Vũng Tàu đọc như UTC+7, cả năm 2018, giờ trùng nhau, hai chuỗi trừ trung bình riêng. Hồi quy bình phương tối thiểu, phần dư = Hull − GTSM.',
          meaning='Đánh giá mức tuyến tính và sai số của GTSM tại trạm ven biển khi chưa biết datum Hull.', findings='Hệ số tương quan khoảng 0,96, RMSE sau loại trung bình khoảng 0,2 m; độ dốc dưới 1 phản ánh biên độ M2 của GTSM thấp hơn quan trắc.',
          limits=HULL_NOTE + ' Không dùng RMSE như sai số tuyệt đối vì datum Hull không rõ.', refs=['Muis et al. (2022)'], inputs=['gtsm_reanalysis_v3_mouths_20261202', 'hull_vmd_waterlevel_2016_2018_20261202'])
def tide_002(slide=False):
    fig, axes = figure(A4_W if not slide else 11, 3.1 if not slide else 4.6, ncols=2)
    g = D.demean(D.gtsm_tide(2018)['39086']); h = D.hull_shift(D.hull_wl(), 7)['Vungtau']; h = D.demean(h[h.index.year == 2018])
    j = pd.concat([g, h], axis=1, keys=['g', 'h'], join='inner').dropna()
    a, b = np.polyfit(j.g, j.h, 1); r = np.corrcoef(j.g, j.h)[0, 1]; res = j.h - j.g; rmse = float(np.sqrt((res ** 2).mean()))
    ax = axes[0]; ax.hexbin(j.g, j.h, gridsize=45, cmap='Blues', mincnt=1, linewidths=0)
    lim = [min(j.g.min(), j.h.min()), max(j.g.max(), j.h.max())]; ax.plot(lim, lim, color='k', lw=0.8, ls=':', label='1 : 1'); ax.plot(lim, [a * x + b for x in lim], color=C['surge'], lw=1.2, label=f'hồi quy: y = {a:.2f}x {b:+.2f}')
    ax.set_xlabel('GTSM 39086 chỉ triều, dị thường (m)'); ax.set_ylabel('Hull Vũng Tàu, dị thường (m)'); ax.set_aspect('equal'); ax.legend(frameon=False, loc='upper left')
    ax.text(0.97, 0.05, f'n = {len(j):,}\nr = {r:.3f}\nRMSE = {rmse:.2f} m'.replace(',', '.'), transform=ax.transAxes, ha='right', fontsize=7.5)
    ax = axes[1]; ax.hist(res, bins=60, color=C['model'], alpha=.8); ax.axvline(res.mean(), color='k', lw=1, label=f'trung bình {res.mean():+.3f} m'); ax.axvline(0, color=C['grey'], lw=0.8, ls=':')
    ax.set_xlabel('Phần dư Hull − GTSM (m)'); ax.set_ylabel('Số giờ'); ax.legend(frameon=False); ax.text(0.97, 0.9, f'độ lệch chuẩn {res.std():.2f} m', transform=ax.transAxes, ha='right', fontsize=7.5)
    panel_labels(axes); fig.tight_layout()
    return fig


@register('FIG-TIDE-003', '04_coastal_water_level', title_vi='Độ nhạy của đối chiếu GTSM–Hull với sai lệch nhãn thời gian', title_en='Sensitivity of GTSM–Hull agreement to timestamp offset',
          sources=SRC_GTSM + SRC_HULL, priority=['CORE_THESIS', 'DEFENSE'], chapter='Chương về đối chiếu thủy triều', keywords=['timestamp', 'độ trễ', 'độ nhạy', 'UTC+7'],
          method='Quét lệch thời gian −12…+12 giờ giữa GTSM 39086 (mực nước tổng) và Hull Vũng Tàu; mọi đường là CHẨN ĐOÁN, không có chuỗi nào được dịch trong dữ liệu. Hai biến thể đồng hồ Hull.',
          meaning='Cho biết sai lệch nhãn thời gian 1 giờ làm hệ số tương quan giảm bao nhiêu và vì sao có hai biến thể đồng hồ.', findings='Đồng hồ như công bố đạt cực đại ở lệch khoảng 7 giờ; khi đọc như UTC+7, cực đại ở 0. Lệch 1 giờ làm r giảm từ 0,96 xuống khoảng 0,87.',
          limits='Quét lệch chỉ là chẩn đoán độ nhạy, không phải hiệu chỉnh. ' + HULL_NOTE, refs=[], inputs=['hydro_explorer_results_20261202'])
def tide_003(slide=False):
    fig, axes = figure(A4_W if not slide else 11, 3.0 if not slide else 4.4, ncols=2)
    for variant, ls, lab, col in (('published', '-', 'Đồng hồ Hull như công bố', C['observed']), ('utc7', '--', 'Hull đọc như UTC+7 (giả thuyết)', C['hyp'])):
        t = results(f'{variant}/timestamp_sensitivity_lag_scan.csv'); t = t[(t.a == 'GTSM_39086_TWL') & (t.b == 'Hull_Vungtau')]
        for yr, alpha in ((2016, .55), (2018, 1)):
            d = t[t.year == yr].sort_values('lag_b_minus_a_h')
            axes[0].plot(d.lag_b_minus_a_h, d.r, ls=ls, color=col, alpha=alpha, lw=1.3, label=f'{lab}, {yr}')
            axes[1].plot(d.lag_b_minus_a_h, d.rmse_demeaned_m, ls=ls, color=col, alpha=alpha, lw=1.3)
    axes[0].set_xlabel('Lệch thời gian áp thử cho Hull (giờ)'); axes[0].set_ylabel('Hệ số tương quan r')
    h, l = axes[0].get_legend_handles_labels(); fig.legend(h, l, loc='lower center', ncol=2, frameon=False, fontsize=6.8)
    axes[1].set_xlabel('Lệch thời gian áp thử cho Hull (giờ)'); axes[1].set_ylabel('RMSE sau loại trung bình (m)')
    for ax in axes:
        ax.axvline(0, color=C['grey'], lw=0.7, ls=':')
    panel_labels(axes); fig.tight_layout(rect=[0, 0.14, 1, 1])
    return fig


@register('FIG-TIDE-004', '04_coastal_water_level', title_vi='Mực nước tổng, nước dâng và chỉ triều của GTSM', title_en='GTSM total water level, storm surge residual and derived tide-only',
          sources=SRC_GTSM, priority=['SUPPORTING'], chapter='Chương về dữ liệu thủy triều', keywords=['GTSM', 'nước dâng', 'surge'],
          method='Điểm 16651, tháng 6/2018, ba chuỗi giờ UTC: mực nước tổng, surge residual và chỉ triều = mực nước tổng − surge theo định nghĩa sản phẩm.',
          meaning='Minh họa sự phân biệt giữa triều thiên văn mô hình, nước dâng khí tượng và mực nước tổng.', findings='Nước dâng nhỏ (cỡ vài dm) so với biên độ triều (cỡ 3 m); chỉ triều chiếm gần hết biến thiên của mực nước tổng.',
          limits='Mô hình tái phân tích ERA5 tính sau sự kiện, không phải quan trắc hay dự báo; 16651 là điểm đại diện ngoài khơi.', refs=['Muis et al. (2022)'], inputs=['gtsm_reanalysis_v3_mouths_20261202'])
def tide_004(slide=False):
    fig, axes = figure(A4_W if not slide else 11, 4.4 if not slide else 5.5, nrows=3, sharex=True)
    t0, days = '2018-06-01', 30
    twl = _window(D.gtsm('total_water_level', 2018)['16651'], t0, days); sg = _window(D.gtsm('storm_surge_residual', 2018)['16651'], t0, days); td = twl - sg
    for ax, s, lab, col, ttl in ((axes[0], twl, 'Mực nước tổng (m)', C['model'], 'GTSM total water level'), (axes[1], sg, 'Nước dâng (m)', C['surge'], 'GTSM storm surge residual'),
                                 (axes[2], td, 'Chỉ triều (m)', C['derived'], 'Chỉ triều suy ra = TWL − surge')):
        ax.plot(s.index, s, color=col, lw=1.1); ax.set_ylabel(lab); ax.set_title(ttl, loc='left', fontsize=8)
    axes[2].set_xlabel('Thời gian (UTC, tháng 6/2018)'); axes[2].xaxis.set_major_formatter(mdates.DateFormatter('%d/%m'))
    panel_labels(axes, x=-0.09); fig.tight_layout()
    return fig


@register('FIG-TIDE-005', '04_coastal_water_level', title_vi='Biên độ các thành phần điều hòa M2, S2, K1, O1 theo nguồn', title_en='Harmonic amplitudes M2, S2, K1, O1 by source',
          sources=SRC_GTSM + SRC_FES + SRC_HULL + ['UHSLC (kho dự án)'], priority=['CORE_THESIS'], chapter='Chương về đối chiếu thủy triều', keywords=['điều hòa', 'M2', 'O1', 'FES'],
          method='Bình phương tối thiểu 11 thành phần trên chuỗi giờ cả năm 2018; báo cáo M2, S2, K1, O1. Hull đọc đồng hồ như công bố (biên độ không phụ thuộc dịch thời gian).',
          meaning='So biên độ thành phần giữa các nguồn tại vùng Vũng Tàu và cửa sông.', findings='GTSM thấp hơn quan trắc khoảng 16–18 % về M2 và cao hơn khoảng 26–32 % về O1 tại Vũng Tàu; FES có O1 nhỏ hơn 2–3 lần các nguồn còn lại.',
          limits='Các nguồn không cùng vị trí; Vũng Tàu quan trắc chỉ gần điểm 39086. Không kết luận nguyên nhân sai khác O1.', refs=[], inputs=['hydro_explorer_results_20261202'])
def tide_005(slide=False):
    a = results('published/amplitudes_range_by_source_year_window.csv'); a = a[(a.year == 2018) & (a.window == 'year')]
    srcs = [('Hull_Vungtau', 'Hull Vũng Tàu (quan trắc)', C['observed']), ('UHSLC_VungTau', 'UHSLC Vũng Tàu (kho)', C['grey']), ('GTSM_39086_tide(TWL-surge)', 'GTSM 39086 chỉ triều', C['derived']),
            ('GTSM_16651_tide(TWL-surge)', 'GTSM 16651 chỉ triều', C['model']), ('FES_CUA_TIEU', 'FES2022b Cửa Tiểu', C['fes'])]
    fig, ax = figure(A4_W if not slide else 10, 3.1 if not slide else 4.6)
    cons = ['M2', 'S2', 'K1', 'O1']; w = 0.16
    for i, (key, lab, col) in enumerate(srcs):
        row = a[a.source == key]
        if row.empty:
            continue
        ax.bar(np.arange(4) + (i - 2) * w, [float(row[f'{c}_amp_m'].iloc[0]) for c in cons], w, color=col, label=lab)
    ax.set_xticks(range(4)); ax.set_xticklabels(cons); ax.set_ylabel('Biên độ (m)'); ax.legend(frameon=False, ncol=2); ax.set_title('Năm 2018, cả năm, giờ UTC (Hull: đồng hồ như công bố)')
    fig.tight_layout()
    return fig


@register('FIG-TIDE-006', '04_coastal_water_level', title_vi='Chu kỳ triều cường – triều kém, phổ tần số và so sánh điểm ngoài khơi', title_en='Spring–neap cycle, tidal spectrum and offshore point comparison',
          sources=SRC_GTSM + SRC_FES + SRC_HULL, priority=['SUPPORTING'], chapter='Chương về đối chiếu thủy triều', keywords=['triều cường', 'phổ', 'ngoài khơi'],
          method='(a) Biên độ ngày của chỉ triều GTSM 16651, FES và Hull Vũng Tàu năm 2018. (b) Phổ biên độ (DFT) của chỉ triều GTSM 16651 cả năm 2018. (c) Biên độ M2 tại các điểm GTSM ngoài khơi.',
          meaning='Hiển thị chu kỳ khoảng 14,8 ngày và các đỉnh bán nhật, nhật triều; so sánh nhẹ giữa các điểm ngoài khơi.', findings='Biên độ ngày có chu kỳ khoảng nửa tháng; phổ có các đỉnh M2, S2, K1, O1; M2 giảm dần về phía nam.',
          limits='Biên độ ngày theo ngày UTC; các điểm GTSM là điểm lưới, không phải trạm.', refs=[], inputs=['gtsm_reanalysis_v3_mouths_20261202', 'fes2022b_mouths_20261129', 'hull_vmd_waterlevel_2016_2018_20261202', 'hydro_explorer_results_20261202'])
def tide_006(slide=False):
    fig, axes = figure(A4_W if not slide else 11, 5.6 if not slide else 6.2, nrows=3)
    g = D.gtsm_tide(2018)['16651']; f = D.fes()['FES_CUA_TIEU']; f = f[f.index.year == 2018]; h = D.hull_wl()['Vungtau']; h = h[h.index.year == 2018]

    def drange(s):
        return s.groupby(s.index.date).agg(lambda x: x.max() - x.min() if x.count() >= 20 else np.nan)
    ax = axes[0]
    for s, lab, k in ((g, 'GTSM 16651 chỉ triều', 'derived'), (f, 'FES2022b Cửa Tiểu', 'fes'), (h, 'Hull Vũng Tàu (quan trắc)', 'observed')):
        d = drange(s); ax.plot(pd.to_datetime(d.index), d.values, label=lab, **KIND_STYLE[k])
    ax.set_ylabel('Biên độ ngày (m)'); ax.set_xlabel('Tháng, năm 2018 (ngày UTC)'); ax.legend(frameon=False, ncol=3, loc='upper center', bbox_to_anchor=(.5, 1.3)); ax.xaxis.set_major_formatter(mdates.DateFormatter('%m'))
    ax = axes[1]
    x = g.dropna(); x = x - x.mean(); n = len(x); amp = np.abs(np.fft.rfft(x.to_numpy() * np.hanning(n))) * 2 / (n / 2); fr = np.fft.rfftfreq(n, d=1.0)
    ax.plot(fr * 24, amp, color=C['derived'], lw=0.9)
    for name, per in (('M2', 12.4206), ('S2', 12.0), ('K1', 23.9345), ('O1', 25.8193)):
        ax.axvline(24 / per, color=C['grey'], lw=0.6, ls=':'); ax.text(24 / per, max(amp) * 0.95, name, rotation=90, va='top', ha='right', fontsize=7)
    ax.set_xlim(0, 4.2); ax.set_xlabel('Tần số (chu kỳ mỗi ngày)'); ax.set_ylabel('Biên độ phổ (m)')
    ax = axes[2]
    a = results('published/amplitudes_range_by_source_year_window.csv'); a = a[(a.year == 2018) & (a.window == 'year')]
    pts = D.gtsm_points().set_index('station')
    rows = [(p, float(a[a.source == f'GTSM_{p}_tide(TWL-surge)'].M2_amp_m.iloc[0])) for p in ['16651', '16652', '16653', '16657', '34933', '18519', '39086'] if not a[a.source == f'GTSM_{p}_tide(TWL-surge)'].empty]
    ax.bar([f'{p}\n{pts.loc[p, "lat"]:.2f}°N' for p, _ in rows], [v for _, v in rows], color=C['model']); ax.set_ylabel('Biên độ M2 (m)'); ax.set_xlabel('Điểm GTSM (vĩ độ)')
    panel_labels(axes, x=-0.09); fig.tight_layout()
    return fig
