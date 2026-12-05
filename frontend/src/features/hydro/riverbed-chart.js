/** Along-route bed-elevation statistics per 1 km bin. Bars show p05..p95 and the median tick; the
 *  median is never joined into a line, so the picture cannot be read as a measured channel shape. */

export const FLAG_LABEL = {
  NO_DATA: 'Không có điểm khảo sát trong bin',
  LOW_DENSITY: 'Mật độ thấp (dưới 20 điểm mỗi km)',
  BRANCH_AMBIGUITY_RISK: 'Nguy cơ gắn nhầm nhánh (hơn 20 % điểm gần nhánh khác)',
  NARROW_SWATH: 'Dải khảo sát hẹp (dưới 300 m)',
  CROSS_CHANNEL_WINDOW_CANDIDATE: 'Có cửa sổ 50 m phủ ngang liên tục (ứng viên, chưa kiểm chứng là mặt cắt ngang)',
  LINK_DISTANCE_LARGE: 'Khoảng cách liên kết tới đường GRIT lớn (trên 400 m)',
};

const SVG = 'http://www.w3.org/2000/svg';
const nf = new Intl.NumberFormat('vi-VN', { maximumFractionDigits: 2, minimumFractionDigits: 2 });
const nf0 = new Intl.NumberFormat('vi-VN', { maximumFractionDigits: 0 });

export function niceStep(span, target = 5) {
  const raw = span / target;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const norm = raw / mag;
  return (norm >= 5 ? 5 : norm >= 2 ? 2 : 1) * mag;
}

export function barClass(flags) {
  if (flags.includes('NO_DATA')) return 'nodata';
  if (flags.includes('BRANCH_AMBIGUITY_RISK')) return 'ambiguous';
  if (flags.includes('LOW_DENSITY') || flags.includes('LINK_DISTANCE_LARGE')) return 'sparse';
  return 'ok';
}

/** Pure layout: pixel geometry for every bin, so tests and drawing share one source of truth. */
export function layoutProfile(bins, range, { width = 900, height = 430, densityHeight = 80 } = {}) {
  const margin = { left: 62, right: 16, top: 30, bottom: 56, gap: 24 };
  const mainH = height - densityHeight - margin.gap - margin.top - margin.bottom;
  const plotW = width - margin.left - margin.right;
  const from = range.from_km, to = range.to_km;
  const xOf = km => margin.left + (km - from) / (to - from) * plotW;
  const withData = bins.filter(b => b.points > 0 && Number.isFinite(b.z_min));
  const lows = withData.map(b => b.z_min), highs = withData.map(b => b.z_p95);
  let zMin = withData.length ? Math.min(...lows) : -10, zMax = withData.length ? Math.max(...highs) : 0;
  if (zMax - zMin < 1) { zMin -= 0.5; zMax += 0.5; }
  const step = niceStep(zMax - zMin);
  const yLo = Math.floor(zMin / step) * step, yHi = Math.ceil(zMax / step) * step;
  const yOf = z => margin.top + (yHi - z) / (yHi - yLo) * mainH;
  const yTicks = [];
  for (let v = yLo; v <= yHi + 1e-9; v += step) yTicks.push({ value: Number(v.toFixed(6)), y: yOf(v) });
  const maxPts = Math.max(LOW_DENSITY_REF * 2, ...bins.map(b => b.points || 0));
  const dTop = margin.top + mainH + margin.gap;
  const dOf = p => dTop + densityHeight - Math.min(p, maxPts) / maxPts * densityHeight;
  // PANGAEA can hold several GRIT lines (side channels) in one km: they sit side by side, never averaged together
  const perSlot = {}, seen = {};
  for (const b of bins) perSlot[b.chainage_from_km] = (perSlot[b.chainage_from_km] || 0) + 1;
  const bars = bins.map(b => {
    const n = perSlot[b.chainage_from_km], idx = seen[b.chainage_from_km] = (seen[b.chainage_from_km] ?? -1) + 1;
    const full0 = xOf(Math.max(b.chainage_from_km, from)), full1 = xOf(Math.min(b.chainage_to_km, to));
    const x0 = full0 + (full1 - full0) * idx / n, x1 = full0 + (full1 - full0) * (idx + 1) / n;
    const w = Math.max(x1 - x0, 1);
    const has = b.points > 0 && Number.isFinite(b.z_median);
    return {
      bin: b, cls: barClass(b.flags), x: x0, w, has,
      yMin: has ? yOf(b.z_min) : null, yP05: has ? yOf(b.z_p05) : null, yMed: has ? yOf(b.z_median) : null, yP95: has ? yOf(b.z_p95) : null,
      density: { y: dOf(b.points || 0), h: dTop + densityHeight - dOf(b.points || 0) },
    };
  });
  const xStep = niceStep(to - from, 8);
  const xTicks = [];
  for (let v = Math.ceil(from / xStep) * xStep; v <= to + 1e-9; v += xStep) xTicks.push({ value: Number(v.toFixed(6)), x: xOf(v) });
  return { width, height, margin, mainH, plotW, dTop, densityHeight, maxPts, yTicks, xTicks, bars, xOf, yOf, thresholdY: dOf(LOW_DENSITY_REF), range: { from, to }, z: { lo: yLo, hi: yHi } };
}
const LOW_DENSITY_REF = 20;

export function binAtChainage(bins, km) {
  return bins.find(b => b.chainage_from_km <= km && km < b.chainage_to_km) || null;
}

export function describeBin(bin, source) {
  if (!bin) return null;
  const rows = [['Khoảng cách dọc sông từ cửa biển', `${nf.format(bin.chainage_from_km)} – ${nf.format(bin.chainage_to_km)} km`]];
  rows.push(['Số điểm khảo sát', bin.points > 0 ? nf0.format(bin.points) : '0 (không có)']);
  if (bin.points > 0) {
    rows.push([`Cao trình thấp nhất (${source.datum})`, `${nf.format(bin.z_min)} ${source.unit}`]);
    rows.push(['Phân vị 5 % – trung vị – 95 %', `${nf.format(bin.z_p05)} · ${nf.format(bin.z_median)} · ${nf.format(bin.z_p95)} ${source.unit}`]);
    if (Number.isFinite(bin.z_max)) rows.push(['Cao trình cao nhất', `${nf.format(bin.z_max)} ${source.unit}`]);
    if (Number.isFinite(bin.lateral_span_m)) rows.push(['Bề rộng dải khảo sát (p05–p95 độ lệch ngang)', `${nf0.format(bin.lateral_span_m)} m`]);
    if (Number.isFinite(bin.branch_ambiguity_share)) rows.push(['Điểm có thể thuộc nhánh khác', `${nf.format(bin.branch_ambiguity_share * 100)} %`]);
    if (Number.isFinite(bin.link_distance_median_m)) rows.push(['Khoảng cách liên kết tới đường GRIT (trung vị)', `${nf0.format(bin.link_distance_median_m)} m`]);
    if (bin.grit_name) rows.push(['Đường GRIT', `${bin.grit_name} (${bin.grit_gid})`]);
  }
  const [lon, lat] = bin.lon_lat || [];
  if (Number.isFinite(lon)) rows.push([bin.lon_lat_meaning ? 'Tọa độ (điểm thấp nhất của đoạn khảo sát)' : 'Tọa độ tâm đoạn khảo sát trên tuyến', `${lat.toFixed(5)}° N, ${lon.toFixed(5)}° E`]);
  rows.push(['Nguồn · năm khảo sát', `${source.label} · ${source.survey_year}`]);
  rows.push(['Đơn vị · datum', `${source.unit} · ${source.datum}`]);
  return { rows, flags: bin.flags.map(f => FLAG_LABEL[f] || f) };
}

function el(tag, attrs = {}, text) {
  const n = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, String(v));
  if (text !== undefined) n.textContent = text;
  return n;
}

export function drawProfile(container, profile, { onSelect, selectedKm = null, markers = [] } = {}) {
  container.replaceChildren();
  const L = layoutProfile(profile.bins, profile.range);
  const svg = el('svg', { viewBox: `0 0 ${L.width} ${L.height}`, role: 'group', tabindex: 0,
    'aria-label': `Cao trình đáy dọc tuyến ${profile.route_label || profile.route}, nguồn ${profile.source.label}, datum ${profile.source.datum}. Mũi tên trái phải để chọn bin.` });
  svg.classList.add('hydro-chart');
  const { margin } = L;
  for (const t of L.yTicks) {
    svg.append(el('line', { x1: margin.left, x2: L.width - margin.right, y1: t.y, y2: t.y, class: 'grid' }));
    svg.append(el('text', { x: margin.left - 6, y: t.y + 4, 'text-anchor': 'end', class: 'tick' }, nf.format(t.value)));
  }
  svg.append(el('text', { x: 4, y: 14, class: 'axis-title' }, `Cao trình đáy (${profile.source.unit}, ${profile.source.datum})`));
  for (const t of L.xTicks) {
    svg.append(el('line', { x1: t.x, x2: t.x, y1: margin.top, y2: margin.top + L.mainH, class: 'grid light' }));
    svg.append(el('text', { x: t.x, y: L.dTop + L.densityHeight + 18, 'text-anchor': 'middle', class: 'tick' }, nf0.format(t.value)));
  }
  svg.append(el('text', { x: margin.left + L.plotW / 2, y: L.height - 8, 'text-anchor': 'middle', class: 'axis-title' }, 'Khoảng cách dọc sông từ cửa biển (km)'));
  for (const g of profile.gaps || []) {
    const x0 = L.xOf(Math.max(g.from_km, L.range.from)), x1 = L.xOf(Math.min(g.to_km, L.range.to));
    if (x1 > x0) svg.append(el('rect', { x: x0, y: margin.top, width: x1 - x0, height: L.mainH, class: 'gap' }));
  }
  const bars = el('g');
  for (const b of L.bars) {
    const g = el('g', { class: `bin ${b.cls}${selectedKm !== null && b.bin.chainage_from_km <= selectedKm && selectedKm < b.bin.chainage_to_km ? ' selected' : ''}`, 'data-km': b.bin.chainage_from_km });
    const cx = b.x + b.w / 2;
    const bw = Math.max(b.w * 0.72, 1);
    if (b.has) {
      g.append(el('line', { x1: cx, x2: cx, y1: b.yMin, y2: b.yP95, class: 'whisker' }));
      g.append(el('rect', { x: cx - bw / 2, y: Math.min(b.yP05, b.yP95), width: bw, height: Math.max(Math.abs(b.yP05 - b.yP95), 1.5), class: 'box' }));
      g.append(el('line', { x1: cx - bw / 2, x2: cx + bw / 2, y1: b.yMed, y2: b.yMed, class: 'median' }));
    }
    g.append(el('rect', { x: b.x, y: margin.top, width: b.w, height: L.mainH, class: 'hit' }));
    g.append(el('rect', { x: cx - bw / 2, y: b.density.y, width: bw, height: Math.max(b.density.h, 0), class: 'density' }));
    g.append(el('title', {}, `${nf.format(b.bin.chainage_from_km)}–${nf.format(b.bin.chainage_to_km)} km · ${nf0.format(b.bin.points)} điểm${b.has ? ` · trung vị ${nf.format(b.bin.z_median)} ${profile.source.unit}` : ''}${b.bin.flags.length ? ' · ' + b.bin.flags.map(f => FLAG_LABEL[f] || f).join('; ') : ''}`));
    g.addEventListener('click', () => onSelect?.(b.bin.chainage_from_km + 0.5));
    bars.append(g);
  }
  svg.append(bars);
  for (const mk of markers) {   // vertical reference lines (e.g. salinity anchors of a chosen day); labels only, no values are interpolated
    if (mk.km < L.range.from || mk.km > L.range.to) continue;
    svg.append(el('line', { x1: L.xOf(mk.km), x2: L.xOf(mk.km), y1: margin.top, y2: margin.top + L.mainH, class: 'marker' }));
    svg.append(el('text', { x: L.xOf(mk.km) + 3, y: margin.top + 10 + (mk.row || 0) * 11, class: 'tick marker-label' }, mk.label));
  }
  svg.append(el('line', { x1: margin.left, x2: L.width - margin.right, y1: L.thresholdY, y2: L.thresholdY, class: 'threshold' }));
  svg.append(el('text', { x: L.width - margin.right, y: L.thresholdY - 3, 'text-anchor': 'end', class: 'tick' }, 'ngưỡng 20 điểm/km'));
  svg.append(el('text', { x: 4, y: L.dTop + 10, class: 'axis-title' }, 'Điểm/km'));
  svg.append(el('line', { x1: margin.left, x2: L.width - margin.right, y1: L.dTop + L.densityHeight, y2: L.dTop + L.densityHeight, class: 'grid' }));
  svg.addEventListener('keydown', event => {
    if (!['ArrowLeft', 'ArrowRight'].includes(event.key) || !profile.bins.length) return;
    event.preventDefault();
    const cur = selectedKm === null ? (event.key === 'ArrowRight' ? profile.bins[0].chainage_from_km - 1 : profile.bins.at(-1).chainage_to_km) : selectedKm;
    const next = Math.min(Math.max(cur + (event.key === 'ArrowRight' ? 1 : -1), profile.bins[0].chainage_from_km + 0.5), profile.bins.at(-1).chainage_from_km + 0.5);
    onSelect?.(Math.floor(next) + 0.5);
  });
  container.append(svg);
  return L;
}
