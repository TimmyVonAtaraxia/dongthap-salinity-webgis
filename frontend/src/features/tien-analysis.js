import { node } from '../shared/ui.js';
import { workspaceAPI } from '../shared/workspace-api.js';
import { monthlyChartSeries, observedTooltipLines, profileChartSeries, rfAllowed, STATION_PALETTE } from './tien-analysis-model.js';

// two kinds only: the notices' max is part of the two-peak max (backend _trend_days)
const STAT_OPTIONS = [['at_07h', 'Lúc 07h'], ['daily_max', 'Cực đại 2 đỉnh']];

const NS = 'http://www.w3.org/2000/svg';
const fmt = (v, d = 2) => (Number.isFinite(v) ? v.toLocaleString('vi-VN', { maximumFractionDigits: d }) : '—');
const badge = (text, tone = 'muted') => node('span', text, `st-badge st-badge-${tone}`);
const field = (label, el) => { const w = node('label', undefined, 'station-field'); w.append(node('span', label), el); return w; };
const select = (options, val, aria) => {
  const s = node('select'); s.setAttribute('aria-label', aria);
  for (const [k, t] of options) { const o = node('option', t); o.value = k; s.append(o); }
  s.value = val; return s;
};

function renderMonthlySvg(doc, data, selectedIds, metric, includeRf) {
  const { series, maxY } = monthlyChartSeries(data, selectedIds, metric, includeRf);
  const W = 860, H = 310, M = { l: 52, r: 22, t: 28, b: 36 };
  const wrap = node('div', undefined, 'tien-chart-wrap');
  const svg = doc.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.setAttribute('class', 'tien-svg'); svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', 'Biểu đồ diễn biến độ mặn theo 12 tháng trên tuyến Sông Tiền');

  const x = month => M.l + ((month - 1) / 11) * (W - M.l - M.r);
  const y = v => H - M.b - (v / maxY) * (H - M.t - M.b);
  const add = (tag, attrs, text) => {
    const el = doc.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
    if (text !== undefined) el.textContent = text;
    svg.append(el);
    return el;
  };

  for (let i = 0; i <= 4; i++) {
    const val = (maxY * i) / 4;
    add('line', { x1: M.l, x2: W - M.r, y1: y(val), y2: y(val), stroke: '#e2e8f0', 'stroke-width': 1 });
    add('text', { x: M.l - 8, y: y(val) + 4, 'text-anchor': 'end', 'font-size': 11, fill: '#475569' }, fmt(val, 1));
  }
  add('text', { x: 8, y: M.t - 10, 'font-size': 11, fill: '#475569' }, 'Độ mặn (g/L)');

  for (const [thr, color, lbl] of [[1.0, '#d97706', 'Ngưỡng 1 g/L (nước sinh hoạt/cây nhạy cảm)'], [4.0, '#dc2626', 'Ngưỡng 4 g/L (ngăn mặn nghiêm trọng)']]) {
    add('line', { x1: M.l, x2: W - M.r, y1: y(thr), y2: y(thr), stroke: color, 'stroke-width': 1.5, 'stroke-dasharray': '6 4' });
    add('text', { x: W - M.r - 4, y: y(thr) - 5, 'text-anchor': 'end', 'font-size': 10.5, fill: color, 'font-weight': 600 }, lbl);
  }

  for (let m = 1; m <= 12; m++) {
    add('line', { x1: x(m), x2: x(m), y1: M.t, y2: H - M.b, stroke: '#f1f5f9', 'stroke-width': 1 });
    add('text', { x: x(m), y: H - 12, 'text-anchor': 'middle', 'font-size': 11.5, fill: '#334155', 'font-weight': 600 }, `T${m}`);
  }
  add('line', { x1: M.l, x2: W - M.r, y1: H - M.b, y2: H - M.b, stroke: '#94a3b8' });

  const tip = node('div', undefined, 'st-tip'); tip.hidden = true;

  for (const line of series) {
    let run = [];
    const flush = () => {
      if (run.length > 1) {
        add('polyline', {
          fill: 'none', stroke: line.color, 'stroke-width': line.kind === 'rf' ? 1.6 : 2.2,
          ...(line.kind === 'rf' ? { 'stroke-dasharray': '5 3' } : {}),
          points: run.map(p => `${x(p.month).toFixed(1)},${y(p.value).toFixed(1)}`).join(' '),
        });
      }
      run = [];
    };
    for (const pt of line.points) {
      if (Number.isFinite(pt.value)) run.push(pt);
      else flush();
    }
    flush();

    for (const pt of line.points) {
      if (!Number.isFinite(pt.value)) continue;
      const dot = add('circle', {
        cx: x(pt.month).toFixed(1), cy: y(pt.value).toFixed(1),
        r: line.kind === 'rf' ? 3 : 4.2,
        fill: line.kind === 'rf' ? '#fff' : line.color,
        stroke: line.color, 'stroke-width': 1.6,
      });
      dot.addEventListener('pointerenter', () => {
        if (line.kind === 'rf') {
          tip.replaceChildren(
            node('strong', `${line.name} · Tháng ${pt.month}`),
            node('span', `Khoảng cách cửa sông: ${fmt(line.chainage_km, 2)} km`),
            node('span', `Max: ${fmt(pt.max)} g/L · TB: ${fmt(pt.avg)} g/L (${pt.days} ngày)`),
          );
        } else {
          const [head, ...rest] = observedTooltipLines(line, pt, data);
          tip.replaceChildren(node('strong', head), ...rest.map(t => node('span', t)));
        }
        tip.style.left = `${Math.min(72, Math.max(6, (x(pt.month) / W) * 100))}%`;
        tip.hidden = false;
      });
      dot.addEventListener('pointerleave', () => { tip.hidden = true; });
    }
  }

  wrap.append(svg, tip);
  return wrap;
}

function renderProfileSvg(doc, data, metric, showSim) {
  const { stations, observed, rf, simCurve, maxKm, maxY } = profileChartSeries(data, metric);
  const W = 860, H = 320, M = { l: 52, r: 24, t: 28, b: 44 };
  const wrap = node('div', undefined, 'tien-chart-wrap');
  const svg = doc.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.setAttribute('class', 'tien-svg'); svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', 'Biểu đồ mặt cắt dọc Sông Tiền theo khoảng cách từ cửa sông (chainage km)');

  const x = km => M.l + (km / maxKm) * (W - M.l - M.r);
  const y = v => H - M.b - (v / maxY) * (H - M.t - M.b);
  const add = (tag, attrs, text) => {
    const el = doc.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
    if (text !== undefined) el.textContent = text;
    svg.append(el);
    return el;
  };

  for (let i = 0; i <= 4; i++) {
    const val = (maxY * i) / 4;
    add('line', { x1: M.l, x2: W - M.r, y1: y(val), y2: y(val), stroke: '#e2e8f0', 'stroke-width': 1 });
    add('text', { x: M.l - 8, y: y(val) + 4, 'text-anchor': 'end', 'font-size': 11, fill: '#475569' }, fmt(val, 1));
  }
  add('text', { x: 8, y: M.t - 10, 'font-size': 11, fill: '#475569' }, 'Độ mặn (g/L)');

  for (let km = 0; km <= maxKm; km += 10) {
    add('line', { x1: x(km), x2: x(km), y1: M.t, y2: H - M.b, stroke: '#f1f5f9', 'stroke-width': 1 });
    add('text', { x: x(km), y: H - 14, 'text-anchor': 'middle', 'font-size': 11, fill: '#475569' }, `${km} km`);
  }
  add('text', { x: M.l, y: H - 2, 'font-size': 10.5, fill: '#0f766e' }, '← Cửa Tiểu (biển)');
  add('text', { x: W - M.r, y: H - 2, 'text-anchor': 'end', 'font-size': 10.5, fill: '#475569' }, 'Thượng lưu (Chợ Lách / Mỹ Thuận) →');
  add('line', { x1: M.l, x2: W - M.r, y1: H - M.b, y2: H - M.b, stroke: '#94a3b8' });

  // 1 g/L and 4 g/L horizontal lines
  for (const [thr, color, lbl] of [[1.0, '#d97706', '1 g/L'], [4.0, '#dc2626', '4 g/L']]) {
    add('line', { x1: M.l, x2: W - M.r, y1: y(thr), y2: y(thr), stroke: color, 'stroke-width': 1.5, 'stroke-dasharray': '6 4' });
    add('text', { x: W - M.r - 4, y: y(thr) - 5, 'text-anchor': 'end', 'font-size': 10.5, fill: color, 'font-weight': 600 }, lbl);
  }

  // Vertical markers for 4 g/L and 1 g/L intrusion distances
  const km4 = data?.intrusion_km?.threshold_4gl_km;
  const km1 = data?.intrusion_km?.threshold_1gl_km;
  for (const [kmVal, color, tag] of [[km4, '#dc2626', '4 g/L'], [km1, '#d97706', '1 g/L']]) {
    if (Number.isFinite(kmVal)) {
      add('line', { x1: x(kmVal), x2: x(kmVal), y1: M.t + 14, y2: H - M.b, stroke: color, 'stroke-width': 1.2, 'stroke-dasharray': '3 3' });
      add('text', { x: x(kmVal), y: M.t + 10, 'text-anchor': 'middle', 'font-size': 10.5, fill: color, 'font-weight': 700 }, `${tag} ≈ ${fmt(kmVal, 1)} km`);
    }
  }

  // Optional Tier 2 simulation reference curve
  if (showSim && simCurve.length > 1) {
    add('polyline', {
      fill: 'none', stroke: '#94a3b8', 'stroke-width': 1.6, 'stroke-dasharray': '3 3',
      points: simCurve.map(p => `${x(p.chainage_km).toFixed(1)},${y(p.salinity_g_l).toFixed(1)}`).join(' '),
    });
  }

  // RF longitudinal line
  if (rf.length > 1) {
    add('polyline', {
      fill: 'none', stroke: '#7c3aed', 'stroke-width': 1.8, 'stroke-dasharray': '6 3',
      points: rf.map(p => `${x(p.chainage_km).toFixed(1)},${y(p.value).toFixed(1)}`).join(' '),
    });
  }

  // Observed longitudinal line
  if (observed.length > 1) {
    add('polyline', {
      fill: 'none', stroke: '#0f766e', 'stroke-width': 2.4,
      points: observed.map(p => `${x(p.chainage_km).toFixed(1)},${y(p.value).toFixed(1)}`).join(' '),
    });
  }

  const tip = node('div', undefined, 'st-tip'); tip.hidden = true;
  for (const pt of rf) {
    add('circle', { cx: x(pt.chainage_km).toFixed(1), cy: y(pt.value).toFixed(1), r: 3.3, fill: '#fff', stroke: '#7c3aed', 'stroke-width': 1.6 });
  }
  observed.forEach((pt, idx) => {
    const cx = x(pt.chainage_km), cy = y(pt.value);
    const dot = add('circle', { cx: cx.toFixed(1), cy: cy.toFixed(1), r: 5, fill: '#0f766e', stroke: '#fff', 'stroke-width': 1.5 });
    const labelY = Math.max(M.t + 16, cy - (idx % 2 === 0 ? 10 : 22));
    add('text', { x: cx.toFixed(1), y: labelY.toFixed(1), 'text-anchor': idx === 0 ? 'start' : 'middle', 'font-size': 10.5, fill: '#0f172a', 'font-weight': 600 }, pt.name);
    dot.addEventListener('pointerenter', () => {
      tip.replaceChildren(
        node('strong', `${pt.name} (${fmt(pt.chainage_km, 2)} km)`),
        node('span', `Thực đo: Max ${fmt(pt.obs_max_g_l)} g/L · TB ${fmt(pt.obs_avg_g_l)} g/L (${pt.obs_days} ngày)`),
        ...(pt.rf_max_g_l != null ? [node('span', `Dự báo RF: Max ${fmt(pt.rf_max_g_l)} · TB ${fmt(pt.rf_avg_g_l)} g/L`)] : []),
      );
      tip.style.left = `${Math.min(72, Math.max(6, (cx / W) * 100))}%`;
      tip.hidden = false;
    });
    dot.addEventListener('pointerleave', () => { tip.hidden = true; });
  });

  if (!observed.length) {
    add('text', { x: W / 2, y: H / 2, 'text-anchor': 'middle', 'font-size': 13, fill: '#64748b' }, 'Không có bản tin đo mặn thực tế trong tháng đã chọn.');
  }

  wrap.append(svg, tip);
  return { wrap, stations };
}

export function createTienAnalysis(host) {
  if (!host) return { load() {} };
  let destroyed = false;
  let loaded = false;

  const root = node('div', undefined, 'tien-analysis');
  root.append(
    node('h2', 'Phân tích tuyến Sông Tiền (Cửa Tiểu → Chợ Lách)'),
    node('p', 'Khu vực phân tích độc lập dựa trên số đo thực tế bản tin, đối chiếu ngưỡng 1 g/L và 4 g/L theo thời gian (12 tháng) và không gian (chainage km từ cửa sông).', 'station-small'),
  );

  // ---- Card 1: Monthly dynamics T1-T12
  const card1 = node('article', undefined, 'panel tien-card');
  const year1 = select([['all', 'Nhiều năm (2021–2026)'], ['2026', 'Năm 2026'], ['2025', 'Năm 2025'], ['2024', 'Năm 2024'], ['2023', 'Năm 2023'], ['2022', 'Năm 2022']], 'all', 'Năm phân tích');
  const metric1 = select([['max', 'Đỉnh tháng (Max g/L)'], ['avg', 'Trung bình tháng (Avg g/L)']], 'max', 'Chỉ số');
  const stat1 = select(STAT_OPTIONS, 'at_07h', 'Kiểu số đo');
  const rfToggle = node('input'); rfToggle.type = 'checkbox'; rfToggle.checked = true;
  const rfLabel = node('label', undefined, 'tien-check'); rfLabel.append(rfToggle, document.createTextNode(' Hiện đường dự báo RF (nét đứt)'));
  const rfStatus = node('p', '', 'station-small tien-rf-status'); rfStatus.setAttribute('role', 'status');

  const c1Controls = node('div', undefined, 'station-controls');
  c1Controls.append(field('Năm', year1), field('Chỉ số', metric1), field('Kiểu số đo', stat1), rfLabel);
  const stationPills = node('div', undefined, 'tien-station-pills');
  const chart1Host = node('div');
  const note1 = node('p', '', 'station-small');
  card1.append(node('h3', '1. Diễn biến độ mặn theo tháng (Tháng 1 – Tháng 12)'), c1Controls, rfStatus, stationPills, chart1Host, note1);

  // ---- Card 2: Longitudinal profile by chainage km
  const card2 = node('article', undefined, 'panel tien-card');
  const year2 = select([['2025', 'Năm 2025'], ['2026', 'Năm 2026'], ['2024', 'Năm 2024'], ['2023', 'Năm 2023'], ['2022', 'Năm 2022'], ['all', 'Tất cả năm (2021–2026)']], '2025', 'Năm mặt cắt');
  const metric2 = select([['max', 'Đỉnh tháng (Max g/L)'], ['avg', 'Trung bình tháng (Avg g/L)']], 'max', 'Chỉ số mặt cắt');
  const stat2 = select(STAT_OPTIONS, 'at_07h', 'Kiểu số đo');
  const simToggle = node('input'); simToggle.type = 'checkbox'; simToggle.checked = false;
  const simLabel = node('label', undefined, 'tien-check'); simLabel.append(simToggle, document.createTextNode(' Hiện đường mô phỏng tham khảo (Tier 2)'));

  let activeMonth = 3;
  const monthBar = node('div', undefined, 'tien-month-bar');
  const prevM = node('button', '◀', 'tien-step-btn'); prevM.type = 'button'; prevM.setAttribute('aria-label', 'Tháng trước');
  const nextM = node('button', '▶', 'tien-step-btn'); nextM.type = 'button'; nextM.setAttribute('aria-label', 'Tháng sau');
  const monthButtons = Array.from({ length: 12 }, (_, i) => {
    const m = i + 1;
    const b = node('button', `T${m}`, 'tien-month-btn'); b.type = 'button';
    b.setAttribute('aria-pressed', String(m === activeMonth));
    b.addEventListener('click', () => { activeMonth = m; syncMonthBtns(); drawProfile(); });
    return b;
  });
  function syncMonthBtns() {
    monthButtons.forEach((b, i) => b.setAttribute('aria-pressed', String(i + 1 === activeMonth)));
  }
  prevM.addEventListener('click', () => { activeMonth = activeMonth === 1 ? 12 : activeMonth - 1; syncMonthBtns(); drawProfile(); });
  nextM.addEventListener('click', () => { activeMonth = activeMonth === 12 ? 1 : activeMonth + 1; syncMonthBtns(); drawProfile(); });
  monthBar.append(prevM, ...monthButtons, nextM);

  const c2Controls = node('div', undefined, 'station-controls');
  c2Controls.append(field('Năm', year2), field('Chỉ số', metric2), field('Kiểu số đo', stat2), simLabel);
  const kpiBar = node('div', undefined, 'tien-kpis');
  const chart2Host = node('div');
  const table2Host = node('div');
  card2.append(node('h3', '2. Mặt cắt dọc Sông Tiền theo khoảng cách từ cửa sông (Chainage km)'), c2Controls, monthBar, kpiBar, chart2Host, table2Host);

  root.append(card1, card2);
  host.replaceChildren(root);

  let trendsData = null;
  let selectedStations = new Set();

  function renderPills() {
    if (!trendsData) return;
    stationPills.replaceChildren();
    const pickedOrder = trendsData.stations.filter(s => selectedStations.has(s.station_id)).map(s => s.station_id);
    trendsData.stations.forEach((st, idx) => {
      if (!st.has_observed && !st.has_rf) return;
      const b = node('button', `${st.name} (${fmt(st.chainage_km, 1)} km)`, 'tien-pill');
      b.type = 'button';
      const active = selectedStations.has(st.station_id);
      b.setAttribute('aria-pressed', String(active));
      if (active) {
        const pickedIdx = pickedOrder.indexOf(st.station_id);
        b.style.borderColor = STATION_PALETTE[(pickedIdx >= 0 ? pickedIdx : idx) % STATION_PALETTE.length];
      }
      b.addEventListener('click', () => {
        if (selectedStations.has(st.station_id)) {
          if (selectedStations.size > 1) selectedStations.delete(st.station_id);
        } else {
          selectedStations.add(st.station_id);
        }
        renderPills();
        drawTrendsChart();
      });
      stationPills.append(b);
    });
  }

  function drawTrendsChart() {
    if (!trendsData) return;
    const allowed = rfAllowed(trendsData);
    rfToggle.disabled = !allowed;
    rfLabel.classList.toggle('is-disabled', !allowed);
    rfStatus.textContent = trendsData.rf_status ? `Dự báo RF: ${trendsData.rf_status.note}` : '';
    rfStatus.dataset.status = trendsData.rf_status?.status || '';
    const maxOpt = metric1.querySelector('option[value="max"]');
    if (maxOpt) maxOpt.textContent = ['bulletin_max', 'app_daily_max'].includes(trendsData.statistic) ? 'Cực đại lớn nhất ghi nhận trong tháng' : 'Đỉnh tháng (Max g/L)';
    chart1Host.replaceChildren(renderMonthlySvg(document, trendsData, [...selectedStations], metric1.value, rfToggle.checked && allowed));
    note1.textContent = `${trendsData.statistic_label ? `Kiểu số đo: ${trendsData.statistic_label}. ` : ''}${trendsData.note}`;
  }

  // a slower earlier response must not overwrite the chart for the latest year / kind
  let trendsRequest = 0, profileRequest = 0;
  async function drawTrends() {
    const ticket = ++trendsRequest;
    chart1Host.replaceChildren(node('p', 'Đang tải diễn biến theo tháng…', 'station-small'));
    try {
      const data = await workspaceAPI(`/station-research/tien-analysis/monthly-trends?year=${encodeURIComponent(year1.value)}&statistic=${encodeURIComponent(stat1.value)}`);
      if (destroyed || ticket !== trendsRequest) return;
      trendsData = data;
      if (!selectedStations.size) selectedStations = new Set(data.default_station_ids);
      renderPills();
      drawTrendsChart();
    } catch (error) {
      if (!destroyed && ticket === trendsRequest) chart1Host.replaceChildren(node('p', `Lỗi tải dữ liệu tháng: ${error.message}`, 'notice error'));
    }
  }

  async function drawProfile() {
    const ticket = ++profileRequest;
    chart2Host.replaceChildren(node('p', 'Đang tải mặt cắt dọc Sông Tiền…', 'station-small'));
    try {
      const q = new URLSearchParams({ year: year2.value, month: String(activeMonth), metric: metric2.value, statistic: stat2.value });
      const data = await workspaceAPI(`/station-research/tien-analysis/longitudinal-profile?${q}`);
      if (destroyed || ticket !== profileRequest) return;
      const sum = data.summary || {};
      const km4 = data.intrusion_km?.threshold_4gl_km;
      const km1 = data.intrusion_km?.threshold_1gl_km;
      kpiBar.replaceChildren(
        badge(`${data.month_label} · ${data.year === 'all' ? 'Nhiều năm' : data.year}`, 'info'),
        badge(`Trạm có số đo: ${sum.observed_stations}/${sum.total_stations}`, 'muted'),
        badge(`Đỉnh mặn: ${sum.peak_station_name ? `${sum.peak_station_name} (${fmt(sum.peak_salinity_g_l)} g/L)` : '—'}`, 'bad'),
        badge(`Ranh 4 g/L: ${km4 != null ? `${fmt(km4, 1)} km` : 'chưa vượt / không cắt'}`, 'bad'),
        badge(`Ranh 1 g/L: ${km1 != null ? `${fmt(km1, 1)} km` : 'chưa vượt / không cắt'}`, 'warn'),
      );
      const { wrap, stations } = renderProfileSvg(document, data, metric2.value, simToggle.checked);
      chart2Host.replaceChildren(wrap, node('p', data.note, 'station-small'),
        ...(data.rf_status && data.rf_status.status !== 'AVAILABLE' ? [node('p', `Dự báo RF: ${data.rf_status.note}`, 'station-small')] : []));

      const tblWrap = node('div', undefined, 'station-table-wrap');
      const tbl = node('table', undefined, 'station-table');
      const head = node('tr');
      for (const h of ['Chainage (km)', 'Trạm', 'Thực đo Max (g/L)', 'Thực đo TB (g/L)', 'Số ngày đo', 'Dự báo RF Max (g/L)', 'Dự báo RF TB (g/L)']) {
        head.append(node('th', h));
      }
      const thead = node('thead'); thead.append(head); tbl.append(thead);
      const tbody = node('tbody');
      for (const s of stations) {
        const tr = node('tr');
        tr.append(
          node('td', fmt(s.chainage_km, 2)),
          node('td', s.name),
          node('td', fmt(s.obs_max_g_l)),
          node('td', fmt(s.obs_avg_g_l)),
          node('td', String(s.obs_days || 0)),
          node('td', fmt(s.rf_max_g_l)),
          node('td', fmt(s.rf_avg_g_l)),
        );
        tbody.append(tr);
      }
      tbl.append(tbody); tblWrap.append(tbl);
      table2Host.replaceChildren(tblWrap);
    } catch (error) {
      if (!destroyed && ticket === profileRequest) chart2Host.replaceChildren(node('p', `Lỗi tải mặt cắt dọc: ${error.message}`, 'notice error'));
    }
  }

  for (const el of [year1, stat1]) el.addEventListener('change', drawTrends);
  for (const el of [metric1, rfToggle]) el.addEventListener('change', drawTrendsChart);
  for (const el of [year2, metric2, stat2, simToggle]) el.addEventListener('change', drawProfile);

  return {
    load() {
      if (loaded) return;
      loaded = true;
      drawTrends();
      drawProfile();
    },
    reload() {
      loaded = true;
      drawTrends();
      drawProfile();
    },
    destroy() { destroyed = true; },
  };
}
