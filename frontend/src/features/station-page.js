import { workspaceAPI } from '../shared/workspace-api.js';
import { node, save } from '../shared/ui.js';
import { getAuthorizationHeader, getCurrentUser, restoreSessionFromStorage } from '../auth/auth-service.js';
import { compareChart } from './compare-chart.js';
import {
  bucketValueLabel,
  continuousCsvName,
  continuousQuery,
  csvName,
  defaultRange,
  formatWindDir,
  monthRange,
  segments,
  seriesQuery,
  spanDays,
  unitFrames,
} from './station-page-model.js';

// Station data page: Near Real-time tab + History & Continuous Analysis tab.
// Everything shown comes from /station-research/stations/{id}/*; no value is invented on missing days.
const KIND = { MEASURED: 'đo', DERIVED: 'dẫn xuất', MODEL: 'mô hình', REANALYSIS: 'tái phân tích', GRID: 'ô lưới' };
const AVAILABILITY = { LIVE: 'Open-Meteo trực tiếp', SNAPSHOT: 'bản lưu nghiên cứu', MODEL_TODAY: 'mô hình hôm nay', NONE: 'chưa có' };
const STATISTIC = { at_07h: 'lúc 07h', daily_max: 'cực đại ngày', daily_mean: 'trung bình ngày', daily_value: 'giá trị ngày', hourly: 'theo giờ' };
const RESOLUTION = { auto: 'Tự chọn', hour: 'Giờ', day: 'Ngày', week: 'Tuần', month: 'Tháng' };
const COLORS = ['#0f766e', '#b45309', '#4338ca', '#be123c'];
const NS = 'http://www.w3.org/2000/svg';
const DAY = /^\d{4}-\d{2}-\d{2}$/;
const SOURCE_FLAG_LABELS = {
  OBSERVED_AND_RF: ['Thực đo + RF', 'ok'],
  OBSERVED_ONLY: ['Chỉ thực đo', 'info'],
  RF_FORECAST_ONLY: ['Chỉ dự báo RF', 'warn'],
  WITHHELD: ['Hạn chế công bố', 'muted'],
  NO_SALINITY_DATA: ['Thiếu bản tin mặn', 'muted'],
};

let stationId = '', requestedDay = null, main = null, standalone = false;
const fmt = (value, digits = 3) => (Number.isFinite(value) ? value.toLocaleString('vi-VN', { maximumFractionDigits: digits }) : '—');
const api = path => workspaceAPI(`/station-research/stations/${encodeURIComponent(stationId)}${path}`, { timeoutMs: 90_000 });

function field(label, control) {
  const wrap = node('label', undefined, 'station-field');
  wrap.append(node('span', label), control);
  return wrap;
}
function select(options, value, label) {
  const element = node('select');
  element.setAttribute('aria-label', label);
  for (const [key, text] of options) { const option = node('option', text); option.value = key; element.append(option); }
  element.value = value;
  return element;
}
function badge(text, tone = 'muted') {
  return node('span', text, `st-badge st-badge-${tone}`);
}
function roleTag(item) {
  if (item.direct_daily_v2_input) return badge('Đầu vào RF DIRECT_DAILY_V2', 'input');
  if (item.scientific_group === 'MODEL_OUTPUT') return badge('Dự báo RF DIRECT_DAILY_V2', 'model');
  if (item.scientific_group === 'METEO_REFERENCE') return badge('Khí tượng tham khảo (Open-Meteo)', 'ref');
  return badge('Thủy văn tham khảo', 'muted');
}

// ---------------------------------------------------------------- header + mapping
function header(info) {
  const s = info.station, m = info.mapping;
  const head = node('section', undefined, 'station-head');
  const titleRow = node('div', undefined, 'station-title-row');
  titleRow.append(
    node('h1', s.name),
    badge(s.chainage_km != null ? `Chainage: ${fmt(s.chainage_km, 2)} km từ cửa` : 'Chưa có chainage km', 'info'),
    ...(s.lat != null && s.lon != null ? [badge(`${Number(s.lat).toFixed(4)}°N, ${Number(s.lon).toFixed(4)}°E`, 'muted')] : []),
  );
  const lines = [
    `${s.branch || '—'} · ${s.chainage_km != null ? `${fmt(s.chainage_km, 2)} km dọc sông từ cửa` : 'chưa có km dọc sông'} · tọa độ ${s.coordinate_quality || '—'}`,
    `Số liệu trạm: ${s.first || '—'} đến ${s.last || '—'} · danh mục ${s.catalog_version}`,
  ];
  const mapList = node('ul', undefined, 'station-mapping');
  mapList.append(
    node('li', `Triều thiên văn FES2022b: ô ngoài ${m.mouth.label}${m.mouth.proxy ? ' (đại diện, trạm chưa thuộc cửa riêng)' : ''} · ${KIND[m.mouth.kind]}${m.mouth.distance_km != null ? ` · ${fmt(m.mouth.distance_km, 2)} km ${m.mouth.distance_basis}` : ''}`),
    node('li', `Thủy văn thượng nguồn: ${m.hydro.map(h => h.label).join(', ')}`),
    node('li', `Khí tượng Open-Meteo: ô lưới ${m.meteo.cell}${m.meteo.own_cell ? ' (ô riêng của trạm)' : ' (ô gần nhất)'}${m.meteo.distance_km != null ? ` · cách ${fmt(m.meteo.distance_km, 2)} km` : ''}${m.meteo.note ? ` · ${m.meteo.note}` : ''}`),
  );
  const info_ = node('details', undefined, 'station-source-info');
  info_.append(node('summary', 'ⓘ Nguồn dữ liệu & Đối chiếu tọa độ'), ...lines.map(l => node('p', l, 'station-small')), mapList);
  head.append(titleRow, info_);
  return head;
}

// ---------------------------------------------------------------- Tab 1: Hiện tại (Near Real-time)
function sparkline(points) {
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', '0 0 240 40'); svg.setAttribute('class', 'station-spark'); svg.setAttribute('role', 'img'); svg.setAttribute('aria-label', 'Chuỗi theo giờ trong ngày');
  const values = points.map(p => p[1]), low = Math.min(...values), high = Math.max(...values), span = high - low || 1;
  const line = document.createElementNS(NS, 'polyline');
  line.setAttribute('fill', 'none'); line.setAttribute('stroke', '#0f766e'); line.setAttribute('stroke-width', '1.4');
  line.setAttribute('points', points.map((p, i) => `${(i / Math.max(points.length - 1, 1) * 240).toFixed(1)},${(36 - (p[1] - low) / span * 32).toFixed(1)}`).join(' '));
  svg.append(line);
  return svg;
}

function formatLatestValue(item) {
  if (item.variable === 'meteo_wind_dir') return formatWindDir(item.value);
  return `${fmt(item.value)} ${item.unit}`;
}

function latestCards(latest) {
  const section = node('section', undefined, 'station-latest');
  const nr = latest.near_realtime_summary || {};
  const banner = node('div', undefined, 'station-honesty-banner');
  banner.append(
    node('strong', `Tổng hợp Near Real-time ngày ${latest.today}`),
    node('p', nr.honesty_note || latest.note, 'station-small'),
    node('div', undefined, 'station-nrt-pills')
  );
  const pills = banner.querySelector('.station-nrt-pills');
  pills.append(
    badge(`Đo mặn gần nhất: ${nr.latest_observed_salinity_date || 'chưa có'}${nr.latest_observed_age_days != null ? ` (cách ${nr.latest_observed_age_days} ngày)` : ''}`, 'info'),
    badge(`Dự báo RF hôm nay: ${nr.rf_today_g_l != null ? `${fmt(nr.rf_today_g_l)} g/L` : 'chưa có'}`, nr.rf_today_g_l != null ? 'model' : 'muted'),
    badge(nr.weather_availability === 'LIVE' ? 'Thời tiết Open-Meteo: Trực tiếp theo tọa độ' : 'Thời tiết Open-Meteo: Dự phòng PG/Archive', nr.weather_availability === 'LIVE' ? 'ok' : 'warn'),
  );
  section.append(banner);

  const grid = node('div', undefined, 'station-cards');
  for (const group of latest.groups) {
    const card = node('article', undefined, 'station-card');
    card.append(node('h3', group.label));
    for (const item of group.items) {
      const row = node('div', undefined, `station-item status-${item.status.toLowerCase()}`);
      const top = node('div', undefined, 'station-item-head');
      top.append(node('span', item.label, 'station-item-label'), roleTag(item));
      row.append(top);
      if (item.status === 'AVAILABLE') {
        const ageNote = item.age_days != null ? ` · cách ${item.age_days} ngày` : '';
        row.append(
          node('strong', formatLatestValue(item)),
          node('small', `${item.time}${ageNote} · ${item.source} · ${KIND[item.kind] || item.kind} · ${AVAILABILITY[item.availability] || item.availability}`),
        );
        if (item.hourly?.length > 1) row.append(sparkline(item.hourly));
      } else {
        row.append(
          node('strong', item.status === 'WITHHELD' ? 'Hạn chế công bố' : 'Chưa có số liệu'),
          ...(item.reason ? [node('small', item.reason)] : []),
        );
      }
      card.append(row);
    }
    grid.append(card);
  }
  section.append(grid);
  return section;
}

// ---------------------------------------------------------------- Continuous Chart & Table (Tab 2)
function continuousSalinityChart(rows, resolution) {
  if (!rows.length) return node('p', 'Không có dòng dữ liệu trong khoảng đã chọn.', 'station-small');
  const W = 820, H = 260, M = { l: 50, r: 18, t: 28, b: 34 };
  const wrap = node('div', undefined, 'st-chart-wrap');
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.setAttribute('class', 'st-svg'); svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', 'Biểu đồ độ mặn thực đo (Max/Avg) và dự báo RF DIRECT_DAILY_V2 theo chuỗi liên tục');

  const values = rows.flatMap(r => [r.salinity_obs_max_g_l, r.salinity_obs_avg_g_l, r.salinity_rf_max_g_l, r.salinity_rf_avg_g_l]).filter(Number.isFinite);
  const top = Math.max(4.5, ...(values.length ? values : [0])) * 1.1;
  const n = rows.length;
  const x = i => M.l + (n <= 1 ? 0.5 : i / (n - 1)) * (W - M.l - M.r);
  const y = v => H - M.b - (v / top) * (H - M.t - M.b);
  const add = (tag, attrs, text) => {
    const el = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
    if (text !== undefined) el.textContent = text;
    svg.append(el);
    return el;
  };

  // Grid & y ticks
  for (let i = 0; i <= 4; i++) {
    const val = (top * i) / 4;
    add('line', { x1: M.l, x2: W - M.r, y1: y(val), y2: y(val), stroke: '#e2e8f0', 'stroke-width': 1 });
    add('text', { x: M.l - 6, y: y(val) + 4, 'text-anchor': 'end', 'font-size': 11, fill: '#475569' }, fmt(val, 1));
  }
  add('text', { x: 8, y: M.t - 10, 'font-size': 11, fill: '#475569' }, 'Độ mặn (g/L)');

  // 1 g/L and 4 g/L threshold lines
  for (const [thr, color, lbl] of [[1, '#d97706', 'Ngưỡng 1 g/L'], [4, '#dc2626', 'Ngưỡng 4 g/L']]) {
    if (thr <= top) {
      add('line', { x1: M.l, x2: W - M.r, y1: y(thr), y2: y(thr), stroke: color, 'stroke-width': 1.4, 'stroke-dasharray': '5 4' });
      add('text', { x: W - M.r - 4, y: y(thr) - 4, 'text-anchor': 'end', 'font-size': 10.5, fill: color, 'font-weight': 600 }, lbl);
    }
  }

  // X ticks
  const step = Math.max(1, Math.floor((n - 1) / 5));
  for (let i = 0; i < n; i += step) {
    add('text', { x: x(i), y: H - 10, 'text-anchor': i === 0 ? 'start' : 'middle', 'font-size': 10.5, fill: '#475569' }, rows[i].bucket_date);
  }
  if (n > 1) add('text', { x: x(n - 1), y: H - 10, 'text-anchor': 'end', 'font-size': 10.5, fill: '#475569' }, rows[n - 1].bucket_date);
  add('line', { x1: M.l, x2: W - M.r, y1: H - M.b, y2: H - M.b, stroke: '#94a3b8' });

  // Helper to draw non-bridging series (missing stays gap)
  const drawSeries = (key, color, dash = null, width = 1.8) => {
    let run = [];
    const flush = () => {
      if (run.length > 1) add('polyline', { fill: 'none', stroke: color, 'stroke-width': width, ...(dash ? { 'stroke-dasharray': dash } : {}), points: run.map(p => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(' ') });
      else if (run.length === 1) add('circle', { cx: run[0][0].toFixed(1), cy: run[0][1].toFixed(1), r: 2.5, fill: color });
      run = [];
    };
    rows.forEach((r, i) => {
      const v = r[key];
      if (Number.isFinite(v)) run.push([x(i), y(v)]);
      else flush();
    });
    flush();
  };

  drawSeries('salinity_rf_avg_g_l', '#7c3aed', '5 3', 1.6);
  if (resolution !== 'day') drawSeries('salinity_obs_max_g_l', '#be123c', null, 1.8);
  drawSeries('salinity_obs_avg_g_l', '#0f766e', null, 2.0);

  // Interactive hover band + tooltip
  const tip = node('div', undefined, 'st-tip'); tip.hidden = true;
  const cursor = add('line', { x1: M.l, x2: M.l, y1: M.t, y2: H - M.b, stroke: '#0f172a', 'stroke-width': 1, 'stroke-dasharray': '3 3', visibility: 'hidden' });
  const hit = add('rect', { x: M.l, y: M.t, width: W - M.l - M.r, height: H - M.t - M.b, fill: 'transparent' });
  hit.addEventListener('pointermove', ev => {
    const rect = svg.getBoundingClientRect();
    const px = ((ev.clientX - rect.left) / rect.width) * W;
    const ratio = Math.min(1, Math.max(0, (px - M.l) / Math.max(1, W - M.l - M.r)));
    const idx = Math.round(ratio * (n - 1));
    const r = rows[idx];
    if (!r) return;
    cursor.setAttribute('x1', String(x(idx))); cursor.setAttribute('x2', String(x(idx))); cursor.setAttribute('visibility', 'visible');
    const obsTxt = r.salinity_obs_avg_g_l != null
      ? (resolution === 'day' ? `${fmt(r.salinity_obs_avg_g_l)} g/L` : `TB ${fmt(r.salinity_obs_avg_g_l)} · Max ${fmt(r.salinity_obs_max_g_l)} g/L (${r.salinity_obs_days} ngày)`)
      : 'NULL (thiếu bản tin)';
    const rfTxt = r.salinity_rf_avg_g_l != null
      ? (resolution === 'day' ? `${fmt(r.salinity_rf_avg_g_l)} g/L` : `TB ${fmt(r.salinity_rf_avg_g_l)} · Max ${fmt(r.salinity_rf_max_g_l)} g/L`)
      : '—';
    tip.replaceChildren(
      node('strong', r.bucket_date),
      node('span', `Thực đo: ${obsTxt}`),
      node('span', `Dự báo RF: ${rfTxt}`),
      node('span', `Triều Max: ${fmt(r.tide_max_peak_cm, 1)} cm · Mưa: ${fmt(r.precip_total_mm, 1)} mm · Nhiệt: ${fmt(r.temp_avg_c, 1)} °C`),
    );
    tip.hidden = false;
    tip.style.left = `${Math.min(72, Math.max(6, (x(idx) / W) * 100))}%`;
  });
  hit.addEventListener('pointerleave', () => { cursor.setAttribute('visibility', 'hidden'); tip.hidden = true; });

  const legend = node('div', undefined, 'st-chart-legend');
  legend.append(
    badge(`Thực đo (${resolution === 'day' ? 'Ngày' : 'TB'})`, 'input'),
    ...(resolution !== 'day' ? [badge('Thực đo (Đỉnh Max)', 'bad')] : []),
    badge('Dự báo RF DIRECT_DAILY_V2 (nét đứt)', 'model'),
    badge(`Tổng hợp: ${bucketValueLabel(resolution)}`, 'muted'),
  );
  wrap.append(legend, svg, tip);
  return wrap;
}

const DRIVER_CHART_CHOICES = [
  ['tide', 'Triều thiên văn FES2022b (cm)', 'tide_max_avg_cm', 'tide_max_peak_cm', 'cm'],
  ['rain_et0', 'Lượng mưa & Bốc hơi ET0 (mm)', 'precip_total_mm', 'et0_total_mm', 'mm'],
  ['temp', 'Nhiệt độ TB & Max (°C)', 'temp_avg_c', 'temp_max_c', '°C'],
  ['wind', 'Gió TB & Gió giật/Max ngày (m/s)', 'wind_speed_avg_ms', 'wind_speed_max_ms', 'm/s'],
  ['onshore', 'Gió vào bờ TB & Max (m/s)', 'onshore_wind_avg_ms', 'onshore_wind_max_ms', 'm/s'],
];

function continuousDriverChart(rows, choiceKey) {
  const cfg = DRIVER_CHART_CHOICES.find(c => c[0] === choiceKey) || DRIVER_CHART_CHOICES[0];
  const [, title, keyA, keyB, unit] = cfg;
  if (!rows.length) return node('p', '');
  const W = 820, H = 175, M = { l: 50, r: 18, t: 24, b: 28 };
  const vals = rows.flatMap(r => [r[keyA], r[keyB]]).filter(Number.isFinite);
  if (!vals.length) return node('p', `Chưa có số liệu cho ${title}.`, 'station-small');
  const lo = Math.min(0, ...vals), hi = Math.max(...vals, lo + 1);
  const span = hi - lo || 1;
  const n = rows.length;
  const x = i => M.l + (n <= 1 ? 0.5 : i / (n - 1)) * (W - M.l - M.r);
  const y = v => H - M.b - ((v - lo) / span) * (H - M.t - M.b);
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.setAttribute('class', 'st-svg'); svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', title);
  const add = (tag, attrs, text) => {
    const el = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
    if (text !== undefined) el.textContent = text;
    svg.append(el);
  };
  for (let i = 0; i <= 3; i++) {
    const val = lo + (span * i) / 3;
    add('line', { x1: M.l, x2: W - M.r, y1: y(val), y2: y(val), stroke: '#e2e8f0', 'stroke-width': 1 });
    add('text', { x: M.l - 6, y: y(val) + 4, 'text-anchor': 'end', 'font-size': 10.5, fill: '#475569' }, fmt(val, 1));
  }
  add('text', { x: 8, y: M.t - 8, 'font-size': 11, fill: '#475569' }, `${title} (${unit})`);
  const draw = (key, color, dash = null) => {
    let run = [];
    const flush = () => {
      if (run.length > 1) add('polyline', { fill: 'none', stroke: color, 'stroke-width': 1.6, ...(dash ? { 'stroke-dasharray': dash } : {}), points: run.map(p => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(' ') });
      run = [];
    };
    rows.forEach((r, i) => { if (Number.isFinite(r[key])) run.push([x(i), y(r[key])]); else flush(); });
    flush();
  };
  draw(keyB, '#b45309', '4 3');
  draw(keyA, '#0284c7');
  return svg;
}

function continuousTable(rows, resolution) {
  const wrap = node('div', undefined, 'station-table-wrap');
  const shown = rows.slice().reverse().slice(0, 400);
  const table = node('table', undefined, 'station-table');
  table.append(Object.assign(node('caption'), {
    textContent: `Hiển thị ${shown.length}/${rows.length} mốc liên tục (mới nhất trước). Ô trống/NULL ở cột Thực đo = ngày không có bản tin, không phải 0. Tệp CSV xuất đủ ${rows.length} dòng.`,
  }));
  const headers = [
    'Mốc thời gian',
    resolution === 'day' ? 'Thực đo (g/L)' : 'Thực đo TB / Max (g/L)',
    resolution === 'day' ? 'Dự báo RF (g/L)' : 'RF TB / Max (g/L)',
    'Cờ nguồn',
    'Triều Max (cm)',
    'Mưa (mm)',
    'Nhiệt TB/Max (°C)',
    'Độ ẩm (%)',
    'Gió vào bờ (m/s)',
    'ET0 (mm)',
  ];
  const head = node('tr');
  headers.forEach(h => head.append(node('th', h)));
  const thead = node('thead'); thead.append(head); table.append(thead);
  const body = node('tbody');
  for (const r of shown) {
    const tr = node('tr');
    const obsText = r.salinity_obs_avg_g_l != null
      ? (resolution === 'day' ? fmt(r.salinity_obs_avg_g_l) : `${fmt(r.salinity_obs_avg_g_l)} / ${fmt(r.salinity_obs_max_g_l)}`)
      : 'NULL';
    const rfText = r.salinity_rf_avg_g_l != null
      ? (resolution === 'day' ? fmt(r.salinity_rf_avg_g_l) : `${fmt(r.salinity_rf_avg_g_l)} / ${fmt(r.salinity_rf_max_g_l)}`)
      : '—';
    const [flagText, flagTone] = SOURCE_FLAG_LABELS[r.salinity_source_flag] || [r.salinity_source_flag, 'muted'];
    const flagTd = node('td');
    flagTd.append(badge(flagText, flagTone));
    const obsTd = node('td', obsText, r.salinity_obs_avg_g_l == null ? 'st-null-cell' : '');
    const tempText = r.temp_avg_c != null ? `${fmt(r.temp_avg_c, 1)} / ${fmt(r.temp_max_c, 1)}` : '—';
    tr.append(
      node('td', r.bucket_date),
      obsTd,
      node('td', rfText),
      flagTd,
      node('td', fmt(r.tide_max_peak_cm, 1)),
      node('td', fmt(r.precip_total_mm, 1)),
      node('td', tempText),
      node('td', fmt(r.rh_avg_pct, 0)),
      node('td', fmt(r.onshore_wind_avg_ms, 2)),
      node('td', fmt(r.et0_total_mm, 1)),
    );
    body.append(tr);
  }
  table.append(body);
  wrap.append(table);
  return wrap;
}

function continuousSection(info, defaultEndDay = null) {
  const section = node('section', undefined, 'station-continuous');
  const endDefault = defaultEndDay || info.station.last || new Date().toISOString().slice(0, 10);
  const state = { from: '', to: '', resolution: 'day', statistic: 'at_07h', driverChart: 'tide', last: null };

  const from = node('input'), to = node('input');
  from.type = to.type = 'date'; from.value = state.from; to.value = state.to;
  const statSel = select([['at_07h', 'Lúc 07h'], ['daily_max', 'Cực đại ngày']], 'at_07h', 'Kiểu số đo');
  const driverSel = select(DRIVER_CHART_CHOICES.map(c => [c[0], c[1]]), 'tide', 'Biến nền khí tượng / triều');

  const resBar = node('div', undefined, 'st-res-bar');
  const resButtons = [['day', 'Ngày'], ['week', 'Tuần'], ['month', 'Tháng']].map(([key, text]) => {
    const b = node('button', text); b.type = 'button'; b.dataset.res = key;
    b.setAttribute('aria-pressed', String(key === state.resolution));
    b.addEventListener('click', () => {
      state.resolution = key;
      resButtons.forEach(btn => btn.setAttribute('aria-pressed', String(btn.dataset.res === key)));
      load();
    });
    return b;
  });
  resBar.append(...resButtons);

  const presets = node('div', undefined, 'st-presets');
  for (const [label, days] of [['120 ngày', 120], ['180 ngày', 180], ['365 ngày', 365], ['2024–2026', null]]) {
    const b = node('button', label, 'st-preset-btn'); b.type = 'button';
    b.addEventListener('click', () => {
      if (days) {
        const r = defaultRange(endDefault, days);
        from.value = r.date_from; to.value = r.date_to;
      } else {
        from.value = '2024-01-01'; to.value = endDefault;
      }
      load();
    });
    presets.append(b);
  }

  const download = node('button', 'Xuất CSV (UTF-8 BOM)', 'st-export-btn'); download.type = 'button';
  const controls = node('div', undefined, 'station-controls');
  controls.append(
    field('Từ ngày', from),
    field('Đến ngày', to),
    field('Kiểu số đo mặn', statSel),
    field('Độ phân giải (PostgreSQL DATE_TRUNC)', resBar),
    field('Biểu đồ nền khí tượng/triều', driverSel),
    download,
  );
  const summaryBar = node('div', undefined, 'st-summary-bar');
  const output = node('div');
  section.append(
    node('h2', 'Chuỗi ngày liên tục (Open-Meteo + FES2022b LEFT JOIN Thực đo & RF)'),
    node('p', 'Khung thời gian liên tục dựng từ dữ liệu thật của Open-Meteo & triều thiên văn FES2022b; ngày thiếu bản tin đo mặn giữ nguyên NULL, cột dự báo RF tách riêng.', 'station-small'),
    presets,
    controls,
    summaryBar,
    output,
  );

  let reqId = 0;
  async function load() {
    state.from = from.value; state.to = to.value; state.statistic = statSel.value;
    if ((state.from && !state.to) || (!state.from && state.to) || (state.from && state.to && state.from > state.to)) {
      output.replaceChildren(node('p', 'Khoảng ngày không hợp lệ.')); return;
    }
    const mine = ++reqId;
    summaryBar.replaceChildren(node('span', 'Đang tải dữ liệu liên tục…', 'station-small'));
    try {
      const data = await api(`/continuous-dataset?${continuousQuery({ from: state.from, to: state.to, resolution: state.resolution, statistic: state.statistic })}`);
      if (mine !== reqId) return;
      state.last = data;
      from.value = data.date_from; to.value = data.date_to;
      state.from = data.date_from; state.to = data.date_to;
      const sum = data.summary || {};
      summaryBar.replaceChildren(
        badge(`${sum.buckets} mốc (${RESOLUTION[data.resolution]})`, 'info'),
        badge(`${sum.observed_salinity_days} ngày thực đo mặn`, 'input'),
        badge(`${sum.rf_forecast_days} ngày dự báo RF`, 'model'),
        badge(`${sum.meteo_days} ngày khí tượng Open-Meteo`, 'ref'),
        badge(data.aggregation_engine === 'POSTGRES_DATE_TRUNC' ? 'PostgreSQL DATE_TRUNC' : 'Archive fallback', 'ok'),
      );
      output.replaceChildren(
        continuousSalinityChart(data.rows, data.resolution),
        continuousDriverChart(data.rows, driverSel.value),
        continuousTable(data.rows, data.resolution),
      );
    } catch (error) {
      if (mine === reqId) output.replaceChildren(node('p', `Chưa đọc được chuỗi liên tục: ${error.message}`));
    }
  }

  for (const el of [from, to, statSel]) el.addEventListener('change', load);
  driverSel.addEventListener('change', () => {
    if (state.last) {
      output.replaceChildren(
        continuousSalinityChart(state.last.rows, state.last.resolution),
        continuousDriverChart(state.last.rows, driverSel.value),
        continuousTable(state.last.rows, state.last.resolution),
      );
    }
  });
  download.addEventListener('click', async () => {
    const q = continuousQuery({ from: from.value, to: to.value, resolution: state.resolution, statistic: statSel.value });
    try {
      const response = await fetch(`/api/v1/workspace/station-research/stations/${encodeURIComponent(stationId)}/continuous-dataset.csv?${q}`, { headers: getAuthorizationHeader() });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const blob = await response.blob();
      save(continuousCsvName(stationId, from.value, to.value, state.resolution), blob, 'text/csv;charset=utf-8');
    } catch (error) {
      summaryBar.append(node('p', `Không tải được CSV: ${error.message}`, 'station-small'));
    }
  });

  return { section, load };
}

// ---------------------------------------------------------------- Legacy variable explorer (inside <details>)
function frameSvg(frame, result, domain) {
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', '0 0 600 110'); svg.setAttribute('preserveAspectRatio', 'none'); svg.setAttribute('class', 'station-chart');
  svg.setAttribute('role', 'img'); svg.setAttribute('aria-label', `${frame.variables.map(v => v.label).join(', ')} (${frame.unit})`);
  const runs = frame.variables.map(v => ({ v, ...segments(v.points) }));
  const values = runs.flatMap(r => r.segments.flat().map(p => p.v));
  const low = values.length ? Math.min(...values) : 0, high = values.length ? Math.max(...values) : 1, span = high - low || 1;
  const [t0, t1] = domain;
  const x = t => ((t - t0) / (t1 - t0 || 1)) * 600, y = v => 92 - ((v - low) / span) * 84;
  const add = (tag, attrs) => { const e = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v); svg.append(e); return e; };
  runs.forEach((run, index) => {
    const color = COLORS[index % COLORS.length];
    for (const seg of run.segments) {
      if (seg.length > 1) add('polyline', { fill: 'none', stroke: color, 'stroke-width': 1.2, 'vector-effect': 'non-scaling-stroke', points: seg.map(p => `${x(p.t).toFixed(1)},${y(p.v).toFixed(1)}`).join(' ') });
      else add('circle', { cx: x(seg[0].t).toFixed(1), cy: y(seg[0].v).toFixed(1), r: 2, fill: color });
    }
    for (const gap of run.gaps) {
      const gx = x(Date.parse(`${gap.time.slice(0, 10)}T00:00:00Z`));
      add('line', { x1: gx, x2: gx, y1: 100, y2: 108, stroke: gap.status === 'WITHHELD' ? '#7c3aed' : '#94a3b8', 'stroke-width': 1, 'vector-effect': 'non-scaling-stroke' });
    }
  });
  return { svg, low, high, runs };
}
function chartBlock(result) {
  const out = node('div', undefined, 'station-charts');
  const { frames, withheld } = unitFrames(result.variables);
  const domain = [Date.parse(`${result.date_from}T00:00:00Z`), Date.parse(`${result.date_to}T23:59:00Z`)];
  out.append(node('p', `Trục thời gian chung ${result.date_from} đến ${result.date_to} · độ phân giải ${RESOLUTION[result.resolution]} · giờ địa phương UTC+7.`, 'station-small'));
  for (const frame of frames) {
    const block = node('figure', undefined, 'station-frame');
    const { svg, low, high, runs } = frameSvg(frame, result, domain);
    const legend = node('figcaption');
    legend.append(node('strong', `${frame.unit}`), document.createTextNode(` · ${low.toLocaleString('vi-VN', { maximumFractionDigits: 2 })} đến ${high.toLocaleString('vi-VN', { maximumFractionDigits: 2 })} · `));
    runs.forEach((run, i) => {
      const chip = node('span', `${run.v.label} (${STATISTIC[run.v.statistic] || run.v.statistic}${run.segments.length ? '' : ' · không có số liệu'})`, 'station-chip');
      chip.style.borderColor = COLORS[i % COLORS.length];
      legend.append(chip);
    });
    block.append(svg, legend, node('small', frame.variables.map(v => `${v.label}: ${v.source} · ${v.licence}`).join(' | ')));
    out.append(block);
  }
  if (withheld.length) out.append(node('p', `Chưa hiển thị (cần đăng nhập nhân viên): ${withheld.map(v => v.label).join(', ')}.`, 'station-small station-withheld'));
  return out;
}

function explorerSection(info) {
  const details = node('details', undefined, 'st-explorer-details');
  details.append(node('summary', 'Trình khám phá từng biến riêng lẻ & xuất CSV dạng dọc (nâng cao)'));
  const start = requestedDay ? defaultRange(requestedDay) : defaultRange(info.station.last || new Date().toISOString().slice(0, 10));
  const state = { from: start.date_from, to: start.date_to, resolution: 'auto', statistic: 'at_07h', vars: new Set(['salinity']), last: null };
  const from = node('input'), to = node('input'), month = node('input');
  from.type = to.type = 'date'; month.type = 'month';
  from.value = state.from; to.value = state.to; month.value = state.to.slice(0, 7);
  const resolution = select(Object.entries(RESOLUTION), 'auto', 'Độ phân giải');
  const statistic = select([['at_07h', 'Lúc 07h'], ['daily_max', 'Cực đại ngày']], 'at_07h', 'Kiểu số liệu');
  const controls = node('div', undefined, 'station-controls');
  controls.append(field('Từ ngày', from), field('Đến ngày', to), field('Tháng', month), field('Độ phân giải', resolution), field('Kiểu số liệu', statistic));
  const picks = node('fieldset', undefined, 'station-picks');
  picks.append(node('legend', 'Biến hiển thị'));
  for (const group of info.groups) {
    const available = group.variables.filter(v => v.first);
    if (!available.length) continue;
    const box = node('div', undefined, 'station-pick-group');
    box.append(node('strong', group.label));
    for (const variable of available) {
      const input = node('input'); input.type = 'checkbox'; input.value = variable.id; input.checked = state.vars.has(variable.id);
      input.addEventListener('change', () => { if (input.checked) state.vars.add(variable.id); else state.vars.delete(variable.id); draw(); });
      const label = node('label'); label.append(input, document.createTextNode(` ${variable.label} (${variable.unit || '—'})${variable.accessible ? '' : ' · nội bộ'}`));
      box.append(label);
    }
    picks.append(box);
  }
  const download = node('button', 'Tải CSV dọc'); download.type = 'button';
  const status = node('p', '', 'station-small'); status.setAttribute('role', 'status');
  const output = node('div');
  details.append(controls, picks, Object.assign(node('div', undefined, 'station-actions'), {}), status, output);
  details.querySelector('.station-actions').append(download);
  const sync = () => { state.from = from.value; state.to = to.value; state.resolution = resolution.value; state.statistic = statistic.value; };
  for (const el of [from, to, resolution, statistic]) el.addEventListener('change', () => { sync(); draw(); });
  month.addEventListener('change', () => { if (!month.value) return; const r = monthRange(month.value); from.value = r.date_from; to.value = r.date_to; sync(); draw(); });
  let run = 0;
  async function draw() {
    sync();
    const mine = ++run;
    if (!state.vars.size) { output.replaceChildren(node('p', 'Chọn ít nhất một biến.')); return; }
    if (!state.from || !state.to || state.from > state.to) { output.replaceChildren(node('p', 'Khoảng ngày chưa hợp lệ.')); return; }
    status.textContent = `Đang đọc ${spanDays(state.from, state.to)} ngày…`;
    try {
      const result = await api(`/series?${seriesQuery({ vars: [...state.vars], from: state.from, to: state.to, resolution: state.resolution, statistic: state.statistic })}`);
      if (mine !== run) return;
      state.last = result;
      status.textContent = `Độ phân giải áp dụng: ${RESOLUTION[result.resolution]}. ${result.rows.length} dòng.`;
      output.replaceChildren(chartBlock(result));
    } catch (error) { if (mine === run) { status.textContent = ''; output.replaceChildren(node('p', `Chưa đọc được: ${error.message}`)); } }
  }
  details.addEventListener('toggle', () => { if (details.open && !state.last) draw(); });
  download.addEventListener('click', async () => {
    sync();
    const query = seriesQuery({ vars: [...state.vars], from: state.from, to: state.to, resolution: state.resolution, statistic: state.statistic });
    try {
      const response = await fetch(`/api/v1/workspace/station-research/stations/${encodeURIComponent(stationId)}/series.csv?${query}`, { headers: getAuthorizationHeader() });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      save(csvName(stationId, state.from, state.to, state.last?.resolution || state.resolution), '\uFEFF' + await response.text(), 'text/csv;charset=utf-8');
    } catch (error) { status.textContent = `Không tải được CSV: ${error.message}`; }
  });
  return details;
}

// ---------------------------------------------------------------- Model inputs & comparison
const HORIZONS = [1, 3, 7];
const horizonText = h => `D + ${h}`;
function modelSection(info) {
  const mi = info.model_inputs;
  const v2 = mi.direct_daily_v2 || {};
  const section = node('section', undefined, 'station-model');
  section.append(
    node('h2', 'Minh bạch đầu vào mô hình RF DIRECT_DAILY_V2 & Nhóm khí tượng tham khảo'),
    node('p', v2.note || mi.note, 'station-small'),
  );

  const cols = node('div', undefined, 'st-split-cards');
  const left = node('article', undefined, 'station-card');
  left.append(node('h3', 'Đầu vào trực tiếp của RF DIRECT_DAILY_V2'), badge('Sử dụng trong huấn luyện & dự báo', 'input'));
  const ul1 = node('ul', undefined, 'station-mapping');
  for (const r of v2.inputs || []) ul1.append(node('li', `${r.label} (${r.key})`));
  left.append(ul1);

  const right = node('article', undefined, 'station-card');
  right.append(node('h3', 'Khí tượng Open-Meteo kéo theo tọa độ trạm'), badge('Chỉ tham khảo & phân tích · KHÔNG đưa vào RF V2', 'ref'));
  const ul2 = node('ul', undefined, 'station-mapping');
  for (const r of v2.meteo_reference_only || []) ul2.append(node('li', `${r.label} (${r.unit})`));
  right.append(ul2);
  cols.append(left, right);
  section.append(cols);

  const horizon = select(HORIZONS.map(h => [String(h), horizonText(h)]), '1', 'Kỳ dự báo');
  const slot = node('div');
  const load = async () => {
    slot.replaceChildren(node('p', 'Đang đọc…'));
    const query = new URLSearchParams({ station_id: stationId, observation_type: 'at_07h', config: mi.primary, model: 'RF', h: horizon.value });
    try {
      const data = await workspaceAPI(`/station-research/map/compare?${query}`, { timeoutMs: 60_000 });
      const chart = compareChart(document, data);
      slot.replaceChildren(
        node('p', `${data.config} RF ${horizonText(data.horizon)} · ${data.counts.observed} ngày thực đo`, 'station-small'),
        ...(chart ? [chart, node('p', '● thực đo · — mô hình ngày có đo · ○ tái dựng ngày thiếu đo', 'station-small')] : [node('p', 'Không có chuỗi được phép hiển thị.')]),
        node('p', data.note, 'station-small'),
      );
    } catch (error) { slot.replaceChildren(node('p', `Chưa đọc được: ${error.message}`)); }
  };
  horizon.addEventListener('change', load);
  section.append(node('h3', 'Đối chiếu thực đo và mô hình theo kỳ'), field('Kỳ dự báo', horizon), slot);
  load();
  return section;
}

// ---------------------------------------------------------------- boot
async function boot() {
  if (!stationId) { main.replaceChildren(node('p', 'Thiếu mã trạm. Mở trang này từ thẻ trạm trên bản đồ.')); return; }
  const access = document.getElementById('stationAccess');
  if (standalone) await restoreSessionFromStorage();
  const user = getCurrentUser();
  if (access) access.textContent = user ? `Đã đăng nhập: ${user.display_name || user.username}` : 'Khách: chỉ xem nguồn công khai. Đăng nhập nhân viên ở trang bản đồ để xem thêm.';
  try {
    const [info, latest] = await Promise.all([api('/page'), api('/latest')]);
    if (standalone) document.title = `${info.station.name} · Trang trạm`;
    const mode = node('div', undefined, 'station-mode');
    mode.setAttribute('role', 'tablist'); mode.setAttribute('aria-label', 'Chế độ xem trạm');
    const nowButton = node('button', 'Hiện tại (Near Real-time)');
    const historyButton = node('button', 'Lịch sử & Phân tích');
    nowButton.type = historyButton.type = 'button';
    nowButton.setAttribute('role', 'tab'); historyButton.setAttribute('role', 'tab');

    const latestPane = latestCards(latest);
    const { section: contPane, load: loadContinuous } = continuousSection(info, latest.today);
    const historyPane = node('div', undefined, 'station-history-tab');
    historyPane.append(contPane, modelSection(info), explorerSection(info));

    const show = which => {
      latestPane.hidden = which !== 'latest';
      historyPane.hidden = which !== 'history';
      nowButton.setAttribute('aria-selected', String(which === 'latest'));
      nowButton.setAttribute('aria-pressed', String(which === 'latest'));
      historyButton.setAttribute('aria-selected', String(which === 'history'));
      historyButton.setAttribute('aria-pressed', String(which === 'history'));
      if (which === 'history' && !historyPane.dataset.drawn) {
        historyPane.dataset.drawn = '1';
        loadContinuous();
      }
    };
    nowButton.addEventListener('click', () => show('latest'));
    historyButton.addEventListener('click', () => show('history'));
    mode.append(nowButton, historyButton);
    main.replaceChildren(header(info), mode, latestPane, historyPane);
    show(requestedDay ? 'history' : 'latest');
  } catch (error) {
    main.replaceChildren(node('p', `Chưa đọc được trạm này: ${error.message}`));
  }
}

export function mountStationData(host, id, day = null) {
  standalone = false; main = host; stationId = id || ''; requestedDay = DAY.test(day || '') ? day : null;
  return boot();
}
if (typeof document !== 'undefined' && document.getElementById('stationMain')) {
  const params = new URLSearchParams(location.search);
  standalone = true; main = document.getElementById('stationMain'); stationId = params.get('id') || '';
  requestedDay = DAY.test(params.get('date') || '') ? params.get('date') : null;
  boot();
}
