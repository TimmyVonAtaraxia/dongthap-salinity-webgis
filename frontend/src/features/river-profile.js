import { fmtSalinity, fmtEc } from '../shared/format.js';
import { advisoryColor, formatWater } from '../shared/simulation-display.js';
import { MY_THUAN_KM } from '../shared/river-interpolation.js';
import { frameMoment, quantityLabel } from './map-reading.js';

const LENGTH_KM = 175;
const validChainage = value => Number.isFinite(value) && value >= 0 && value <= LENGTH_KM;
export function riverProfileData(frame, unit = 'ec') {
  const convert = value => unit === 'salinity' ? value * 0.0064 : value;
  const samples = new Map();
  for (const feature of frame?.river_segments || []) {
    const p = feature.properties || {};
    for (const [km, ec] of [[p.chainage_start_km, p.start_ec_mS_m], [p.chainage_km, p.ec_mS_m], [p.chainage_end_km, p.end_ec_mS_m]]) {
      if (validChainage(km) && Number.isFinite(ec) && ec >= 0) samples.set(km, convert(ec));
    }
    for (const stop of p.ec_stops || []) {
      const km = p.chainage_start_km + (p.chainage_end_km - p.chainage_start_km) * stop.fraction;
      if (validChainage(km) && Number.isFinite(stop.ec_mS_m) && stop.ec_mS_m >= 0) samples.set(km, convert(stop.ec_mS_m));
    }
  }
  const points = [...samples].sort((a, b) => a[0] - b[0]);
  const thresholds = [frame?.thresholds?.open_below_ec_ms_m, frame?.thresholds?.close_at_or_above_ec_ms_m]
    .filter(value => Number.isFinite(value) && value >= 0).map(convert);
  const laneEnds = [];
  const gates = [...(frame?.gates || [])].filter(gate => validChainage(gate.chainage_km))
    .sort((a, b) => a.chainage_km - b.chainage_km || String(a.gate_code).localeCompare(String(b.gate_code)))
    .map(gate => {
      let lane = laneEnds.findIndex(end => gate.chainage_km - end >= 3);
      if (lane < 0) lane = laneEnds.length;
      laneEnds[lane] = gate.chainage_km;
      return { gate, x: gate.chainage_km / LENGTH_KM, lane };
    });
  const fronts = [];
  thresholds.forEach((threshold, index) => {
    const seen = new Set();
    for (let i = 1; i < points.length; i += 1) {
      const [startKm, startValue] = points[i - 1], [endKm, endValue] = points[i];
      if (startValue === endValue) continue;
      const ratio = (threshold - startValue) / (endValue - startValue);
      if (ratio < 0 || ratio > 1) continue;
      const chainage_km = startKm + ratio * (endKm - startKm);
      const key = chainage_km.toFixed(6);
      if (seen.has(key)) continue;
      seen.add(key);
      fronts.push({ chainage_km, threshold, level: index === 0 ? 'caution' : 'risk' });
    }
  });
  return { points, thresholds, gates, fronts, lanes: laneEnds.length,
    max: Math.max(1e-6, ...points.map(point => point[1]), ...thresholds) * 1.08,
    unit: unit === 'salinity' ? 'g/L' : 'mS/m', extent: [0, LENGTH_KM] };
}

/** Day mode: one line of (chainage, value) pieces per river system, plus the anchors that support them. Pure. */
export function dailyProfileData(frame, unit = 'ec') {
  const convert = value => value == null ? null : unit === 'salinity' ? value * 0.0064 : value;
  const systems = (frame?.routes || []).map(route => {
    const pieces = (frame.strict_segments || []).map(f => f.properties || {}).filter(p => p.system === route.route_id)
      .map(p => ({ km: p.chainage_km, value: convert(p.ec_mS_m), basis: p.value_basis || 'OBSERVED', pair: `${p.left_anchor?.station}>${p.right_anchor?.station}` }))
      .sort((a, b) => a.km - b.km);
    const used = new Set((frame.strict_segments || []).filter(f => f.properties?.system === route.route_id).flatMap(f => [f.properties.left_anchor?.station, f.properties.right_anchor?.station]));
    const anchors = (route.anchors || []).filter(a => used.has(a.station)).map(a => ({ km: a.chainage_km, value: convert(a.ec_mS_m), basis: a.value_basis || 'OBSERVED', station: a.station, name: a.name || a.station }));
    return { id: route.route_id, label: route.label, pieces, anchors };
  }).filter(system => system.anchors.length);
  const values = systems.flatMap(s => [...s.pieces, ...s.anchors]).map(p => p.value).filter(Number.isFinite);
  return { systems, unit: unit === 'salinity' ? 'g/L' : 'mS/m', max: values.length ? Math.max(...values) * 1.1 || 1 : null };
}

export function profileSelectionDetail(gate_code, interaction = 'activate') {
  return { gate_code, focus: true, source: 'profile', interaction };
}

export function createRiverProfile(host) {
  let frame = null, unit = 'ec', selected = null, hoverTimer = null, interpolationVisible = true;
  const doc = host.ownerDocument;
  const win = doc.defaultView;
  const svgNode = (name, attributes = {}) => {
    const element = doc.createElementNS('http://www.w3.org/2000/svg', name);
    for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, String(value));
    return element;
  };
  function highlight() {
    for (const element of host.querySelectorAll('[data-gate-code]')) {
      const active = element.dataset.gateCode === selected;
      element.classList.toggle('is-selected', active);
      element.setAttribute('aria-pressed', String(active));
      if (element.tagName.toLowerCase() === 'circle') {
        element.setAttribute('stroke', active ? '#0f172a' : '#fff');
        element.setAttribute('stroke-width', active ? '2' : '0.6');
      }
    }
  }
  function select(code, interaction = 'activate') {
    clearTimeout(hoverTimer);
    selected = code;
    highlight();
    win.dispatchEvent(new win.CustomEvent('workspace:select-simulation-gate', { detail: profileSelectionDetail(code, interaction) }));
  }
  function bind(element, gate) {
    element.dataset.gateCode = gate.gate_code;
    element.addEventListener('click', () => select(gate.gate_code));
    element.addEventListener('pointerenter', () => {
      clearTimeout(hoverTimer);
      hoverTimer = setTimeout(() => select(gate.gate_code, 'hover'), 150);
    });
    element.addEventListener('pointerleave', () => clearTimeout(hoverTimer));
  }
  function renderDay() {
    const data = dailyProfileData(frame, unit);
    const header = doc.createElement('div');
    header.className = 'river-profile-header';
    header.textContent = `Cắt dọc ${quantityLabel(unit)} · ${frameMoment(frame)} · ${data.unit} · ● điểm quan trắc · ○ điểm mô hình · đường: nội suy ước lượng`;
    host.append(header);
    if (!interpolationVisible || !data.systems.length) { const none = doc.createElement('p'); none.textContent = !interpolationVisible ? 'Nội suy đang tắt. Bật Nội suy để xem biểu đồ của đoạn trên bản đồ.' : `Chưa đủ trạm ${quantityLabel(unit)} hợp lệ trên cùng tuyến để vẽ cắt dọc.`; host.append(none); return; }
    for (const system of data.systems) {
      const caption = doc.createElement('div');
      const known = system.anchors.filter(a => Number.isFinite(a.value)).length;
      caption.textContent = `${system.label}: ${system.anchors.length} trạm dùng nội suy${known < system.anchors.length ? ` · ${system.anchors.length - known} giá trị hạn chế công bố` : ''}${system.pieces.length ? '' : ' · chưa đủ hai trạm để nội suy'}`;
      host.append(caption);
      const stationList = doc.createElement('p'); stationList.className = 'profile-station-labels';
      stationList.textContent = system.anchors.map(a => `${a.basis === 'MODEL' ? '○' : '●'} ${a.name}: ${Number.isFinite(a.value) ? `${data.unit === 'g/L' ? fmtSalinity(a.value) : fmtEc(a.value)} ${data.unit}` : 'giá trị hạn chế công bố'}`).join(' · ');
      host.append(stationList);
      if (!system.pieces.some(p => Number.isFinite(p.value))) { const notice = doc.createElement('p'); notice.textContent = 'Đoạn nét tím trên bản đồ chỉ có hình học; giá trị hạn chế công bố nên không vẽ đường EC trên biểu đồ.'; host.append(notice); continue; }
      const top = data.max || 1;          // with every value withheld the anchors are still shown, grey, on the baseline
      const kms = [...system.anchors, ...system.pieces].map(p => p.km);
      const low = Math.min(...kms), span = Math.max(...kms) - low || 1;
      const x = km => 8 + (km - low) / span * 984, y = value => 52 - value / top * 46;
      const svg = svgNode('svg', { viewBox: '0 0 1000 100', height: 100, width: '100%', preserveAspectRatio: 'none', class: 'river-profile-chart', role: 'img', 'aria-label': `${system.label}, ${frameMoment(frame)}, ${data.unit}, km ${low.toFixed(1)} đến ${(low + span).toFixed(1)}` });
      // a line only joins pieces of the same anchor pair; gaps stay empty
      const runs = new Map();
      for (const piece of system.pieces) if (Number.isFinite(piece.value)) runs.set(piece.pair, [...(runs.get(piece.pair) || []), piece]);
      for (const run of runs.values()) svg.append(svgNode('polyline', { points: run.map(p => `${x(p.km)},${y(p.value)}`).join(' '), fill: 'none', stroke: '#0891b2', 'stroke-width': 2, 'stroke-dasharray': run[0].basis === 'OBSERVED' ? 'none' : '6 4' }));
      for (const [index, anchor] of system.anchors.entries()) {
        const dot = svgNode('circle', { cx: x(anchor.km), cy: Number.isFinite(anchor.value) ? y(anchor.value) : 52, r: 4, fill: anchor.basis === 'MODEL' ? '#fff' : Number.isFinite(anchor.value) ? '#0f4c5c' : '#94a3b8', stroke: '#0f4c5c', 'stroke-width': 1.5 });
        const title = svgNode('title'); title.textContent = `${anchor.name} · km ${anchor.km.toFixed(1)} · ${Number.isFinite(anchor.value) ? `${anchor.value.toFixed(2)} ${data.unit}` : 'không công khai'}`; dot.append(title); svg.append(dot);
        const label = svgNode('text', { x:x(anchor.km), y:72 + index % 2 * 17, 'font-size':15,
          'text-anchor': index === 0 ? 'start' : index === system.anchors.length - 1 ? 'end' : 'middle', fill:'#163543' });
        label.textContent = anchor.name; svg.append(label);
      }
      for (const [km, side] of [[low, 'start'], [low + span, 'end']]) {
        const label = svgNode('text', { x: x(km), y: 99, 'text-anchor': side, 'font-size': 11, fill: '#475569' }); label.textContent = `km ${km.toFixed(0)}`; svg.append(label);
      }
      host.append(svg);
    }
  }
  function render() {
    clearTimeout(hoverTimer);
    host.replaceChildren();
    host.hidden = !frame;
    if (!frame) return;
    if (frame.observation_date) { renderDay(); return; }
    const data = riverProfileData(frame, unit);
    const header = doc.createElement('div');
    header.className = 'river-profile-header';
    header.textContent = `Dọc sông Tiền · ${data.unit}${unit === 'salinity' ? ' ước tính' : ''} · SIMULATION · ${frame.year_month} · ${data.gates.length} cống`;
    const svg = svgNode('svg', { viewBox: '0 0 1000 56', height: 56, width: '100%', preserveAspectRatio: 'none', class: 'river-profile-chart', role: 'group', 'aria-label': 'Hồ sơ mô phỏng EC dọc 175 km sông Tiền; chọn cống để xem trên bản đồ' });
    const x = km => 8 + km / LENGTH_KM * 984;
    const y = value => 40 - value / data.max * 36;
    data.thresholds.forEach((value, index) => {
      const line = svgNode('line', { x1: 8, x2: 992, y1: y(value), y2: y(value), stroke: index ? 'var(--ec-risk)' : 'var(--ec-caution)', 'stroke-dasharray': '5 4', class: 'river-profile-threshold' });
      const title = svgNode('title');
      title.textContent = `${index ? 'Ngưỡng ngăn mặn' : 'Ngưỡng lấy nước'}: ${value.toFixed(2)} ${data.unit}`;
      line.append(title); svg.append(line);
    });
    svg.append(svgNode('polyline', { points: data.points.map(([km, value]) => `${x(km)},${y(value)}`).join(' '), fill: 'none', stroke: '#0891b2', 'stroke-width': 2, class: 'river-profile-line' }));
    for (const front of data.fronts) {
      svg.append(svgNode('line', { x1: x(front.chainage_km), x2: x(front.chainage_km), y1: 1, y2: 42, stroke: front.level === 'risk' ? 'var(--ec-risk)' : 'var(--ec-caution)', 'stroke-dasharray': '2 2', class: 'river-profile-front' }));
      const label = svgNode('text', { x: x(front.chainage_km), y: front.level === 'risk' ? 18 : 8, 'text-anchor': front.chainage_km > 160 ? 'end' : 'start', 'font-size': 8, fill: '#475569' });
      label.textContent = `${Number(front.threshold).toLocaleString('vi-VN', { maximumFractionDigits: 2 })} ${data.unit}`; svg.append(label);
    }
    const matrix = doc.createElement('div');
    matrix.className = 'river-profile-gates';
    matrix.setAttribute('aria-label', 'Danh sách cống theo lý trình');
    for (const { gate, lane } of data.gates) {
      const name = `${gate.gate_name || gate.gate_code} · km ${gate.chainage_km.toFixed(2)} · ${formatWater(gate.simulated_outside_ec_mS_m, unit)} · ${gate.advisory_label || 'Cần kỹ sư rà soát'}`;
      const tick = svgNode('circle', { cx: x(gate.chainage_km), cy: 6 + lane / Math.max(1, data.lanes - 1) * 44, r: Math.min(2.7, 20 / Math.max(1, data.lanes)), fill: advisoryColor(gate), stroke: '#fff', 'stroke-width': 0.6, tabindex: 0, role: 'button', 'aria-label': name, class: 'river-profile-tick' });
      const title = svgNode('title'); title.textContent = name; tick.append(title);
      bind(tick, gate);
      tick.addEventListener('keydown', event => {
        if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); select(gate.gate_code); }
      });
      svg.append(tick);
      const button = doc.createElement('button');
      button.type = 'button'; button.className = 'river-profile-gate';
      button.style.setProperty('--gate-color', advisoryColor(gate));
      button.textContent = gate.gate_name || gate.gate_code;
      button.title = name; button.setAttribute('aria-label', name);
      bind(button, gate); matrix.append(button);
    }
    const anchors = doc.createElement('div'); anchors.className = 'river-profile-anchors';
    for (const [name, km] of [['Tân Châu', 0], ['Mỹ Thuận', MY_THUAN_KM], ['Mỹ Tho', 125], ['Cửa Tiểu', 175]]) {
      const label = doc.createElement('span'); label.textContent = `${name} · ${km} km`;
      label.style.left = `${km / LENGTH_KM * 100}%`;
      label.style.transform = km === 0 ? 'none' : km === 175 ? 'translateX(-100%)' : 'translateX(-50%)';
      anchors.append(label);
    }
    host.append(header, svg, anchors, matrix);
    highlight();
  }
  win.addEventListener('workspace:simulation-gate-selected', event => {
    selected = event.detail?.gate_code || null; highlight();
  });
  win.addEventListener('workspace:interpolation-visible', event => { interpolationVisible = event.detail.visible; render(); });
  return {
    setFrame(value) { frame = value; render(); },
    setUnit(value) { unit = value === 'salinity' ? 'salinity' : 'ec'; render(); },
    clear() { frame = null; render(); },
  };
}
