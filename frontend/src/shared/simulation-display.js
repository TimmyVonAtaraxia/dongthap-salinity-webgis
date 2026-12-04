export function formatWater(ec, unit = 'ec', salinity) {
  if (ec == null || !Number.isFinite(Number(ec))) return '—';
  const value = unit === 'salinity' ? (salinity == null ? Number(ec) * 0.0064 : Number(salinity)) : Number(ec);
  if (!Number.isFinite(value)) return '—';
  const formatted = value.toLocaleString('vi-VN', { maximumFractionDigits: unit === 'salinity' ? 3 : 2 });
  return unit === 'salinity' ? `${formatted} g/L (ước tính; ${Number(ec).toLocaleString('vi-VN', { maximumFractionDigits: 2 })} mS/m)` : `${formatted} mS/m`;
}

export function salinityColor(ec) {
  const salinity = Number(ec) * 0.0064;
  if (!Number.isFinite(salinity)) return '#64748b';
  const stops = [[0, [6, 182, 212]], [1, [16, 185, 129]], [4, [245, 158, 11]], [6, [239, 68, 68]], [8, [190, 18, 60]]];
  const index = stops.findIndex(([value]) => salinity <= value);
  if (index <= 0) return index < 0 ? '#be123c' : '#06b6d4';
  const [low, a] = stops[index - 1], [high, b] = stops[index];
  const t = (salinity - low) / (high - low);
  return `rgb(${a.map((value, i) => Math.round(value + (b[i] - value) * t)).join(',')})`;
}

// Absolute EC scale for the river; independent of the user's warning thresholds at stations.
export function ecRiverColor(ec) {
  if (!Number.isFinite(ec) || ec<0) return '#94a3b8';
  const stops=[[0,[6,182,212]],[156.25,[16,185,129]],[625,[245,158,11]],[937.5,[239,68,68]],[1250,[190,18,60]]];
  const i=stops.findIndex(([v])=>ec<=v);
  if (i===0) return '#06b6d4';
  if (i<0) return '#be123c';
  const [lo,a]=stops[i-1], [hi,b]=stops[i], fraction=(ec-lo)/(hi-lo);
  return `rgb(${a.map((v,j)=>Math.round(v+fraction*(b[j]-v))).join(',')})`;
}

export function advisoryColor(gate) {
  // A gate without a verified river link has no EC estimate and must never look like a risk level.
  if (gate.advisory_code === 'NO_ESTIMATE' || (gate.ec_status === 'NO_ESTIMATE' && gate.simulated_outside_ec_mS_m == null)) return '#94a3b8';
  if (['#10b981', '#f59e0b', '#ef4444'].includes(gate.advisory_color)) return gate.advisory_color;
  return gate.advisory_color === 'green' || gate.simulated_gate_state === 'OPEN_INTAKE' ? '#10b981'
    : gate.advisory_color === 'amber' || gate.simulated_gate_state === 'CAUTION_TRANSITION' ? '#f59e0b' : '#ef4444';
}

export function estuaryFitNote(frame) {
  const fit = frame?.assumptions;
  if (frame?.overlayMetadata || !fit?.estuary_boundary_applied ||
      fit.estuary_calibration_source !== 'ODM_PERIOD_MAX') return null;
  const wet = fit.estuary_fit_wet_pairs === 0
    ? 'Không có cặp mùa mưa để hiệu chuẩn.' : `Có ${fit.estuary_fit_wet_pairs} cặp mùa mưa.`;
  return `Biên Cửa Tiểu v2 được hiệu chuẩn thử trên ${fit.estuary_fit_pairs} cặp tháng dùng độ mặn max kỳ ODM tại Vàm Kênh. ${wet}`;
}
