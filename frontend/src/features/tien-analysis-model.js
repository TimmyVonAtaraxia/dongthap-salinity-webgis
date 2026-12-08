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
export function monthlyChartSeries(data, selectedIds, metric = 'max', includeRf = false) {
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
      return { month: m.month, label: m.label, value: Number.isFinite(v) ? v : null, days: m.obs_days || 0, max: m.obs_max_g_l, avg: m.obs_avg_g_l };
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
