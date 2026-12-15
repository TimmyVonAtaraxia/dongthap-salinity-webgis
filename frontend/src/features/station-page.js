import { fmtSalinity, fmtTideMetres } from '../shared/format.js';
import { dayLabel } from '../shared/day-label.js';
import { modelVsObservedSection } from './model-vs-observed.js';
import { workspaceAPI } from '../shared/workspace-api.js';
import { node, save } from '../shared/ui.js';
import { getAuthorizationHeader, getCurrentUser, restoreSessionFromStorage } from '../auth/auth-service.js';
import { compareChart } from './compare-chart.js';
import {
  PERIOD_PRESETS,
  bucketValueLabel,
  continuousCsvName,
  continuousQuery,
  csvName,
  defaultRange,
  effectiveAnchorDate,
  forecastChartEnd,
  formatWindDir,
  monthRange,
  paginateRows,
  periodRange,
  plotPointerRatio,
  segments,
  seriesQuery,
  shiftRange,
  spanDays,
  unitFrames,
} from './station-page-model.js';
import { sortStationsByCoverage, splitStationPickerGroups, stationOptionLabel } from './map-reading.js';

// Station data panel & standalone page: 4-layer RYNAN-inspired layout + Continuous Data Explorer.
// Everything shown comes from /station-research/stations/{id}/*; no value is invented on missing days.
const KIND = { MEASURED: 'đo', DERIVED: 'dẫn xuất', MODEL: 'mô hình', REANALYSIS: 'tái phân tích', GRID: 'ô lưới' };
const AVAILABILITY = { LIVE: 'cập nhật trực tiếp', SNAPSHOT: 'bản lưu nghiên cứu', MODEL_TODAY: 'mô hình hôm nay', NONE: 'chưa có' };
const STATISTIC = { at_07h: 'lúc 07h', daily_max: 'cực đại ngày', daily_mean: 'trung bình ngày', daily_value: 'giá trị ngày', hourly: 'theo giờ', bulletin_max: 'cực đại theo bản tin', app_daily_max: 'cực đại ngày theo app (chưa xác minh)', period_max: 'cực đại kỳ theo bản tin', campaign_sample: 'mẫu đợt khảo sát', app_instant: 'số đọc tức thời (app MEKONG)', sampled_daily_max: 'lớn nhất trong các mốc đã thu thập' };
const STAT_LABEL = { at_07h: 'Lúc 07h', daily_max: 'Cực đại ngày (đỉnh triều)', bulletin_max: 'Cực đại theo bản tin', app_daily_max: 'Cực đại ngày theo app ĐBSCL V2 (chưa xác minh)', period_max: 'Cực đại kỳ theo bản tin', campaign_sample: 'Mẫu đợt khảo sát', app_instant: 'Số đọc tức thời theo app MEKONG', sampled_daily_max: 'Lớn nhất trong các mốc đã thu thập' };
// statistics the station really has (from the salinity variable), each its own series; never merged across kinds
function statisticOptions(info) {
  const salinity = (info.groups || []).flatMap(g => g.variables || []).find(v => v.id === 'salinity');
  const ids = salinity?.statistics?.length ? salinity.statistics : ['at_07h', 'daily_max'];
  return ids.map(id => [id, salinity?.statistic_labels?.[id] || STAT_LABEL[id] || id]);
}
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
const PARAM_TABS = [
  ['salinity', 'Độ mặn', 'Thực đo & Dự báo', 'input', 'Mô hình Random Forest DIRECT_DAILY_V2'],
  ['tide', 'Thủy triều', 'Triều thiên văn tham chiếu', 'input', 'Mô hình triều thiên văn FES2022b (đầu vào mô hình dự báo)'],
  ['rain', 'Lượng mưa', 'Dữ liệu khí tượng tham khảo', 'ref', 'Nguồn khí tượng Open-Meteo'],
  ['temp', 'Nhiệt độ', 'Dữ liệu khí tượng tham khảo', 'ref', 'Nguồn khí tượng Open-Meteo'],
  ['wind', 'Gió', 'Dữ liệu khí tượng tham khảo', 'ref', 'Nguồn khí tượng Open-Meteo'],
];

let stationId = '', requestedDay = null, main = null, standalone = false, mountOptions = {};
let catalogPromise = null;
// actual reading time for instant app readings ("… · đo lúc HH:MM" in the source), so a near-07h pick is never shown as 07:00
const obsClock = r => { const m = /đo lúc (\d{2}:\d{2})/.exec(r.salinity_obs_source || ''); return m ? ` (đo lúc ${m[1]})` : ''; };
const fmt = (value, digits = 2) => (Number.isFinite(value) ? value.toLocaleString('vi-VN', { maximumFractionDigits: digits }) : '—');
const api = path => workspaceAPI(`/station-research/stations/${encodeURIComponent(stationId)}${path}`, { timeoutMs: 90_000 });

function loadCatalogStations() {
  if (!catalogPromise) {
    catalogPromise = workspaceAPI('/station-research/catalog', { timeoutMs: 60_000 })
      .then(data => data?.stations || [])
      .catch(() => []);
  }
  return catalogPromise;
}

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
function fmtStampVi(raw) {
  if (!raw) return '—';
  const s = String(raw);
  const d = /^\d{4}-\d{2}-\d{2}/.test(s) ? `${s.slice(8, 10)}/${s.slice(5, 7)}/${s.slice(0, 4)}` : s;
  return s.length >= 16 && s[10] === 'T' ? `${d} ${s.slice(11, 16)}` : d;
}
function isTideVar(item) {
  return ['tide_max', 'tide_range', 'tide_hourly'].includes(item.variable);
}
function roleTag(item) {
  if (item.variable === 'rf_today' || item.scientific_group === 'MODEL_OUTPUT') return badge('Dự báo', 'model');
  if (item.availability === 'LIVE') return badge('Trực tiếp', 'ok');
  if (isTideVar(item)) return badge('Thủy triều', 'info');
  if (item.kind === 'MEASURED') return badge('Thực đo', 'input');
  return badge('Tham khảo', 'muted');
}
function originTag(item) {
  if (item.variable === 'rf_today' || item.scientific_group === 'MODEL_OUTPUT') return 'Dự báo tham khảo';
  if (item.availability === 'LIVE') return 'Cập nhật trực tiếp';
  if (isTideVar(item)) return 'Triều thiên văn';
  if (item.kind === 'MEASURED') return 'Bản tin quan trắc';
  return 'Tham khảo';
}
function formatLatestValue(item) {
  if (item.variable === 'meteo_wind_dir') return formatWindDir(item.value);
  return `${fmt(item.value)} ${item.unit}`;
}
function salinityTone(val) {
  if (!Number.isFinite(val)) return 'muted';
  if (val >= 4) return 'risk';
  if (val >= 1) return 'caution';
  return 'safe';
}
function indexLatestVars(latest) {
  const map = new Map();
  for (const g of latest?.groups || []) {
    for (const item of g.items || []) map.set(item.variable, item);
  }
  return map;
}

// ---------------------------------------------------------------- Layer 1: Header KPI (RYNAN-inspired)
function kpiHeader(info, latest) {
  const s = info.station;
  const nr = latest?.near_realtime_summary || {};
  const vars = indexLatestVars(latest);
  const avail = varId => {
    const it = vars.get(varId);
    return it && it.status === 'AVAILABLE' && Number.isFinite(it.value) ? it : null;
  };

  const hasObs = Number.isFinite(nr.latest_observed_salinity_g_l);
  const hasRf = Number.isFinite(nr.rf_today_g_l);
  const isStaleObs = hasObs && nr.latest_observed_age_days != null && nr.latest_observed_age_days > 30;
  const primaryVal = hasObs ? nr.latest_observed_salinity_g_l : (hasRf ? nr.rf_today_g_l : null);
  const sup = Boolean(latest?.supplement);
  const supSal = sup ? vars.get('salinity') : null;
  const supClock = supSal?.time && supSal.time.length > 10 ? ` lúc ${supSal.time.slice(11, 16)}` : '';
  const rawCaption = sup && hasObs
    ? `${(STAT_LABEL[nr.latest_observed_statistic] || 'Độ mặn').toUpperCase()} GẦN NHẤT (${nr.latest_observed_salinity_date}${supClock})`
    : hasObs
    ? `ĐỘ MẶN ĐO THỰC TẾ GẦN NHẤT (${nr.latest_observed_salinity_date || '—'})`
    : (hasRf ? `DỰ BÁO HÔM NAY (${latest.today})` : `CHƯA CÓ SỐ LIỆU ĐỘ MẶN (${latest.today})`);
  const primaryCaption = isStaleObs ? `SỐ ĐO LỊCH SỬ CŨ · ${rawCaption}` : rawCaption;

  const header = node('section', undefined, 'st-kpi-header');
  const left = node('div', undefined, 'st-kpi-main');
  const titleEl = node(standalone ? 'h1' : 'h2', s.name);
  const metaRow = node('div', undefined, 'station-title-row');
  metaRow.append(
    titleEl,
    ...(s.chainage_km != null ? [badge(`Cách cửa biển ${fmt(s.chainage_km, 2)} km`, 'info')] : []),
    ...(s.lat != null && s.lon != null ? [badge(`${Number(s.lat).toFixed(4)}°N, ${Number(s.lon).toFixed(4)}°E`, 'muted')] : []),
    ...(s.branch ? [badge(s.branch, 'muted')] : []),
  );

  const readoutRow = node('div', undefined, 'st-kpi-readout');
  const bigNum = node('strong', primaryVal != null ? fmtSalinity(primaryVal) : '--', `st-kpi-value tone-${isStaleObs ? 'stale' : salinityTone(primaryVal)}`);
  readoutRow.append(bigNum, node('span', 'g/L', 'st-kpi-unit'));

  const ageLine = nr.latest_observed_age_days != null
    ? (nr.latest_observed_age_days === 0
      ? 'Bản tin mới nhất hôm nay'
      : `Bản tin gần nhất cách ${nr.latest_observed_age_days} ngày`)
    : 'Số liệu theo bản tin quan trắc';
  const honestyText = hasObs
    ? ageLine
    : `Chưa có bản tin công khai${nr.latest_observed_salinity_date ? ` (${nr.latest_observed_salinity_date})` : ''}`;

  const pillRow = node('div', undefined, 'station-nrt-pills');
  if (isStaleObs) pillRow.append(badge(`Dữ liệu cũ (cách ${nr.latest_observed_age_days} ngày) · không phải hiện tại`, 'warn'));
  if (sup) pillRow.append(badge('Điểm bổ sung nội bộ · không có mô hình RF', 'muted'));
  else pillRow.append(
    Object.assign(badge(`Dự báo hôm nay (${latest.today}): ${hasRf ? `${fmtSalinity(nr.rf_today_g_l)} g/L` : 'Chưa có'}`, hasRf ? 'model' : 'muted'), { title: 'Mô hình dự báo ngày' }),
    Object.assign(badge(nr.weather_availability === 'LIVE' ? 'Thời tiết: Cập nhật trực tiếp' : 'Thời tiết: Kho lưu trữ', nr.weather_availability === 'LIVE' ? 'ok' : 'warn'), { title: 'Nguồn khí tượng Open-Meteo' }),
  );
  left.append(metaRow, node('div', primaryCaption, 'st-kpi-caption'), readoutRow, node('p', sup ? nr.honesty_note : honestyText, 'st-kpi-sub'), pillRow);
  if (sup) {   // own readings only: no borrowed weather or FES tide tiles
    const tiles = node('div', undefined, 'st-kpi-metrics');
    for (const id of ['app_water_level', 'app_ph']) {
      const it = avail(id);
      if (!it) continue;
      const box = node('div', undefined, 'st-kpi-tile');
      box.append(node('span', it.label, 'st-kpi-tile-label'), node('strong', `${fmt(it.value, 2)} ${it.unit || ''}`, 'st-kpi-tile-val'), node('small', it.time ? it.time.slice(0, 16).replace('T', ' ') : '', 'st-kpi-tile-src'));
      tiles.append(box);
    }
    header.append(left, tiles);
    return header;
  }

  // Right 2x2 weather & astronomical tide cards
  const tempIt = avail('meteo_temp');
  const rainIt = avail('meteo_precip');
  const windIt = avail('meteo_wind_speed');
  const windDirIt = avail('meteo_wind_dir');
  const tideIt = avail('tide_max');

  const windText = windIt
    ? `${fmt(windIt.value, 1)} m/s${windDirIt ? ` · ${formatWindDir(windDirIt.value)}` : ''}`
    : '--';
  const tile = (label, value, sourceTag) => {
    const box = node('div', undefined, 'st-kpi-tile');
    box.append(node('span', label, 'st-kpi-tile-label'), node('strong', value, 'st-kpi-tile-val'), node('small', sourceTag, 'st-kpi-tile-src'));
    return box;
  };
  const right = node('div', undefined, 'st-kpi-metrics');
  right.append(
    tile('Nhiệt độ', tempIt ? `${fmt(tempIt.value, 1)} °C` : '--', tempIt ? 'Khí tượng' : 'Chưa có'),
    tile('Mưa 24h', rainIt ? `${fmt(rainIt.value, 1)} mm` : '--', rainIt ? 'Khí tượng' : 'Chưa có'),
    tile('Gió', windText, windIt ? 'Khí tượng' : 'Chưa có'),
    tile('Đỉnh triều dự tính', tideIt ? `${fmtTideMetres(tideIt.value)} m` : '--', tideIt ? 'Triều thiên văn' : 'Chưa có'),
  );

  header.append(left, right);
  return header;
}

// ---------------------------------------------------------------- Near Real-time Cards (Forecast / NRT mode)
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
  const banner = node('div', undefined, 'station-honesty-banner');
  banner.append(
    node('strong', `Tổng hợp tình hình & dự báo hôm nay (${fmtStampVi(latest.today)})`),
    node('p', 'Độ mặn thực đo theo bản tin gần nhất, kết hợp dự báo độ mặn hôm nay, mực thủy triều và thời tiết hiện tại; nên đo kiểm tra thực tế tại cống trước khi lấy nước.', 'station-small'),
  );
  section.append(banner);

  const grid = node('div', undefined, 'station-cards');
  for (const group of latest.groups) {
    const card = node('article', undefined, 'station-card');
    card.append(node('h3', group.label));
    for (const item of group.items) {
      const row = node('div', undefined, `station-item status-${item.status.toLowerCase()}`);
      const top = node('div', undefined, 'station-item-head');
      const itemLabel = item.variable === 'rf_today' ? 'Độ mặn dự báo hôm nay' : item.label;
      top.append(node('span', itemLabel, 'station-item-label'), roleTag(item));
      row.append(top);
      if (item.status === 'AVAILABLE') {
        const ageNote = item.age_days != null ? ` · cách ${item.age_days} ngày` : '';
        row.append(
          node('strong', formatLatestValue(item)),
          node('small', `${fmtStampVi(item.time)}${ageNote} · ${originTag(item)}`),
        );
        if (item.hourly?.length > 1) row.append(sparkline(item.hourly));
      } else {
        const reason = item.reason && item.reason.includes('DIRECT_DAILY_V2')
          ? 'Trạm chưa có dữ liệu dự báo.'
          : item.reason;
        row.append(
          node('strong', item.status === 'WITHHELD' ? 'Hạn chế công bố' : 'Chưa có số liệu'),
          ...(reason ? [node('small', reason)] : []),
        );
      }
      card.append(row);
    }
    grid.append(card);
  }
  section.append(grid);
  return section;
}

// ---------------------------------------------------------------- Clean Parameter SVG Charts (Layer 4)
function buildSvgHelper(svg) {
  return (tag, attrs, text) => {
    const el = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
    if (text !== undefined) el.textContent = text;
    svg.append(el);
    return el;
  };
}

function drawLineSeries(add, rows, key, x, y, color, dash = null, width = 1.9) {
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
}

function continuousSalinityChart(rows, resolution, showThresholds = true) {
  if (!rows.length) return node('p', 'Không có dòng dữ liệu trong khoảng đã chọn.', 'station-small');
  const W = 820, H = 260, M = { l: 50, r: 18, t: 28, b: 34 };
  const wrap = node('div', undefined, 'st-chart-wrap');
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.setAttribute('class', 'st-svg'); svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', 'Biểu đồ độ mặn thực đo và dự báo mô hình');
  const add = buildSvgHelper(svg);

  const values = rows.flatMap(r => [r.salinity_obs_max_g_l, r.salinity_obs_avg_g_l, r.salinity_rf_avg_g_l]).filter(Number.isFinite);
  const top = Math.max(showThresholds ? 4.5 : 0.5, ...(values.length ? values : [0.5])) * 1.1;
  const n = rows.length;
  const x = i => M.l + (n <= 1 ? 0.5 : i / (n - 1)) * (W - M.l - M.r);
  const y = v => H - M.b - (v / top) * (H - M.t - M.b);

  for (let i = 0; i <= 4; i++) {
    const val = (top * i) / 4;
    add('line', { x1: M.l, x2: W - M.r, y1: y(val), y2: y(val), stroke: '#e2e8f0', 'stroke-width': 1 });
    add('text', { x: M.l - 6, y: y(val) + 4, 'text-anchor': 'end', 'font-size': 11, fill: '#475569' }, fmt(val, 1));
  }
  add('text', { x: 8, y: M.t - 10, 'font-size': 11, fill: '#475569' }, 'Độ mặn (g/L)');

  if (showThresholds) {
    for (const [thr, color, lbl] of [[1, '#d97706', 'Ngưỡng 1 g/L'], [4, '#dc2626', 'Ngưỡng 4 g/L']]) {
      if (thr <= top) {
        add('line', { x1: M.l, x2: W - M.r, y1: y(thr), y2: y(thr), stroke: color, 'stroke-width': 1.4, 'stroke-dasharray': '5 4' });
        add('text', { x: W - M.r - 4, y: y(thr) - 4, 'text-anchor': 'end', 'font-size': 10.5, fill: color, 'font-weight': 600 }, lbl);
      }
    }
  }

  const step = Math.max(1, Math.floor((n - 1) / 5));
  for (let i = 0; i < n; i += step) {
    if (n > 1 && i > 0 && x(n - 1) - x(i) < 70) continue;
    add('text', { x: x(i), y: H - 10, 'text-anchor': i === 0 ? 'start' : 'middle', 'font-size': 10.5, fill: '#475569' }, rows[i].bucket_date);
  }
  if (n > 1) add('text', { x: x(n - 1), y: H - 10, 'text-anchor': 'end', 'font-size': 10.5, fill: '#475569' }, rows[n - 1].bucket_date);
  add('line', { x1: M.l, x2: W - M.r, y1: H - M.b, y2: H - M.b, stroke: '#94a3b8' });

  drawLineSeries(add, rows, 'salinity_rf_avg_g_l', x, y, '#7c3aed', '5 3', 1.7);
  if (resolution !== 'day') drawLineSeries(add, rows, 'salinity_obs_max_g_l', x, y, '#be123c', null, 1.8);
  drawLineSeries(add, rows, 'salinity_obs_avg_g_l', x, y, '#0f766e', null, 2.2);

  const tip = node('div', undefined, 'st-tip'); tip.hidden = true;
  const cursor = add('line', { x1: M.l, x2: M.l, y1: M.t, y2: H - M.b, stroke: '#0f172a', 'stroke-width': 1, 'stroke-dasharray': '3 3', visibility: 'hidden' });
  const hit = add('rect', { x: M.l, y: M.t, width: W - M.l - M.r, height: H - M.t - M.b, fill: 'transparent' });
  svg.addEventListener('pointermove', ev => {
    const rect = hit.getBoundingClientRect();
    const ratio = plotPointerRatio(ev.clientX, ev.clientY, rect);
    if (ratio === null) { cursor.setAttribute('visibility', 'hidden'); tip.hidden = true; return; }
    const idx = Math.round(ratio * (n - 1));
    const r = rows[idx];
    if (!r) return;
    cursor.setAttribute('x1', String(x(idx))); cursor.setAttribute('x2', String(x(idx))); cursor.setAttribute('visibility', 'visible');
    const obsTxt = r.salinity_obs_avg_g_l != null
      ? (resolution === 'day' ? `${fmt(r.salinity_obs_avg_g_l)} g/L${obsClock(r)}` : `TB ${fmt(r.salinity_obs_avg_g_l)} · Max ${fmt(r.salinity_obs_max_g_l)} g/L (${r.salinity_obs_days} ngày)`)
      : 'NULL (thiếu bản tin)';
    const rfTxt = r.salinity_rf_avg_g_l != null
      ? (resolution === 'day' ? `${fmt(r.salinity_rf_avg_g_l)} g/L` : `TB ${fmt(r.salinity_rf_avg_g_l)} · Max ${fmt(r.salinity_rf_max_g_l)} g/L`)
      : '—';
    tip.replaceChildren(
      node('strong', r.bucket_date),
      node('span', `Thực đo: ${obsTxt}`),
      node('span', `Dự báo: ${rfTxt}`),
      node('span', `Triều Max: ${fmtTideMetres(r.tide_max_peak_cm)} m · Mưa: ${fmt(r.precip_total_mm, 1)} mm · Nhiệt: ${fmt(r.temp_avg_c, 1)} °C`),
    );
    tip.hidden = false;
    const wrapRect = wrap.getBoundingClientRect();
    const xRatio = n <= 1 ? 0.5 : idx / (n - 1);
    const tipPct = ((rect.left - wrapRect.left + xRatio * rect.width) / Math.max(1, wrapRect.width)) * 100;
    tip.style.left = `${Math.min(72, Math.max(6, tipPct))}%`;
  });
  svg.addEventListener('pointerleave', () => { cursor.setAttribute('visibility', 'hidden'); tip.hidden = true; });

  const legend = node('div', undefined, 'st-chart-legend');
  legend.append(
    badge(`Thực đo (${resolution === 'day' ? 'Ngày' : 'TB'})`, 'input'),
    ...(resolution !== 'day' ? [badge('Thực đo (Đỉnh Max)', 'bad')] : []),
    Object.assign(badge('Dự báo mô hình (nét đứt)', 'model'), { title: 'Mô hình Random Forest DIRECT_DAILY_V2' }),
    badge(`Tổng hợp: ${bucketValueLabel(resolution)}`, 'muted'),
  );
  wrap.append(legend, svg, tip);
  return wrap;
}

const PARAM_SERIES_CONFIG = {
  tide: {
    unit: 'm',
    metres: ['tide_max_peak_cm', 'tide_max_avg_cm', 'tide_range_avg_cm'],   // stored in cm, drawn in metres
    keyA: 'tide_max_peak_cm', labelA: 'Đỉnh triều cao nhất (m)', colorA: '#0284c7',
    keyB: 'tide_range_avg_cm', labelB: 'Biên độ triều TB (m)', colorB: '#6366f1',
    tipExtra: r => `Triều đỉnh: ${fmt(r.tide_max_peak_cm, 2)} m · TB đỉnh: ${fmt(r.tide_max_avg_cm, 2)} m · Biên độ: ${fmt(r.tide_range_avg_cm, 2)} m`,
  },
  rain: {
    unit: 'mm',
    keyA: 'precip_total_mm', labelA: 'Tổng lượng mưa (mm)', colorA: '#0284c7',
    keyB: 'et0_total_mm', labelB: 'Bốc hơi ET0 (mm)', colorB: '#d97706',
    tipExtra: r => `Mưa: ${fmt(r.precip_total_mm, 1)} mm · Bốc hơi ET0: ${fmt(r.et0_total_mm, 1)} mm`,
  },
  temp: {
    unit: '°C',
    keyA: 'temp_avg_c', labelA: 'Nhiệt độ TB (°C)', colorA: '#0f766e',
    keyB: 'temp_max_c', labelB: 'Nhiệt độ Max (°C)', colorB: '#dc2626',
    tipExtra: r => `Nhiệt TB: ${fmt(r.temp_avg_c, 1)} °C · Max: ${fmt(r.temp_max_c, 1)} °C · Độ ẩm TB: ${fmt(r.rh_avg_pct, 0)}%`,
  },
  wind: {
    unit: 'm/s',
    keyA: 'wind_speed_avg_ms', labelA: 'Tốc độ gió TB (m/s)', colorA: '#0284c7',
    keyB: 'onshore_wind_avg_ms', labelB: 'Gió hướng vào bờ (m/s)', colorB: '#be123c',
    tipExtra: r => `Gió TB: ${fmt(r.wind_speed_avg_ms, 2)} m/s · Max: ${fmt(r.wind_speed_max_ms, 2)} m/s · Vào bờ: ${fmt(r.onshore_wind_avg_ms, 2)} m/s (${formatWindDir(r.wind_dir_deg)})`,
  },
};

function continuousDriverChart(rows, tabKey) {
  const cfg = PARAM_SERIES_CONFIG[tabKey];
  if (!cfg) return node('p', '');
  if (!rows.length) return node('p', 'Không có dòng dữ liệu trong khoảng đã chọn.', 'station-small');
  if (cfg.metres) rows = rows.map(r => ({ ...r, ...Object.fromEntries(cfg.metres.map(k => [k, Number.isFinite(r[k]) ? r[k] / 100 : r[k]])) }));
  const vals = rows.flatMap(r => [r[cfg.keyA], r[cfg.keyB]]).filter(Number.isFinite);
  if (!vals.length) return node('p', `Chưa có số liệu cho ${cfg.labelA}.`, 'station-small');

  const W = 820, H = 240, M = { l: 50, r: 18, t: 26, b: 34 };
  const lo = Math.min(0, ...vals), hi = Math.max(...vals, lo + 1);
  const span = hi - lo || 1;
  const n = rows.length;
  const x = i => M.l + (n <= 1 ? 0.5 : i / (n - 1)) * (W - M.l - M.r);
  const y = v => H - M.b - ((v - lo) / span) * (H - M.t - M.b);

  const wrap = node('div', undefined, 'st-chart-wrap');
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.setAttribute('class', 'st-svg'); svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', `${cfg.labelA} và ${cfg.labelB}`);
  const add = buildSvgHelper(svg);

  for (let i = 0; i <= 4; i++) {
    const val = lo + (span * i) / 4;
    add('line', { x1: M.l, x2: W - M.r, y1: y(val), y2: y(val), stroke: '#e2e8f0', 'stroke-width': 1 });
    add('text', { x: M.l - 6, y: y(val) + 4, 'text-anchor': 'end', 'font-size': 11, fill: '#475569' }, fmt(val, 1));
  }
  add('text', { x: 8, y: M.t - 9, 'font-size': 11, fill: '#475569' }, cfg.unit);

  const step = Math.max(1, Math.floor((n - 1) / 5));
  for (let i = 0; i < n; i += step) {
    if (n > 1 && i > 0 && x(n - 1) - x(i) < 70) continue;
    add('text', { x: x(i), y: H - 10, 'text-anchor': i === 0 ? 'start' : 'middle', 'font-size': 10.5, fill: '#475569' }, rows[i].bucket_date);
  }
  if (n > 1) add('text', { x: x(n - 1), y: H - 10, 'text-anchor': 'end', 'font-size': 10.5, fill: '#475569' }, rows[n - 1].bucket_date);
  add('line', { x1: M.l, x2: W - M.r, y1: H - M.b, y2: H - M.b, stroke: '#94a3b8' });

  drawLineSeries(add, rows, cfg.keyB, x, y, cfg.colorB, '4 3', 1.7);
  drawLineSeries(add, rows, cfg.keyA, x, y, cfg.colorA, null, 2.1);

  const tip = node('div', undefined, 'st-tip'); tip.hidden = true;
  const cursor = add('line', { x1: M.l, x2: M.l, y1: M.t, y2: H - M.b, stroke: '#0f172a', 'stroke-width': 1, 'stroke-dasharray': '3 3', visibility: 'hidden' });
  const hit = add('rect', { x: M.l, y: M.t, width: W - M.l - M.r, height: H - M.t - M.b, fill: 'transparent' });
  svg.addEventListener('pointermove', ev => {
    const rect = hit.getBoundingClientRect();
    const ratio = plotPointerRatio(ev.clientX, ev.clientY, rect);
    if (ratio === null) { cursor.setAttribute('visibility', 'hidden'); tip.hidden = true; return; }
    const idx = Math.round(ratio * (n - 1));
    const r = rows[idx];
    if (!r) return;
    cursor.setAttribute('x1', String(x(idx))); cursor.setAttribute('x2', String(x(idx))); cursor.setAttribute('visibility', 'visible');
    tip.replaceChildren(node('strong', r.bucket_date), node('span', cfg.tipExtra(r)));
    tip.hidden = false;
    const wrapRect = wrap.getBoundingClientRect();
    const xRatio = n <= 1 ? 0.5 : idx / (n - 1);
    const tipPct = ((rect.left - wrapRect.left + xRatio * rect.width) / Math.max(1, wrapRect.width)) * 100;
    tip.style.left = `${Math.min(72, Math.max(6, tipPct))}%`;
  });
  svg.addEventListener('pointerleave', () => { cursor.setAttribute('visibility', 'hidden'); tip.hidden = true; });

  const tabMeta = PARAM_TABS.find(t => t[0] === tabKey);
  const legend = node('div', undefined, 'st-chart-legend');
  legend.append(
    badge(cfg.labelA, tabMeta ? tabMeta[3] : 'info'),
    badge(`${cfg.labelB} (nét đứt)`, 'muted'),
  );
  wrap.append(legend, svg, tip);
  return wrap;
}

// ---------------------------------------------------------------- Paginated Continuous Data Table
function continuousTable(rows, resolution, page, pageSize, onPageChange) {
  const ordered = rows.slice().reverse();
  const paged = paginateRows(ordered, page, pageSize);
  const box = node('div', undefined, 'st-table-box');
  const wrap = node('div', undefined, 'station-table-wrap');
  const table = node('table', undefined, 'station-table');
  table.append(Object.assign(node('caption'), {
    textContent: `Chuỗi liên tục ${paged.startIndex}–${paged.endIndex} / ${paged.total} mốc (mới nhất trước). Ô NULL ở cột Thực đo = ngày thiếu bản tin, không phải 0. Xuất CSV tải đủ ${rows.length} dòng.`,
  }));
  const headers = [
    'Mốc thời gian',
    resolution === 'day' ? 'Thực đo (g/L)' : 'Thực đo TB / Max (g/L)',
    resolution === 'day' ? 'Dự báo (g/L)' : 'Dự báo TB / Max (g/L)',
    'Cờ nguồn',
    'Triều Max (m)',
    'Biên độ triều (m)',
    'Mưa (mm)',
    'Nhiệt TB/Max (°C)',
    'Độ ẩm (%)',
    'Gió (m/s)',
    'Gió vào bờ (m/s)',
    'ET0 (mm)',
  ];
  const head = node('tr');
  headers.forEach(h => head.append(node('th', h)));
  const thead = node('thead'); thead.append(head); table.append(thead);
  const body = node('tbody');
  if (!paged.items.length) {
    const tr = node('tr');
    const td = node('td', 'Không có dòng dữ liệu trong khoảng ngày này.');
    td.colSpan = headers.length;
    tr.append(td);
    body.append(tr);
  } else {
    for (const r of paged.items) {
      const tr = node('tr');
      const obsText = r.salinity_obs_avg_g_l != null
        ? (resolution === 'day' ? `${fmt(r.salinity_obs_avg_g_l)}${obsClock(r)}` : `${fmt(r.salinity_obs_avg_g_l)} / ${fmt(r.salinity_obs_max_g_l)}`)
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
        node('td', fmtTideMetres(r.tide_max_peak_cm)),
        node('td', fmtTideMetres(r.tide_range_avg_cm)),
        node('td', fmt(r.precip_total_mm, 1)),
        node('td', tempText),
        node('td', fmt(r.rh_avg_pct, 0)),
        node('td', fmt(r.wind_speed_avg_ms, 2)),
        node('td', fmt(r.onshore_wind_avg_ms, 2)),
        node('td', fmt(r.et0_total_mm, 1)),
      );
      body.append(tr);
    }
  }
  table.append(body);
  wrap.append(table);

  const pager = node('div', undefined, 'st-pager');
  const prevBtn = node('button', '← Trang trước'); prevBtn.type = 'button'; prevBtn.disabled = paged.page <= 1;
  const nextBtn = node('button', 'Trang sau →'); nextBtn.type = 'button'; nextBtn.disabled = paged.page >= paged.totalPages;
  prevBtn.addEventListener('click', () => onPageChange(paged.page - 1));
  nextBtn.addEventListener('click', () => onPageChange(paged.page + 1));
  pager.append(
    prevBtn,
    node('span', `Dòng ${paged.startIndex}–${paged.endIndex} / ${paged.total} · Trang ${paged.page}/${paged.totalPages}`, 'station-small'),
    nextBtn,
  );
  box.append(wrap, pager);
  return box;
}

// ---------------------------------------------------------------- Secondary Details & RF Transparency
// staging-supplement point: own measurements only, no model, no borrowed tide/weather
function supplementProfile(info) {
  const s = info.station;
  const box = node('details', undefined, 'st-explorer-details');
  box.open = true;
  box.append(node('summary', 'Hồ sơ điểm bổ sung (dữ liệu nội bộ)'));
  const vars = (info.groups || []).flatMap(g => g.variables || []).filter(v => v.first);
  const lines = [
    s.supplement_note,
    s.lat != null ? `Tọa độ gần đúng: ${fmt(s.lat, 5)}, ${fmt(s.lon, 5)} (${s.coordinate_basis || ''})` : 'Chưa có tọa độ: điểm không hiện trên bản đồ; chỉ xem hồ sơ, bảng và biểu đồ thời gian.',
    `Địa bàn theo nguồn: ${s.province_doc || '—'} · Tuyến/nhánh: ${s.branch || '—'}`,
    `Khoảng thời gian có số đo: ${s.first || '—'} đến ${s.last || '—'}`,
    `Thông số có số đo: ${vars.map(v => `${v.label} (${v.first} – ${v.last})`).join('; ') || '—'}`,
    `Nguồn: ${(s.sources || []).join(', ') || '—'}`,
    s.linked_station ? `Có thể trùng vị trí với trạm ${s.linked_station} của danh mục; chưa xác minh nên không gộp chuỗi.` : null,
    'Không có mô hình dự báo cho điểm này; không ghép triều FES hay khí tượng mượn từ trạm khác.',
  ].filter(Boolean);
  box.append(...lines.map(l => node('p', l, 'station-small')));
  return box;
}

function mappingAndModelDetails(info) {
  const s = info.station, m = info.mapping, mi = info.model_inputs;
  const v2 = mi.direct_daily_v2 || {};
  const details = node('details', undefined, 'st-explorer-details');
  details.append(node('summary', 'Nguồn số liệu & cách hệ thống dự báo cho trạm này'));

  const lines = [
    `${s.branch || 'Chưa rõ tuyến sông'} · ${s.chainage_km != null ? `cách cửa sông khoảng ${fmt(s.chainage_km, 2)} km` : 'chưa xác định khoảng cách tới cửa sông'}`,
    `Khoảng thời gian có số đo: ${s.first || '—'} đến ${s.last || '—'}`,
  ];
  const mapList = node('ul', undefined, 'station-mapping');
  mapList.append(
    node('li', `Thủy triều tham chiếu: khu vực cửa ${m.mouth.label}${m.mouth.distance_km != null ? ` (cách khoảng ${fmt(m.mouth.distance_km, 2)} km)` : ''}`),
    node('li', `Nước thượng nguồn tham chiếu: ${m.hydro.map(h => h.label).join(', ')}`),
    node('li', `Thời tiết tham chiếu: lấy theo vị trí ${m.meteo.own_cell ? 'ngay tại trạm' : `lân cận trạm${m.meteo.distance_km != null ? ` (cách khoảng ${fmt(m.meteo.distance_km, 2)} km)` : ''}`}`),
  );

  const cols = node('div', undefined, 'st-split-cards');
  const left = node('article', undefined, 'station-card');
  left.append(node('h3', 'Yếu tố dùng để dự báo độ mặn'), badge('Đầu vào mô hình dự báo', 'input'));
  const ul1 = node('ul', undefined, 'station-mapping');
  for (const r of v2.inputs || []) ul1.append(node('li', r.label));
  left.append(ul1);

  const right = node('article', undefined, 'station-card');
  right.append(node('h3', 'Thông số thời tiết hiển thị kèm'), badge('Chỉ để tham khảo thêm', 'ref'));
  const ul2 = node('ul', undefined, 'station-mapping');
  for (const r of v2.meteo_reference_only || []) ul2.append(node('li', `${r.label} (${r.unit})`));
  right.append(ul2);
  cols.append(left, right);

  const plainNote = v2.note || 'Mô hình dự báo độ mặn hiện tại tính toán dựa trên chuỗi độ mặn thực đo, thủy triều và nước thượng nguồn. Các thông số thời tiết (mưa, gió, nhiệt độ, độ ẩm) chỉ hiển thị kèm để hỗ trợ theo dõi thực tế.';
  details.append(...lines.map(l => node('p', l, 'station-small')), mapList, node('p', plainNote, 'station-small'), cols);
  return details;
}

const HORIZONS = [1, 3, 7];
const horizonText = h => `D + ${h}`;
function modelComparisonSection(info) {
  const mi = info.model_inputs;
  const section = node('section', undefined, 'station-model');
  section.append(node('h3', 'Đối chiếu thực đo và dự báo hồi cứu theo tầm ngày'));
  const horizon = select(HORIZONS.map(h => [String(h), horizonText(h)]), '1', 'Kỳ dự báo');
  const slot = node('div');
  const load = async () => {
    slot.replaceChildren(node('p', 'Đang đọc…'));
    const query = new URLSearchParams({ station_id: stationId, observation_type: 'at_07h', config: mi.primary, model: 'RF', h: horizon.value });
    try {
      const data = await workspaceAPI(`/station-research/map/compare?${query}`, { timeoutMs: 60_000 });
      const chart = compareChart(document, data);
      const summaryLine = node(
        'p',
        `Tầm dự báo ${horizonText(data.horizon)} · ${data.first} đến ${data.last} · ${data.counts.observed} ngày thực đo`,
        'station-small',
      );
      summaryLine.title = `Cấu hình nghiên cứu ${data.config} · ${data.model}`;
      slot.replaceChildren(
        summaryLine,
        ...(chart ? [chart] : [node('p', 'Không có chuỗi được phép hiển thị.')]),
        node('p', data.note, 'station-small'),
      );
    } catch (error) { slot.replaceChildren(node('p', `Chưa đọc được: ${error.message}`)); }
  };
  horizon.addEventListener('change', load);
  section.append(field('Kỳ dự báo', horizon), slot);
  load();
  return section;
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
    const meanings = [...new Set(frame.variables.map(v => v.statistic_meaning).filter(Boolean))];
    block.append(svg, legend, node('small', frame.variables.map(v => `${v.label}: ${v.source} · ${v.licence}`).join(' | ')), ...meanings.map(t => node('p', t, 'station-small')));
    out.append(block);
  }
  if (withheld.length) out.append(node('p', `Chưa hiển thị (cần đăng nhập nhân viên): ${withheld.map(v => v.label).join(', ')}.`, 'station-small station-withheld'));
  return out;
}

function explorerSection(info) {
  const details = node('details', undefined, 'st-explorer-details');
  details.append(node('summary', 'Trình khám phá từng biến riêng lẻ & xuất CSV dạng dọc (nâng cao)'));
  const start = requestedDay ? defaultRange(requestedDay) : defaultRange(info.station.last || new Date().toISOString().slice(0, 10));
  const statOpts = statisticOptions(info);
  const state = { from: start.date_from, to: start.date_to, resolution: 'auto', statistic: statOpts[0][0], vars: new Set(['salinity']), last: null };
  const from = node('input'), to = node('input'), month = node('input');
  from.type = to.type = 'date'; month.type = 'month';
  from.value = state.from; to.value = state.to; month.value = state.to.slice(0, 7);
  const resolution = select(Object.entries(RESOLUTION), 'auto', 'Độ phân giải');
  const statistic = select(statOpts, state.statistic, 'Kiểu số liệu');
  const controls = node('div', undefined, 'station-controls');
  controls.append(field('Từ ngày', from), field('Đến ngày', to), field('Tháng', month), field('Độ phân giải', resolution), field('Kiểu số liệu', statistic));
  const picks = node('fieldset', undefined, 'station-picks');
  picks.append(node('legend', 'Biến hiển thị'));
  for (const group of info.groups) {
    const available = group.variables.filter(v => v.first);
    if (!available.length) continue;
    const box = node('div', undefined, 'station-pick-group');
    box.append(node('strong', group.label));
    for (const variable of available.filter(v => v.chart_hidden)) box.append(node('p', `${variable.label}: ${variable.chart_hidden}`, 'station-small'));
    for (const variable of available.filter(v => !v.chart_hidden)) {
      const input = node('input'); input.type = 'checkbox'; input.value = variable.id; input.checked = state.vars.has(variable.id);
      input.addEventListener('change', () => { if (input.checked) state.vars.add(variable.id); else state.vars.delete(variable.id); draw(); });
      const label = node('label'); label.append(input, document.createTextNode(` ${variable.label} (${variable.unit || '—'})${variable.accessible ? '' : ' · nội bộ'}`));
      box.append(label);
    }
    picks.append(box);
  }
  const isStaff = Boolean(getCurrentUser());
  const download = node('button', 'Tải CSV dọc'); download.type = 'button';
  const status = node('p', '', 'station-small'); status.setAttribute('role', 'status');
  const output = node('div');
  details.append(controls, picks, Object.assign(node('div', undefined, 'station-actions'), {}), status, output);
  if (isStaff) details.querySelector('.station-actions').append(download);
  else details.querySelector('.station-actions').append(node('span', 'Đăng nhập cán bộ để tải tệp CSV.', 'station-small'));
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
    // chart-hidden reference variables (MEKONG water level) still go into the CSV
    const hidden = (info.groups || []).flatMap(g => g.variables || []).filter(v => v.chart_hidden && v.first && v.accessible).map(v => v.id);
    const query = seriesQuery({ vars: [...new Set([...state.vars, ...hidden])], from: state.from, to: state.to, resolution: state.resolution, statistic: state.statistic });
    try {
      const response = await fetch(`/api/v1/workspace/station-research/stations/${encodeURIComponent(stationId)}/series.csv?${query}`, { headers: getAuthorizationHeader() });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      save(csvName(stationId, state.from, state.to, state.last?.resolution || state.resolution), '\uFEFF' + await response.text(), 'text/csv;charset=utf-8');
    } catch (error) { status.textContent = `Không tải được CSV: ${error.message}`; }
  });
  return details;
}

// ---------------------------------------------------------------- Layers 2 + 3 + 4 Unified Panel
function intradayWaveSection() {
  const wrap = node('section', undefined, 'st-intraday-card');
  wrap.hidden = true;
  const NS = 'http://www.w3.org/2000/svg';
  const svgEl = (tag, attrs = {}) => {
    const el = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
    return el;
  };
  let activeDay = null;
  let req = 0;
  async function load(day) {
    const mine = ++req;
    try {
      const data = await api(`/intraday-forecast${day ? `?day=${encodeURIComponent(day)}` : ''}`);
      if (mine !== req) return;
      if (!data || data.status !== 'AVAILABLE' || !Array.isArray(data.points) || !data.points.length) {
        wrap.hidden = true;
        return;
      }
      activeDay = data.target_day;
      wrap.hidden = false;
      const head = node('div', undefined, 'st-intraday-head');
      const titleBox = node('div', undefined, 'st-intraday-title');
      titleBox.append(node('h3', 'Đường cong mặn 2 giờ (ước tính 24h)'), badge(data.label, data.mode === 'DIRECT_TRAINED' ? 'ok' : 'warn'));
      const days = node('div', undefined, 'st-intraday-days');
      const baseDay = data.today || data.issue_date || data.available_days?.[0];
      for (const d of (data.available_days || [])) {
        const lbl = dayLabel(d, baseDay);
        const btn = node('button', lbl, `st-intraday-day${d === data.target_day ? ' is-active' : ''}`);
        btn.type = 'button';
        btn.addEventListener('click', () => { if (d !== activeDay) load(d); });
        days.append(btn);
      }
      head.append(titleBox, days);

      const meta = node('div', undefined, 'st-intraday-meta');
      const fwText = data.freshwater_windows?.length
        ? data.freshwater_windows.join(', ')
        : 'Chưa có mốc < 1,0 g/L';
      meta.append(
        node('span', `Đỉnh mặn dự báo: ${fmtSalinity(data.stage1_peak_g_L)} g/L`),
        node('span', `Khung giờ nước ngọt (< 1 g/L): ${fwText}`),
        ...(data.own_history_missing ? [node('span', 'Lưu ý: trạm thiếu bản tin đo gần nhất >7 ngày')] : []),
      );

      const pts = data.points;
      const W = 640, H = 206, L = 42, R = 42, T = 16, B = 28;
      const pw = W - L - R, ph = H - T - B;
      const maxS = Math.max(1.4, data.stage1_peak_g_L || 0, ...pts.map(p => p.salinity_g_L || 0)) * 1.12;
      const tides = pts.map(p => p.tide_cm).filter(Number.isFinite);
      const minT = tides.length ? Math.min(...tides) : 0;
      const maxT = tides.length ? Math.max(...tides) : 1;
      const xAt = i => L + (i / Math.max(1, pts.length - 1)) * pw;
      const yS = s => T + ph - (Math.max(0, s) / maxS) * ph;
      const yT = t => T + ph - ((t - minT) / Math.max(1, maxT - minT)) * ph;

      const svg = svgEl('svg', { viewBox: `0 0 ${W} ${H}`, class: 'st-intraday-svg', role: 'img', 'aria-label': 'Biểu đồ dự báo mặn 2 giờ' });
      const y1 = yS(1.0);
      svg.append(svgEl('rect', { x: L, y: y1, width: pw, height: Math.max(0, T + ph - y1), fill: '#ecfdf5', opacity: '0.75' }));
      for (const tick of [0, maxS * 0.5, maxS]) {
        const yy = yS(tick);
        svg.append(svgEl('line', { x1: L, y1: yy, x2: L + pw, y2: yy, stroke: '#e2e8f0', 'stroke-width': 1 }));
        const lbl = svgEl('text', { x: L - 6, y: yy + 3, 'text-anchor': 'end', 'font-size': 10, fill: '#64748b' });
        lbl.textContent = tick.toFixed(1);
        svg.append(lbl);
      }
      svg.append(svgEl('line', { x1: L, y1: y1, x2: L + pw, y2: y1, stroke: '#0f766e', 'stroke-dasharray': '4 3', 'stroke-width': 1.2 }));
      const thLbl = svgEl('text', { x: L + pw - 2, y: y1 - 4, 'text-anchor': 'end', 'font-size': 10, fill: '#0f766e' });
      thLbl.textContent = '1,0 g/L (nước ngọt)';
      svg.append(thLbl);

      if (tides.length === pts.length) {
        const tidePts = pts.map((p, i) => `${xAt(i).toFixed(1)},${yT(p.tide_cm).toFixed(1)}`).join(' ');
        svg.append(svgEl('polyline', { points: tidePts, fill: 'none', stroke: '#94a3b8', 'stroke-dasharray': '3 3', 'stroke-width': 1.5 }));
      }
      const salPts = pts.map((p, i) => `${xAt(i).toFixed(1)},${yS(p.salinity_g_L).toFixed(1)}`).join(' ');
      svg.append(svgEl('polyline', { points: salPts, fill: 'none', stroke: '#b91c1c', 'stroke-width': 2.2 }));

      pts.forEach((p, i) => {
        const cx = xAt(i), cy = yS(p.salinity_g_L);
        const dot = svgEl('circle', { cx, cy, r: 3.5, fill: p.salinity_g_L < 1.0 ? '#0f766e' : '#b91c1c', stroke: '#fff', 'stroke-width': 1 });
        const tip = svgEl('title');
        tip.textContent = `${p.time}: ${fmtSalinity(p.salinity_g_L)} g/L · mực triều ${fmtTideMetres(p.tide_cm)} m`;
        dot.append(tip);
        svg.append(dot);
        if (i % 2 === 0 || i === pts.length - 1) {
          const xl = svgEl('text', { x: cx, y: H - 8, 'text-anchor': 'middle', 'font-size': 10, fill: '#475569' });
          xl.textContent = `${String(p.hour).padStart(2, '0')}h`;
          svg.append(xl);
        }
      });

      const legend = node('p', 'Đường đỏ liền: độ mặn dự báo (g/L) · Đường xám đứt: mực thủy triều · Vùng xanh: dưới 1,0 g/L (ngưỡng xem xét lấy nước)', 'station-small');
      const note = node('p', 'Đường cong ước tính theo chu kỳ triều để tham khảo; cần đo kiểm tra độ mặn thực tế tại cống trước khi mở lấy nước.', 'station-small');
      wrap.replaceChildren(head, meta, svg, legend, note);
    } catch {
      wrap.hidden = true;
    }
  }
  load(null);
  return wrap;
}

function buildStationPanel(info, latest, catalogStations, appEvaluation = null) {
  const shell = node('div', undefined, 'st-panel-shell');
  const liveToday = latest.today || new Date().toISOString().slice(0, 10);
  const anchorToday = effectiveAnchorDate({ requestedDay, today: liveToday, stationLast: info.station.last });
  const chartEnd = forecastChartEnd({ anchorToday, liveToday });
  const maxStepDate = chartEnd > anchorToday ? chartEnd : anchorToday;
  const initial = periodRange('day', chartEnd);
  const state = {
    period: 'day',
    from: initial.date_from,
    to: initial.date_to,
    resolution: initial.resolution,
    statistic: statisticOptions(info)[0][0],
    viewMode: 'chart',
    paramTab: 'salinity',
    showThresholds: true,
    page: 1,
    pageSize: 25,
    last: null,
  };

  // Layer 2: Period & Time-Stepper Bar
  const periodBar = node('div', undefined, 'st-period-bar');
  const periodTabs = node('div', undefined, 'st-period-tabs');
  periodTabs.setAttribute('role', 'tablist');
  periodTabs.setAttribute('aria-label', 'Chế độ chu kỳ dữ liệu');
  const periodBtns = ['year', 'month', 'week', 'day', 'forecast'].map(pid => {
    const b = node('button', PERIOD_PRESETS[pid].label, 'st-period-btn');
    b.type = 'button'; b.dataset.period = pid; b.setAttribute('role', 'tab');
    b.addEventListener('click', () => {
      state.period = pid;
      if (pid !== 'forecast') {
        const endRef = (pid === 'day' || pid === 'month') ? chartEnd : anchorToday;
        const next = periodRange(pid, endRef);
        state.from = next.date_from;
        state.to = next.date_to;
        state.resolution = next.resolution;
        state.page = 1;
        syncControls();
        loadContinuous();
      } else {
        syncControls();
      }
    });
    return b;
  });
  periodTabs.append(...periodBtns);

  const stepper = node('div', undefined, 'st-stepper');
  const prevStepBtn = node('button', '←', 'st-step-btn'); prevStepBtn.type = 'button'; prevStepBtn.title = 'Lùi khoảng thời gian'; prevStepBtn.setAttribute('aria-label', 'Lùi khoảng thời gian');
  const nowStepBtn = node('button', 'Hiện tại', 'st-step-btn'); nowStepBtn.type = 'button'; nowStepBtn.title = anchorToday !== liveToday ? `Về ngày đo gần nhất của trạm (${anchorToday})` : `Về mốc gần nhất (${anchorToday})`;
  const nextStepBtn = node('button', '→', 'st-step-btn'); nextStepBtn.type = 'button'; nextStepBtn.title = 'Tiến khoảng thời gian'; nextStepBtn.setAttribute('aria-label', 'Tiến khoảng thời gian');

  prevStepBtn.addEventListener('click', () => {
    const shifted = shiftRange(state.from, state.to, -1, state.period, maxStepDate);
    state.from = shifted.date_from; state.to = shifted.date_to; state.page = 1;
    syncControls(); loadContinuous();
  });
  nowStepBtn.addEventListener('click', () => {
    const activePeriod = state.period === 'forecast' ? 'day' : state.period;
    const endRef = (activePeriod === 'day' || activePeriod === 'month') ? chartEnd : anchorToday;
    const reset = periodRange(activePeriod, endRef);
    state.from = reset.date_from; state.to = reset.date_to; state.resolution = reset.resolution; state.page = 1;
    syncControls(); loadContinuous();
  });
  nextStepBtn.addEventListener('click', () => {
    const shifted = shiftRange(state.from, state.to, 1, state.period, maxStepDate);
    state.from = shifted.date_from; state.to = shifted.date_to; state.page = 1;
    syncControls(); loadContinuous();
  });
  stepper.append(prevStepBtn, nowStepBtn, nextStepBtn);
  periodBar.append(periodTabs, stepper);

  // Layer 3: Context Bar (date range left, quick station switcher right)
  const contextBar = node('div', undefined, 'st-context-bar');
  const dateGroup = node('div', undefined, 'st-context-left');
  const fromEl = node('input'), toEl = node('input');
  fromEl.type = toEl.type = 'date';
  const statEl = select(statisticOptions(info), state.statistic, 'Kiểu đo');
  dateGroup.append(field('Từ ngày', fromEl), field('Đến ngày', toEl), field('Kiểu đo', statEl));

  const stationList = (catalogStations && catalogStations.length ? catalogStations : [info.station]);
  const { primary, secondary } = splitStationPickerGroups(stationList);
  const sortedPrimary = sortStationsByCoverage(primary);
  const sortedSecondary = sortStationsByCoverage(secondary);
  const showAllPicker = standalone || Boolean(mountOptions.showAllStations);
  const shownSecondary = showAllPicker
    ? sortedSecondary
    : sortedSecondary.filter(s => s.station_id === stationId);
  const stationPicker = node('select'); stationPicker.setAttribute('aria-label', 'Đổi nhanh sang trạm khác');
  if (!standalone) stationPicker.id = 'stationDockPicker';
  for (const [label, list] of [
    ['Trạm đủ dữ liệu', sortedPrimary],
    [showAllPicker ? 'Trạm ít dữ liệu & điểm bổ sung' : 'Trạm đang xem', shownSecondary],
  ]) {
    if (!list.length) continue;
    const grp = node('optgroup'); grp.label = label;
    for (const s of list) {
      const dup = stationList.filter(o => o.name === s.name && o.branch === s.branch).length > 1;
      const opt = node('option', stationOptionLabel(s, dup)); opt.value = s.station_id; grp.append(opt);
    }
    stationPicker.append(grp);
  }
  stationPicker.value = stationId;
  stationPicker.addEventListener('change', () => {
    const nextId = stationPicker.value;
    if (!nextId || nextId === stationId) return;
    if (typeof mountOptions.onSelectStation === 'function') {
      mountOptions.onSelectStation(nextId);
    } else if (standalone) {
      stationId = nextId;
      requestedDay = null;
      const url = new URL(location.href);
      url.searchParams.set('id', nextId);
      url.searchParams.delete('date');
      history.replaceState(null, '', url.toString());
      boot();
    }
  });
  const stationWrap = node('div', undefined, 'st-context-right');
  stationWrap.append(field('Chuyển nhanh trạm', stationPicker));
  contextBar.append(dateGroup, stationWrap);

  // Layer 4: Stage Toolbar + Chart / Paginated Data Table + 5 Bottom Parameter Tabs
  const stage = node('section', undefined, 'st-stage');
  const toolbar = node('div', undefined, 'st-stage-toolbar');

  const leftTools = node('div', undefined, 'st-stage-tools-left');
  const viewSwitch = node('div', undefined, 'st-view-switch');
  const chartViewBtn = node('button', 'Biểu đồ'); chartViewBtn.type = 'button';
  const tableViewBtn = node('button', 'Bảng dữ liệu'); tableViewBtn.type = 'button';
  chartViewBtn.addEventListener('click', () => { state.viewMode = 'chart'; syncControls(); renderStageBody(); });
  tableViewBtn.addEventListener('click', () => { state.viewMode = 'table'; state.page = 1; syncControls(); renderStageBody(); });
  viewSwitch.append(chartViewBtn, tableViewBtn);

  const thrToggleWrap = node('label', undefined, 'st-thr-toggle');
  const thrCheckbox = node('input'); thrCheckbox.type = 'checkbox'; thrCheckbox.checked = state.showThresholds;
  thrCheckbox.addEventListener('change', () => { state.showThresholds = thrCheckbox.checked; renderStageBody(); });
  thrToggleWrap.append(thrCheckbox, document.createTextNode(' Ngưỡng 1 & 4 g/L'));

  const days365Btn = node('button', '365 ngày liên tục', 'st-preset-btn'); days365Btn.type = 'button';
  days365Btn.addEventListener('click', () => {
    const r = defaultRange(anchorToday, 365);
    state.period = 'day'; state.resolution = 'day';
    state.from = r.date_from; state.to = r.date_to; state.page = 1;
    syncControls(); loadContinuous();
  });
  const pageSizeSel = select([['25', '25 dòng/trang'], ['50', '50 dòng/trang'], ['100', '100 dòng/trang']], String(state.pageSize), 'Số dòng mỗi trang');
  pageSizeSel.addEventListener('change', () => { state.pageSize = Number(pageSizeSel.value) || 25; state.page = 1; renderStageBody(); });

  leftTools.append(viewSwitch, thrToggleWrap, days365Btn, pageSizeSel);

  const isStaffPanel = Boolean(getCurrentUser());
  const rightTools = node('div', undefined, 'st-stage-tools-right');
  const csvBtn = node('button', 'Xuất CSV', 'st-export-btn'); csvBtn.type = 'button';
  const explorerBtn = node('button', 'Kho dữ liệu', 'st-preset-btn'); explorerBtn.type = 'button';
  explorerBtn.addEventListener('click', () => {
    if (standalone) location.href = '/workspace.html#data-explorer';
    else window.dispatchEvent(new CustomEvent('workspace:open-data-explorer', { detail: { station_id: stationId } }));
  });
  const tienBtn = node('button', 'Phân tích tuyến Sông Tiền ↗', 'st-preset-btn'); tienBtn.type = 'button';
  tienBtn.addEventListener('click', () => {
    if (standalone) location.href = '/workspace.html#tien-analysis';
    else {
      location.hash = '#tien-analysis';
      document.getElementById('tien-analysis')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  });
  if (isStaffPanel) rightTools.append(csvBtn, explorerBtn, tienBtn);
  else rightTools.append(node('span', 'Quan sát công khai · đăng nhập cán bộ để tải CSV / mở Kho dữ liệu', 'station-small'));
  toolbar.append(leftTools, rightTools);

  const summaryBar = node('div', undefined, 'st-summary-bar');
  const stageBody = node('div', undefined, 'st-stage-body');

  // 5 Bottom Parameter Tabs (inside Chart view)
  const paramTabs = node('div', undefined, 'st-param-tabs');
  paramTabs.setAttribute('role', 'tablist');
  paramTabs.setAttribute('aria-label', 'Chuyển nhanh thông số trạm');
  const paramBtns = PARAM_TABS.map(([key, label]) => {
    const b = node('button', label, 'st-param-tab');
    b.type = 'button'; b.dataset.param = key; b.setAttribute('role', 'tab');
    b.addEventListener('click', () => {
      state.paramTab = key;
      syncControls();
      renderStageBody();
    });
    return b;
  });
  paramTabs.append(...paramBtns);

  const continuousPane = node('div', undefined, 'st-continuous-pane');
  continuousPane.append(toolbar, summaryBar, stageBody, paramTabs);

  const forecastPane = node('div', undefined, 'st-forecast-pane');
  if (info.station.supplement) {
    forecastPane.append(node('p', 'Các mô hình dưới đây chỉ được chấm hồi cứu, chưa dùng để phát dự báo.', 'station-small'));
    if (appEvaluation?.metrics?.length) {
      const table = node('table', undefined, 'station-table');
      const head = node('tr');
      for (const label of ['Kỳ', 'Phương pháp', 'Số mẫu', 'MAE (g/L)', 'RMSE (g/L)']) head.append(node('th', label));
      const thead = node('thead'); thead.append(head); table.append(thead);
      const tbody = node('tbody');
      for (const metric of appEvaluation.metrics) {
        const tr = node('tr');
        for (const value of [`Trước ${metric.h} ngày`, metric.model, metric.n, fmt(Number(metric.mae)), fmt(Number(metric.rmse))]) tr.append(node('td', String(value)));
        tbody.append(tr);
      }
      table.append(tbody);
      forecastPane.append(node('h3', 'Đánh giá ngoài tập học (hồi cứu)'), table,
        node('p', 'Quan trắc app và dự đoán được lưu riêng; bảng này chỉ chấm trên các ngày kiểm tra 04–05/2026.', 'station-small'));
    }
  }
  else forecastPane.append(latestCards(latest), modelComparisonSection(info));
  forecastPane.prepend(intradayWaveSection());
  forecastPane.append(modelVsObservedSection(api, node));
  forecastPane.hidden = true;

  stage.append(continuousPane, forecastPane);

  let reqId = 0;
  function renderStageBody() {
    if (state.period === 'forecast') return;
    if (!state.last) return;
    const rows = state.last.rows || [];
    if (state.viewMode === 'table') {
      stageBody.replaceChildren(continuousTable(rows, state.last.resolution, state.page, state.pageSize, nextPage => {
        state.page = nextPage;
        renderStageBody();
      }));
      return;
    }
    const meta = PARAM_TABS.find(t => t[0] === state.paramTab);
    const headNote = node('div', undefined, 'st-param-head');
    headNote.append(
      node('strong', meta ? meta[1] : ''),
      meta ? Object.assign(badge(meta[2], meta[3]), meta[4] ? { title: meta[4] } : {}) : document.createTextNode(''),
    );
    const chartEl = state.paramTab === 'salinity'
      ? continuousSalinityChart(rows, state.last.resolution, state.showThresholds)
      : continuousDriverChart(rows, state.paramTab);
    stageBody.replaceChildren(headNote, chartEl);
  }

  function syncControls() {
    const isForecast = state.period === 'forecast';
    continuousPane.hidden = isForecast;
    forecastPane.hidden = !isForecast;
    stepper.hidden = isForecast;
    contextBar.hidden = isForecast;

    periodBtns.forEach(b => {
      const on = b.dataset.period === state.period;
      b.setAttribute('aria-selected', String(on));
      b.setAttribute('aria-pressed', String(on));
    });
    fromEl.value = state.from;
    toEl.value = state.to;
    statEl.value = state.statistic;
    nextStepBtn.disabled = Boolean(maxStepDate && state.to >= maxStepDate);

    chartViewBtn.setAttribute('aria-pressed', String(state.viewMode === 'chart'));
    tableViewBtn.setAttribute('aria-pressed', String(state.viewMode === 'table'));
    thrToggleWrap.hidden = state.viewMode !== 'chart' || state.paramTab !== 'salinity';
    days365Btn.hidden = state.viewMode !== 'table';
    pageSizeSel.hidden = state.viewMode !== 'table';
    paramTabs.hidden = state.viewMode !== 'chart';

    paramBtns.forEach(b => {
      const on = b.dataset.param === state.paramTab;
      b.setAttribute('aria-selected', String(on));
      b.setAttribute('aria-pressed', String(on));
    });
  }

  async function loadContinuous() {
    state.from = fromEl.value; state.to = toEl.value; state.statistic = statEl.value;
    if ((state.from && !state.to) || (!state.from && state.to) || (state.from && state.to && state.from > state.to)) {
      stageBody.replaceChildren(node('p', 'Khoảng ngày không hợp lệ.')); return;
    }
    const mine = ++reqId;
    summaryBar.replaceChildren(node('span', 'Đang tải chuỗi dữ liệu liên tục…', 'station-small'));
    try {
      const data = await api(`/continuous-dataset?${continuousQuery({ from: state.from, to: state.to, resolution: state.resolution, statistic: state.statistic })}`);
      if (mine !== reqId) return;
      state.last = data;
      state.from = data.date_from; state.to = data.date_to;
      syncControls();
      const sum = data.summary || {};
      summaryBar.replaceChildren(
        badge(`${sum.buckets} mốc (${RESOLUTION[data.resolution]})`, 'info'),
        badge(`${sum.observed_salinity_days} ngày thực đo mặn`, 'input'),
        Object.assign(badge(`${sum.rf_forecast_days} ngày có dự báo`, 'model'), { title: 'Mô hình dự báo ngày' }),
        Object.assign(badge(`${sum.meteo_days} ngày thời tiết`, 'ref'), { title: 'Nguồn khí tượng Open-Meteo' }),
      );
      renderStageBody();
    } catch (error) {
      if (mine === reqId) stageBody.replaceChildren(node('p', `Chưa đọc được chuỗi liên tục: ${error.message}`));
    }
  }

  for (const el of [fromEl, toEl, statEl]) {
    el.addEventListener('change', () => {
      state.from = fromEl.value;
      state.to = toEl.value;
      state.statistic = statEl.value;
      state.page = 1;
      syncControls();
      loadContinuous();
    });
  }

  csvBtn.addEventListener('click', async () => {
    const q = continuousQuery({ from: fromEl.value, to: toEl.value, resolution: state.resolution, statistic: state.statistic });
    try {
      const response = await fetch(`/api/v1/workspace/station-research/stations/${encodeURIComponent(stationId)}/continuous-dataset.csv?${q}`, { headers: getAuthorizationHeader() });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const blob = await response.blob();
      save(continuousCsvName(stationId, fromEl.value, toEl.value, state.resolution), blob, 'text/csv;charset=utf-8');
    } catch (error) {
      summaryBar.append(node('p', `Không tải được CSV: ${error.message}`, 'station-small'));
    }
  });

  shell.append(
    kpiHeader(info, latest),
    periodBar,
    contextBar,
    stage,
    info.station.supplement ? supplementProfile(info) : mappingAndModelDetails(info),
    explorerSection(info),
  );
  syncControls();
  loadContinuous();
  return shell;
}

// ---------------------------------------------------------------- boot
async function boot() {
  if (!stationId) { main.replaceChildren(node('p', 'Thiếu mã trạm. Mở trang này từ thẻ trạm trên bản đồ.')); return; }
  const access = document.getElementById('stationAccess');
  if (standalone) await restoreSessionFromStorage();
  const user = getCurrentUser();
  if (access) access.textContent = user ? `Đã đăng nhập: ${user.display_name || user.username}` : 'Khách: chỉ xem nguồn công khai. Đăng nhập nhân viên ở trang bản đồ để xem thêm.';
  try {
    const stationsPromise = mountOptions.stations?.length ? Promise.resolve(mountOptions.stations) : loadCatalogStations();
    const [info, latest, catalogStations] = await Promise.all([api('/page'), api('/latest'), stationsPromise]);
    const appEvaluation = info.station.supplement && user
      ? await api('/app-evaluation').catch(() => null) : null;
    if (standalone) document.title = `${info.station.name} · Trang trạm`;
    main.replaceChildren(buildStationPanel(info, latest, catalogStations, appEvaluation));
  } catch (error) {
    main.replaceChildren(node('p', `Chưa đọc được trạm này: ${error.message}`));
  }
}

export function mountStationData(host, id, day = null, options = {}) {
  standalone = false; main = host; stationId = id || ''; requestedDay = DAY.test(day || '') ? day : null; mountOptions = options || {};
  return boot();
}
if (typeof document !== 'undefined' && document.getElementById('stationMain')) {
  const params = new URLSearchParams(location.search);
  standalone = true; main = document.getElementById('stationMain'); stationId = params.get('id') || '';
  requestedDay = DAY.test(params.get('date') || '') ? params.get('date') : null;
  mountOptions = {};
  boot();
}
