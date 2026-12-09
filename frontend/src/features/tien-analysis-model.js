// Pure presentation helpers for the independent Sông Tiền analysis view (no DOM, no network).
export const STATION_PALETTE = [
  '#0f766e', '#dc2626', '#2563eb', '#d97706',
  '#7c3aed', '#0891b2', '#be185d', '#4d7c0f',
];

export const THRESHOLDS_G_L = [1.0, 4.0];

/**
 * Prepare T1..T12 monthly trend lines for selected Sông Tiền stations.
 * Missing months stay `null` in segments so gaps are never fabricated or bridged as 0.
 */
export function rfAllowed(data) {
  // RF lines are drawn only when the model predicts the same quantity as the selected statistic.
  return !data?.rf_status || data.rf_status.status === 'AVAILABLE';
}

const fmtNum = (v, d = 2) => (Number.isFinite(v) ? v.toLocaleString('vi-VN', { maximumFractionDigits: d }) : '—');
const QUALITY_TEXT = {
  read_once_unverified: 'đọc một lần, chưa xác minh',
  read_twice_verified_anomaly_flagged: 'đọc lại hai lần; nguồn có dấu hiệu bất thường',
  APP_DISPLAYED_UNVERIFIED: 'giá trị app hiển thị, chưa kiểm chứng',
};
const fmtDay = iso => (iso ? `${iso.slice(8, 10)}/${iso.slice(5, 7)}/${iso.slice(0, 4)}` : '—');

/** Tooltip lines for one observed monthly point: station, reporting day, g/L, source, measuring window. */
export function observedTooltipLines(line, pt, data) {
  const aggLabel = data?.month_aggregate_label || 'Cực đại tháng';
  const lines = [
    `${line.name} · Tháng ${pt.month} · ${line.chainage_km != null ? `${fmtNum(line.chainage_km, 2)} km từ cửa sông` : ''}`.replace(/ · $/, ''),
    `${aggLabel}: ${fmtNum(pt.max)} g/L (${pt.days} ngày có dữ liệu)`,
  ];
  if (!['bulletin_max', 'app_daily_max'].includes(data?.statistic)) lines.push(`Trung bình tháng: ${fmtNum(pt.avg)} g/L`);
  if (pt.max_day) lines.push(`Ngày báo cáo của giá trị lớn nhất: ${fmtDay(pt.max_day)}`);
  if (pt.source) lines.push(`Nguồn: ${pt.source}`);
  if (pt.window) lines.push(`Khoảng đo: ${pt.window}`);
  if (pt.quality) lines.push(`Kiểm tra: ${pt.quality.split(';').map(q => QUALITY_TEXT[q] || q).join('; ')}`);
  if (pt.evidence) lines.push(`Ảnh: ${pt.evidence}`);
  return lines;
}

export function monthlyChartSeries(data, selectedIds, metric = 'max', includeRf = false) {
  includeRf = includeRf && rfAllowed(data);
  const stations = data?.stations || [];
  const picked = stations.filter(s => selectedIds.includes(s.station_id));
  const obsField = metric === 'avg' ? 'obs_avg_g_l' : 'obs_max_g_l';
  const rfField = metric === 'avg' ? 'rf_avg_g_l' : 'rf_max_g_l';

  const series = [];
  let maxVal = 4.5;

  picked.forEach((st, idx) => {
    const color = STATION_PALETTE[idx % STATION_PALETTE.length];
    const obsPoints = (st.months || []).map(m => {
      const v = m[obsField];
      if (Number.isFinite(v) && v > maxVal) maxVal = v;
      return {
        month: m.month, label: m.label, value: Number.isFinite(v) ? v : null, days: m.obs_days || 0, max: m.obs_max_g_l, avg: m.obs_avg_g_l,
        max_day: m.obs_max_day || null, source: m.obs_max_source || null, window: m.obs_max_window || null, window_status: m.obs_max_window_status || null,
        evidence: m.obs_max_evidence || null, quality: m.obs_max_quality || null,
      };
    });
    series.push({
      station_id: st.station_id,
      name: st.name,
      chainage_km: st.chainage_km,
      color,
      kind: 'observed',
      points: obsPoints,
    });
    if (includeRf && st.has_rf) {
      const rfPoints = (st.months || []).map(m => {
        const v = m[rfField];
        if (Number.isFinite(v) && v > maxVal) maxVal = v;
        return { month: m.month, label: m.label, value: Number.isFinite(v) ? v : null, days: m.rf_days || 0, max: m.rf_max_g_l, avg: m.rf_avg_g_l };
      });
      series.push({
        station_id: st.station_id,
        name: `${st.name} (RF)`,
        chainage_km: st.chainage_km,
        color,
        kind: 'rf',
        points: rfPoints,
      });
    }
  });

  return {
    series,
    maxY: Number((maxVal * 1.1).toFixed(2)),
    thresholds: [...THRESHOLDS_G_L],
  };
}

/**
 * Prepare longitudinal chainage_km points for Sông Tiền (sorted from 0 km estuary mouth inland).
 */
export function profileChartSeries(data, metric = 'max') {
  const obsField = metric === 'avg' ? 'obs_avg_g_l' : 'obs_max_g_l';
  const rfField = metric === 'avg' ? 'rf_avg_g_l' : 'rf_max_g_l';
  const sorted = [...(data?.stations || [])].sort((a, b) => a.chainage_km - b.chainage_km);

  const observed = sorted
    .filter(s => Number.isFinite(s[obsField]))
    .map(s => ({ ...s, value: s[obsField] }));
  const rf = sorted
    .filter(s => Number.isFinite(s[rfField]))
    .map(s => ({ ...s, value: s[rfField] }));
  const simCurve = [...(data?.simulation_reference_curve || [])].sort((a, b) => a.chainage_km - b.chainage_km);

  const allVals = [
    ...observed.map(p => p.value),
    ...rf.map(p => p.value),
    ...simCurve.map(p => p.salinity_g_l),
  ].filter(Number.isFinite);
  const allKms = [
    ...sorted.map(s => s.chainage_km),
    ...simCurve.map(p => p.chainage_km),
  ].filter(Number.isFinite);

  return {
    stations: sorted,
    observed,
    rf,
    simCurve,
    maxKm: Math.max(75, ...(allKms.length ? allKms : [75])),
    maxY: Number((Math.max(4.5, ...(allVals.length ? allVals : [0])) * 1.1).toFixed(2)),
    thresholds: [...THRESHOLDS_G_L],
  };
}
