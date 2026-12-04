"""07 Temporal forecasting and 08 spatial interpolation figures, drawn from the stored evidence tables (nothing is retrained or re-scored)."""
import numpy as np
import pandas as pd

from common import A4_W, C, ROOT, figure, headroom, panel_labels, register

MON = ROOT / 'outputs/monthly_research/frozen_ec_remedies_20261108'
SPA = ROOT / 'outputs/spatial'
LIM_F = ('Đánh giá hồi cứu, các kỳ chồng lấn và đã được xem khi chọn phương án; không phải kiểm định mù trên EC mới. MAE/RMSE chỉ so sánh được trong cùng kỳ và cùng giao thức khóa EC.')


@register('FIG-FORECAST-001', '07_temporal_forecasting', title_vi='So sánh MAE và RMSE của các cấu hình dự báo EC tháng Mỹ Tho trong ba kỳ khóa EC', title_en='MAE and RMSE of monthly My Tho EC configurations over three frozen-EC periods',
          sources=['MRC EC Mỹ Tho', 'ERA5', 'MRC Kratie và Tân Châu'], priority=['CORE_THESIS'], chapter='Chương về dự báo EC tháng', keywords=['Random Forest', 'baseline', 'persistence', 'MAE', 'RMSE'],
          method='Đọc metrics.csv của frozen_ec_remedies_20261108 (cohort all, độ trễ EC 5 ngày). Mỗi thanh là một mô hình trong một kỳ khóa EC; không so điểm giữa các kỳ. Không huấn luyện lại.',
          meaning='Cho thấy khí tượng + thủy văn tốt hơn chỉ khí tượng ở cả ba kỳ nhưng giữ EC cuối (persistence) vẫn tốt hơn ở kỳ ngắn gần đây.', findings='RF khí tượng + thủy văn đạt MAE/RMSE 57,8/133,8; 16,6/31,2; 12,2/25,4 mS/m ở ba kỳ, thấp hơn RF chỉ khí tượng ở cả ba kỳ; thêm EC trạm lân cận không ổn định (tăng ở hai trong ba kỳ).',
          limits=LIM_F + ' Cách giữ EC cuối (persistence) đạt 10,8/16,5 mS/m ở kỳ 2022–2023, tốt hơn RF; baseline này nằm ở bộ đánh giá bổ sung (docs/research/frozen_ec_followup_2026-11-08.md), không có trong hình này. Đỉnh 692 mS/m (15/03/2020) vẫn bị dự báo thấp.', refs=[], inputs=['outputs/monthly_research/frozen_ec_remedies_20261108/metrics.csv'], origin='REUSED_DATA_NEW_PLOT')
def forecast_001(slide=False):
    d = pd.read_csv(MON / 'metrics.csv'); d = d[(d.cohort == 'all') & (d.ec_delay_days == 5)]
    exps = list(dict.fromkeys(d.experiment)); models = list(dict.fromkeys(d.model))
    pal = {'WeatherOnly': '#9aa5b1', 'WeatherHydrology': C['model'], 'WeatherNeighborEC': C['converted'], 'WeatherHydrologyNeighborEC': C['observed'], 'Persistence': C['surge']}
    fig, axes = figure(A4_W if not slide else 11, 3.0 if not slide else 4.6, ncols=2)
    for ax, col, lab in zip(axes, ('mae_mS_m', 'rmse_mS_m'), ('MAE (mS/m)', 'RMSE (mS/m)')):
        w = .8 / max(len(models), 1)
        for i, m in enumerate(models):
            v = [float(d[(d.experiment == e) & (d.model == m)][col].iloc[0]) if not d[(d.experiment == e) & (d.model == m)].empty else np.nan for e in exps]
            ax.bar(np.arange(len(exps)) + (i - (len(models) - 1) / 2) * w, v, w, color=pal.get(m, '#6b7785'), label=m)
        ax.set_xticks(range(len(exps))); ax.set_xticklabels([e.replace('gap_', '').replace('_', '–') for e in exps], fontsize=7); ax.set_ylabel(lab); ax.set_xlabel('Kỳ khóa EC')
    axes[0].legend(frameon=False, fontsize=6, loc='upper right'); headroom(axes[0], .15)
    panel_labels(axes); fig.tight_layout()
    return fig


@register('FIG-FORECAST-002', '07_temporal_forecasting', title_vi='EC Mỹ Tho thực tế và dự báo trong kỳ khóa EC 2019–2021', title_en='Observed and predicted My Tho EC in the 2019–2021 frozen-EC period', sources=['MRC EC Mỹ Tho', 'ERA5', 'MRC Kratie và Tân Châu'],
          priority=['CORE_THESIS', 'APPENDIX'], chapter='Chương về dự báo EC tháng', keywords=['đỉnh 692', 'bỏ sót', 'hồi cứu'],
          method='Đọc predictions.csv của frozen_ec_remedies_20261108, kỳ gap_2019_2021 (36 tháng, độ trễ 5 ngày). Đường nét mảnh là các cấu hình dự báo tại tháng mục tiêu; chấm đen là EC mẫu thực tế (mẫu thưa, không phải trung bình tháng).',
          meaning='Giữ lại trường hợp thất bại tiêu biểu: mọi cấu hình đều bỏ hụt đỉnh 692 mS/m tháng 03/2020.', findings='Dự báo cao nhất khoảng 240 mS/m so với thực tế 692 mS/m; sai số tập trung ở mùa khô.',
          limits=LIM_F + ' Mẫu 692 mS/m đã được chủ dự án xác nhận là đúng và không bị loại.', refs=[], inputs=['outputs/monthly_research/frozen_ec_remedies_20261108/predictions.csv'], origin='REUSED_DATA_NEW_PLOT')
def forecast_002(slide=False):
    d = pd.read_csv(MON / 'predictions.csv'); d = d[(d.experiment == 'gap_2019_2021') & (d.ec_delay_days == 5)].copy(); d['t'] = pd.to_datetime(d.target_month)
    fig, ax = figure(A4_W if not slide else 11, 3.0 if not slide else 4.4)
    pal = {'WeatherOnly': '#9aa5b1', 'WeatherHydrology': C['model'], 'WeatherNeighborEC': C['converted'], 'WeatherHydrologyNeighborEC': C['observed']}
    for m, col in pal.items():
        if m in d: ax.plot(d.t, d[m], color=col, lw=1.2, label=m)
    ax.plot(d.t, d.actual_mS_m, 'o', color='k', ms=3.2, label='EC thực tế (mẫu)')
    ax.set_ylabel('EC (mS/m)'); ax.set_xlabel('Tháng mục tiêu'); ax.legend(frameon=False, fontsize=6.2, ncol=2)
    top = d.loc[d.actual_mS_m.idxmax()]; ax.annotate(f'{top.actual_mS_m:.0f} mS/m', (top.t, top.actual_mS_m), xytext=(10, -2), textcoords='offset points', fontsize=7)
    fig.tight_layout()
    return fig


@register('FIG-SPATIAL-001', '08_spatial_interpolation', title_vi='Sai số nội suy theo phương pháp trên các mùa trong thử nghiệm B0', title_en='Interpolation error by method and season in the B0 benchmark', sources=['bản tin Tiền Giang, ODM, bộ EC hợp nhất'],
          priority=['CORE_THESIS'], chapter='Chương về nội suy dọc sông', keywords=['B0', 'IDW', 'tuyến tính', 'láng giềng gần nhất', 'MAE'],
          method='Đọc metrics_by_season.csv của spatial_b0_20261201 (tập con base, phạm vi COMMON_4_METHODS): MAE theo phương pháp NN_NET, LIN_NET, IDW_NET, IDW_EUC và theo mùa. Cùng một tập ca cho mọi phương pháp.',
          meaning='So sánh các phương pháp nội suy trên cùng tập ca (MAE) và độ phủ của từng phương pháp (tỷ lệ ca có giá trị).', findings='Tuyến tính theo mạng (LIN_NET) có MAE thấp nhất ở tập chung 383 ca (251,6 mS/m, kiểu at_07h) nhưng chỉ cho giá trị khi có neo hai phía (độ phủ thấp); sai số rất lớn so với ngưỡng cảnh báo (100–150 mS/m). APP là phương pháp tham chiếu của ứng dụng, khác bản chất dữ liệu, không so trực tiếp.',
          limits='Thử nghiệm B0 là kiểm chứng bỏ-một-trạm trên số liệu bản tin 2024–2026 với tọa độ trạm ở bản đã duyệt; không phải kiểm định trong sông cho từng cống; không thay đổi tài sản đã khóa.', refs=[], inputs=['outputs/spatial/spatial_b0_20261201/metrics_by_season.csv'], origin='REUSED_DATA_NEW_PLOT')
def spatial_001(slide=False):
    d = pd.read_csv(SPA / 'spatial_b0_20261201/metrics_by_season.csv'); d = d[(d.subset == 'base') & (d.scope == 'COMMON_4_METHODS') & (d.type == 'at_07h')]
    seasons = list(dict.fromkeys(d.season)); methods = list(dict.fromkeys(d.method))
    pal = {'NN_NET': '#9aa5b1', 'LIN_NET': C['model'], 'IDW_NET': C['converted'], 'IDW_EUC': C['fes']}
    fig, axes = figure(A4_W if not slide else 11, 3.0 if not slide else 4.6, ncols=2)
    w = .8 / max(len(methods), 1)
    for i, m in enumerate(methods):
        v = [float(d[(d.season == s) & (d.method == m)].mae.iloc[0]) if not d[(d.season == s) & (d.method == m)].empty else np.nan for s in seasons]
        axes[0].bar(np.arange(len(seasons)) + (i - (len(methods) - 1) / 2) * w, v, w, color=pal.get(m, '#6b7785'), label=m)
        n = [float(d[(d.season == s) & (d.method == m)].coverage.iloc[0]) if not d[(d.season == s) & (d.method == m)].empty else np.nan for s in seasons]
        axes[1].bar(np.arange(len(seasons)) + (i - (len(methods) - 1) / 2) * w, n, w, color=pal.get(m, '#6b7785'))
    for ax in axes:
        ax.set_xticks(range(len(seasons))); ax.set_xticklabels(seasons, fontsize=7)
    axes[0].set_ylabel('MAE (mS/m)'); axes[1].set_ylabel('Tỷ lệ ca có giá trị nội suy (độ phủ)'); axes[1].set_ylim(0, 1.05); axes[0].legend(frameon=False, fontsize=6.5); panel_labels(axes); fig.tight_layout()
    return fig


@register('FIG-SPATIAL-002', '08_spatial_interpolation', title_vi='Sai số nội suy theo mật độ neo và theo khoảng cách tới neo gần nhất', title_en='Interpolation error versus anchor density and nearest-anchor distance', sources=['bản tin Tiền Giang, ODM, bộ EC hợp nhất'],
          priority=['CORE_THESIS', 'DEFENSE'], chapter='Chương về nội suy dọc sông', keywords=['mật độ neo', 'khoảng cách', 'miền hỗ trợ'],
          method='(a) density_curve.csv: MAE trung bình theo số neo m dùng (kiểu at_07h). (b) error_by_distance.csv: MAE theo khoảng cách mạng tới neo gần nhất. Điểm trống nghĩa là phương pháp không đưa ra giá trị (ngoài miền hỗ trợ), không phải sai số bằng 0.',
          meaning='Cho thấy sai số giảm khi có thêm neo và tăng theo khoảng cách; phương pháp tuyến tính không có giá trị khi thiếu neo hai phía.', findings='Phương pháp tuyến tính theo mạng chỉ có giá trị khi có neo hai phía; độ phủ thấp ở khoảng cách lớn.',
          limits='Chỉ số theo ca bỏ-một-trạm với tọa độ đã duyệt; số ca nhỏ ở các nhóm cuối; không suy ra EC tại cống.', refs=[], inputs=['outputs/spatial/spatial_b0_20261201/density_curve.csv', 'outputs/spatial/spatial_b0_20261201/error_by_distance.csv'], origin='REUSED_DATA_NEW_PLOT')
def spatial_002(slide=False):
    dc = pd.read_csv(SPA / 'spatial_b0_20261201/density_curve.csv'); dc = dc[dc.type == 'at_07h']; dc['m'] = pd.to_numeric(dc.m_anchors, errors='coerce')
    ed = pd.read_csv(SPA / 'spatial_b0_20261201/error_by_distance.csv'); ed = ed[ed.type == 'at_07h']
    pal = {'NN_NET': '#9aa5b1', 'LIN_NET': C['model'], 'IDW_NET': C['converted'], 'IDW_EUC': C['fes']}
    fig, axes = figure(A4_W if not slide else 11, 3.0 if not slide else 4.6, ncols=2)
    for m, g in dc.groupby('method'):
        g = g.dropna(subset=['m']).sort_values('m'); axes[0].plot(g.m, g.mae_case_mean, 'o-', ms=3, lw=1.2, color=pal.get(m, '#6b7785'), label=m)
    axes[0].set_xlabel('Số neo được dùng'); axes[0].set_ylabel('MAE trung bình theo ca (mS/m)'); axes[0].legend(frameon=False, fontsize=6.3)
    order = ['0-5', '5-10', '10-20', '>20', 'NO_ROUTE_ANCHOR']
    present = set(ed.nn_network_km_bin.astype(str)); bins = [b for b in order if b in present] + sorted(present - set(order))
    methods = list(dict.fromkeys(ed.method)); w = .8 / max(len(methods), 1)
    for i, m in enumerate(methods):
        g = ed[ed.method == m]
        v = [float(g[g.nn_network_km_bin.astype(str) == b].mae.iloc[0]) if not g[g.nn_network_km_bin.astype(str) == b].empty else np.nan for b in bins]
        axes[1].bar(np.arange(len(bins)) + (i - (len(methods) - 1) / 2) * w, v, w, color=pal.get(m, '#6b7785'))
    axes[1].set_xticks(range(len(bins))); axes[1].set_xticklabels([b.replace('NO_ROUTE_ANCHOR', 'không có neo trên tuyến') for b in bins], fontsize=6.5)
    axes[1].set_xlabel('Khoảng cách mạng tới neo gần nhất (km)'); axes[1].set_ylabel('MAE (mS/m); cột trống = không có giá trị')
    panel_labels(axes); fig.tight_layout()
    return fig
