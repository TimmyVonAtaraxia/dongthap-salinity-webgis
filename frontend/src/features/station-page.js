import { workspaceAPI } from '../shared/workspace-api.js';
import { node, save } from '../shared/ui.js';
import { getAuthorizationHeader, getCurrentUser, restoreSessionFromStorage } from '../auth/auth-service.js';
import { compareChart } from './compare-chart.js';
import { csvName, defaultRange, monthRange, segments, seriesQuery, spanDays, unitFrames } from './station-page-model.js';

// Station data page. Everything shown comes from /station-research/stations/{id}/{page,latest,series}; no model runs in the browser.
const KIND = { MEASURED: 'đo', DERIVED: 'dẫn xuất', MODEL: 'mô hình', REANALYSIS: 'tái phân tích', GRID: 'ô lưới' };
const AVAILABILITY = { LIVE: 'cập nhật trực tiếp', SNAPSHOT: 'bản lưu nghiên cứu', NONE: 'chưa có' };
const STATISTIC = { at_07h: 'lúc 07h', daily_max: 'cực đại ngày', daily_mean: 'trung bình ngày', daily_value: 'giá trị ngày', hourly: 'theo giờ' };
const RESOLUTION = { auto: 'Tự chọn', hour: 'Giờ', day: 'Ngày', week: 'Tuần', month: 'Tháng' };
const COLORS = ['#0f766e', '#b45309', '#4338ca', '#be123c'];
const NS = 'http://www.w3.org/2000/svg';
const TABLE_CAP = 5000;
const DAY = /^\d{4}-\d{2}-\d{2}$/;
let stationId = '', requestedDay = null, main = null, standalone = false;
const fmt = value => Number.isFinite(value) ? value.toLocaleString('vi-VN', { maximumFractionDigits: 3 }) : '—';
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

// ---------------------------------------------------------------- header + mapping
function header(info) {
  const s = info.station, m = info.mapping;
  const lines = [
    `${s.branch || '—'} · ${s.chainage_km != null ? `${fmt(s.chainage_km)} km dọc sông từ cửa` : 'chưa có km dọc sông'} · tọa độ ${s.coordinate_quality || '—'}`,
    `Số liệu trạm: ${s.first || '—'} đến ${s.last || '—'} · danh mục ${s.catalog_version}`];
  const mapList = node('ul', undefined, 'station-mapping');
  mapList.append(
    node('li', `Triều và gió/khí áp biển: ô ngoài ${m.mouth.label}${m.mouth.proxy ? ' (đại diện, trạm chưa thuộc cửa riêng)' : ''} · ${KIND[m.mouth.kind]}${m.mouth.distance_km != null ? ` · ${fmt(m.mouth.distance_km)} km ${m.mouth.distance_basis}` : ''}`),
    node('li', `Thủy văn thượng nguồn: ${m.hydro.map(h => h.label).join(', ')}`),
    node('li', `Khí tượng: ô lưới ${m.meteo.cell}${m.meteo.own_cell ? ' (ô riêng của trạm)' : ' (ô đại diện)'}${m.meteo.distance_km != null ? ` · cách ${fmt(m.meteo.distance_km)} km` : ''}`));
  const head = node('section', undefined, 'station-head');
  const info_ = node('details', undefined, 'station-source-info');
  info_.append(node('summary', 'ⓘ Nguồn dữ liệu'), ...lines.map(l => node('p', l, 'station-small')), mapList);
  head.append(node('h1', s.name), info_);
  return head;
}

// ---------------------------------------------------------------- latest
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
function latestCards(latest) {
  const section = node('section', undefined, 'station-latest');
  section.append(node('h2', 'Gần nhất'), node('p', latest.note, 'station-small'));
  const grid = node('div', undefined, 'station-cards');
  for (const group of latest.groups) {
    const card = node('article', undefined, 'station-card');
    card.append(node('h3', group.label));
    for (const item of group.items) {
      const row = node('div', undefined, `station-item status-${item.status.toLowerCase()}`);
      row.append(node('span', item.label, 'station-item-label'));
      if (item.status === 'AVAILABLE') {
        row.append(node('strong', `${fmt(item.value)} ${item.unit}`),
          node('small', `${item.time} · ${item.source} · ${KIND[item.kind] || item.kind} · ${AVAILABILITY[item.availability]}`));
        if (item.hourly?.length > 1) row.append(sparkline(item.hourly));
      } else row.append(node('strong', item.status === 'WITHHELD' ? 'Hạn chế công bố' : 'Chưa có số liệu'),
        ...(item.reason ? [node('small', item.reason)] : []));
      card.append(row);
    }
    grid.append(card);
  }
  section.append(grid);
  return section;
}

// ---------------------------------------------------------------- history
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
    // a day with no number is a tick on the baseline, never a point at zero; restricted days use another colour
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
  out.append(node('p', `Trục thời gian chung ${result.date_from} đến ${result.date_to} · độ phân giải ${RESOLUTION[result.resolution]} · giờ địa phương UTC+7. Vạch xám dưới khung = ngày không có số liệu; vạch tím = nguồn hạn chế công bố. Chưa tính tương quan.`, 'station-small'));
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
const TABLE_ROWS = 7;
function tableBlock(result) {
  const wrap = node('div', undefined, 'station-table-wrap');
  const shown = result.variables.filter(v => !v.withheld && v.points.some(p => p.value != null));
  const byTime = new Map();
  for (const v of shown) for (const p of v.points) if (p.value != null) { if (!byTime.has(p.time)) byTime.set(p.time, new Map()); byTime.get(p.time).set(v.id, p.value); }
  const times = [...byTime.keys()].sort().reverse().slice(0, TABLE_ROWS);
  if (!times.length) { wrap.append(node('p', 'Không có số liệu trong khoảng đã chọn.', 'station-small')); return wrap; }
  const table = node('table', undefined, 'station-table');
  table.append(Object.assign(node('caption'), { textContent: `${times.length} mốc gần nhất có số liệu trong khoảng đã chọn · tệp CSV có đủ ${result.rows.length} dòng` }));
  const head = node('tr');
  for (const name of ['Thời điểm', ...shown.map(v => `${v.label} (${v.unit || '—'})`)]) head.append(node('th', name));
  const thead = node('thead'); thead.append(head); table.append(thead);
  const body = node('tbody');
  for (const time of times) {
    const tr = node('tr');
    tr.append(node('td', time.slice(0, 16).replace('T', ' ')), ...shown.map(v => node('td', byTime.get(time).has(v.id) ? fmt(byTime.get(time).get(v.id)) : '—')));
    body.append(tr);
  }
  table.append(body);
  wrap.append(table);
  return wrap;
}

function historySection(info) {
  const section = node('section', undefined, 'station-history');
  const { primary } = info.model_inputs;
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
    const available = group.variables.filter(v => v.first);      // a variable without any value for this station is not offered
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
  const download = node('button', 'Tải CSV'); download.type = 'button';
  const status = node('p', '', 'station-small'); status.setAttribute('role', 'status');
  const output = node('div');
  section.append(node('h2', 'Lịch sử'), controls, picks, node('div', undefined, 'station-actions'), status, output);
  section.querySelector('.station-actions').append(download);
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
      status.textContent = `Độ phân giải áp dụng: ${RESOLUTION[result.resolution]}${state.resolution === 'auto' ? ` (tự chọn theo ${spanDays(state.from, state.to)} ngày)` : ''}. ${result.rows.length} dòng.`;
      output.replaceChildren(chartBlock(result), tableBlock(result));
    } catch (error) { if (mine === run) { status.textContent = ''; output.replaceChildren(node('p', `Chưa đọc được: ${error.message}`)); } }
  }
  download.addEventListener('click', async () => {
    sync();
    const query = seriesQuery({ vars: [...state.vars], from: state.from, to: state.to, resolution: state.resolution, statistic: state.statistic });
    try {
      const response = await fetch(`/api/v1/workspace/station-research/stations/${encodeURIComponent(stationId)}/series.csv?${query}`, { headers: getAuthorizationHeader() });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      save(csvName(stationId, state.from, state.to, state.last?.resolution || state.resolution), '﻿' + await response.text(), 'text/csv;charset=utf-8');
    } catch (error) { status.textContent = `Không tải được CSV: ${error.message}`; }
  });
  section.dataset.primary = primary;
  return { section, draw };
}

// ---------------------------------------------------------------- model inputs
const HORIZONS = [1, 3, 7];     // the stored out-of-sample predictions exist for these horizons only
const horizonText = h => `D + ${h}`;
function modelSection(info) {
  const mi = info.model_inputs;
  const have = new Set(info.groups.flatMap(g => g.variables.filter(v => v.first).map(v => v.id)));
  const used = mi.rows.filter(row => row[mi.primary] && have.has(row.id));
  const section = node('section', undefined, 'station-model');
  section.append(node('h2', 'Đầu vào & Mô hình sử dụng'),
    node('p', `Mô hình: ${mi.primary} · Random Forest. Biến đích: độ mặn 07 giờ (g/L). Chỉ liệt kê biến mô hình dùng và trạm này có số liệu.`, 'station-small'));
  const table = node('table', undefined, 'station-table');
  const head = node('tr');
  for (const name of ['Biến đầu vào', 'Nhóm']) head.append(node('th', name));
  table.append(head);
  for (const row of used) {
    const tr = node('tr');
    tr.append(node('td', `${row.label}${row.unit ? ` (${row.unit})` : ''}`), node('td', row.group));
    table.append(tr);
  }
  section.append(table);
  const horizon = select(HORIZONS.map(h => [String(h), horizonText(h)]), '1', 'Kỳ dự báo');
  const slot = node('div');
  const load = async () => {
    slot.replaceChildren(node('p', 'Đang đọc…'));
    const query = new URLSearchParams({ station_id: stationId, observation_type: 'at_07h', config: mi.primary, model: 'RF', h: horizon.value });
    try {
      const data = await workspaceAPI(`/station-research/map/compare?${query}`, { timeoutMs: 60_000 });
      const chart = compareChart(document, data);
      slot.replaceChildren(node('p', `${data.config} RF ${horizonText(data.horizon)} · ${data.counts.observed} ngày thực đo`, 'station-small'),
        ...(chart ? [chart, node('p', '● thực đo · — mô hình ngày có đo · ○ tái dựng ngày thiếu đo', 'station-small')] : [node('p', 'Không có chuỗi được phép hiển thị.')]), node('p', data.note, 'station-small'));
    } catch (error) { slot.replaceChildren(node('p', `Chưa đọc được: ${error.message}`)); }
  };
  horizon.addEventListener('change', load);
  section.append(node('h3', 'Thực đo và mô hình'), field('Kỳ dự báo', horizon), slot);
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
    const mode = node('div', undefined, 'station-mode'); mode.setAttribute('role', 'group'); mode.setAttribute('aria-label', 'Chế độ xem');
    const nowButton = node('button', 'Gần nhất'), historyButton = node('button', 'Lịch sử');
    nowButton.type = historyButton.type = 'button';
    const latestPane = latestCards(latest);
    const { section: historyPane, draw } = historySection(info);
    const show = which => {
      latestPane.hidden = which !== 'latest'; historyPane.hidden = which !== 'history';
      nowButton.setAttribute('aria-pressed', String(which === 'latest')); historyButton.setAttribute('aria-pressed', String(which === 'history'));
      if (which === 'history' && !historyPane.dataset.drawn) { historyPane.dataset.drawn = '1'; draw(); }
    };
    nowButton.addEventListener('click', () => show('latest')); historyButton.addEventListener('click', () => show('history'));
    mode.append(nowButton, historyButton);
    main.replaceChildren(header(info), mode, latestPane, historyPane, modelSection(info));
    show(requestedDay ? 'history' : 'latest');
  } catch (error) {
    main.replaceChildren(node('p', `Chưa đọc được trạm này: ${error.message}`));
  }
}
// Embedded in the map workspace: the host section is refilled for each station (and each login state).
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
