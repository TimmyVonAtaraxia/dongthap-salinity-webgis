import { systemLabel } from '../shared/system-label.js';
import { getAuthorizationHeader } from '../auth/auth-service.js';
import { node, save } from '../shared/ui.js';
import { workspaceAPI } from '../shared/workspace-api.js';
import { COLUMN_GROUPS, DEFAULT_GROUPS, cellText, groupColumnKeys, explorerFilename, explorerQueryParams, parseCsv, previewColumns,
  sourceColumns } from './data-explorer-model.js';
import { isPresentationStation } from './map-reading.js';

const fmt = (v, d = 2) => (Number.isFinite(v) ? v.toLocaleString('vi-VN', { maximumFractionDigits: d }) : '—');
const badge = (text, tone = 'muted') => node('span', text, `st-badge st-badge-${tone}`);
const field = (label, el) => { const w = node('label', undefined, 'station-field'); w.append(node('span', label), el); return w; };
const select = (options, val, aria) => {
  const s = node('select'); s.setAttribute('aria-label', aria);
  for (const [k, t] of options) { const o = node('option', t); o.value = k; s.append(o); }
  s.value = val; return s;
};

const CHART_LIMIT = 500;
const PDF_MAX_ROWS = 2000;
const SERIES_COLORS = ['#0f6b7c', '#b45f1d', '#5b4b9a', '#2f7d4f', '#a3364a', '#3b6fb5', '#7a6a12', '#6b6f73'];

/** Measured salinity over the range, one line per station. */
function salinityChart(rows, gapDays = 3) {
  const points = rows.filter(r => Number.isFinite(r.salinity_obs_avg_g_l));
  if (!points.length) return node('p', 'Không có số đo trong khoảng đang chọn.', 'station-small');
  const svgNode = (name, attrs, text) => { const el = document.createElementNS('http://www.w3.org/2000/svg', name); for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v); if (text !== undefined) el.textContent = text; return el; };
  const W = 900, H = 240, L = 40, R = 10, T = 10, B = 24;
  const times = points.map(r => Date.parse(r.bucket_date)), first = Math.min(...times), span = Math.max(1, Math.max(...times) - first);
  const top = Math.max(1, Math.ceil(Math.max(...points.map(r => r.salinity_obs_avg_g_l))));
  const x = day => L + (W - L - R) * (Date.parse(day) - first) / span, y = v => T + (H - T - B) * (1 - v / top);
  const svg = svgNode('svg', { viewBox: `0 0 ${W} ${H}`, role: 'img', 'aria-label': 'Độ mặn đo theo ngày (g/L)', class: 'de-chart' });
  for (const v of [0, top / 2, top]) svg.append(svgNode('line', { x1: L, x2: W - R, y1: y(v), y2: y(v), stroke: '#d8e2e6' }), svgNode('text', { x: L - 6, y: y(v) + 4, 'text-anchor': 'end', 'font-size': 12, fill: '#475569' }, fmt(v, 1)));
  const sorted = [...points].sort((a, b) => a.bucket_date.localeCompare(b.bucket_date));
  svg.append(svgNode('text', { x: L, y: H - 6, 'font-size': 12, fill: '#475569' }, sorted[0].bucket_date), svgNode('text', { x: W - R, y: H - 6, 'text-anchor': 'end', 'font-size': 12, fill: '#475569' }, sorted.at(-1).bucket_date));
  const legend = node('p', undefined, 'station-small');
  [...new Set(sorted.map(r => r.station_name))].forEach((name, index) => {
    const color = SERIES_COLORS[index % SERIES_COLORS.length], mine = sorted.filter(r => r.station_name === name);
    // the line breaks where measurements are missing: a gap is not a value
    const segments = [];
    for (const r of mine) {
      const last = segments.at(-1)?.at(-1);
      if (last && Date.parse(r.bucket_date) - Date.parse(last.bucket_date) <= gapDays * 86_400_000) segments.at(-1).push(r);
      else segments.push([r]);
    }
    for (const part of segments) {
      if (part.length === 1) svg.append(svgNode('circle', { cx: x(part[0].bucket_date), cy: y(part[0].salinity_obs_avg_g_l), r: 2.5, fill: color }));
      else svg.append(svgNode('polyline', { fill: 'none', stroke: color, 'stroke-width': 2, points: part.map(r => `${x(r.bucket_date)},${y(r.salinity_obs_avg_g_l)}`).join(' ') }));
    }
    const key = node('span', `■ ${name}  `); key.style.color = color; legend.append(key);
  });
  const box = node('figure', undefined, 'de-chart-box');
  box.append(node('figcaption', 'Độ mặn đo (g/L)'), svg, legend);
  return box;
}

export function createDataExplorer(host) {
  if (!host) return { load() {}, reload() {}, focusStation() {}, destroy() {} };
  let destroyed = false;
  let loaded = false;
  let catalogData = null;
  let lastQuery = null;

  const state = {
    stations: ['VAM_KENH', 'VAM_GIONG', 'HOADINH'],
    dateFrom: '',
    dateTo: '',
    resolution: 'day',
    statistic: 'at_07h',
    rowFilter: 'all',
    limit: 10,
    offset: 0,
    activeScenario: null,
    onlyReadyPicker: true,
    groups: [...DEFAULT_GROUPS],
  };

  const root = node('div', undefined, 'de-root');
  root.append(
    node('h2', 'Xuất dữ liệu'),
    node('p', 'Lọc, xem và tải số liệu độ mặn nhiều trạm.', 'station-small'),
  );

  // ---- Use-case scenario bar (Self-Service)
  const scenarioBar = node('div', undefined, 'de-scenarios');
  const scenarioBtns = [];
  const makeScenarioBtn = (id, title, desc, applyFn) => {
    const b = node('button', undefined, 'de-scenario-btn'); b.type = 'button';
    b.dataset.scenario = id;
    b.setAttribute('aria-pressed', 'false');
    b.append(node('strong', title), node('small', desc));
    b.addEventListener('click', () => { state.activeScenario = id; applyFn(); });
    scenarioBtns.push(b);
    return b;
  };
  scenarioBar.append(
    makeScenarioBtn('gates', 'Báo cáo vận hành cống mùa khô', 'Mùa khô 2025–2026 · Chỉ ngày có đo mặn thực tế', () => {
      if (!catalogData) return;
      const preset = catalogData.presets.find(p => p.id === 'song_tien_key');
      if (preset) state.stations = [...preset.station_ids];
      state.dateFrom = '2025-12-01'; state.dateTo = '2026-05-31';
      state.resolution = 'day'; state.rowFilter = 'observed_only'; state.offset = 0;
      syncControls(); runQuery();
    }),
    makeScenarioBtn('ge4', 'Những ngày mặn ≥ 4 g/L', '2024–2026 · Ngưỡng ngăn mặn nghiêm trọng', () => {
      if (!catalogData) return;
      const preset = catalogData.presets.find(p => p.id === 'song_tien_key');
      if (preset) state.stations = [...preset.station_ids];
      state.dateFrom = '2024-01-01'; state.dateTo = catalogData.default_date_to;
      state.resolution = 'day'; state.rowFilter = 'ge_4gl'; state.offset = 0;
      syncControls(); runQuery();
    }),
  );

  // ---- Station multi-select panel
  const stationCard = node('article', undefined, 'panel de-card');
  const presetRow = node('div', undefined, 'de-preset-row');
  const stationSearch = node('input'); stationSearch.type = 'search'; stationSearch.placeholder = 'Tìm tên hoặc mã trạm…';
  stationSearch.setAttribute('aria-label', 'Tìm trạm trong Kho dữ liệu');
  const onlyReadyCb = node('input'); onlyReadyCb.type = 'checkbox'; onlyReadyCb.checked = state.onlyReadyPicker;
  onlyReadyCb.addEventListener('change', () => { state.onlyReadyPicker = onlyReadyCb.checked; renderStationGrid(); });
  const onlyReadyWrap = node('label', undefined, 'de-only-ready-toggle');
  onlyReadyWrap.append(onlyReadyCb, document.createTextNode(' Chỉ hiện trạm đủ dữ liệu'));
  const stationCountLabel = node('span', '', 'station-small');
  const stationHeader = node('div', undefined, 'de-station-header');
  stationHeader.append(node('h3', '1. Chọn trạm (tối đa 15)'), stationSearch, onlyReadyWrap, stationCountLabel);
  const stationGrid = node('div', undefined, 'de-station-grid');
  stationCard.append(stationHeader, presetRow, stationGrid);

  // ---- Filters & export bar
  const filterCard = node('article', undefined, 'panel de-card');
  const fromEl = node('input'); fromEl.type = 'date';
  const toEl = node('input'); toEl.type = 'date';
  const statEl = select([['at_07h', 'Độ mặn 07h'], ['daily_max', 'Cực đại ngày']], 'at_07h', 'Kiểu số đo');
  const rowFilterEl = select([
    ['all', 'Tất cả ngày'],
    ['observed_only', 'Chỉ ngày có đo'],
    ['ge_1gl', 'Mặn ≥ 1 g/L'],
    ['ge_4gl', 'Mặn ≥ 4 g/L'],
  ], 'all', 'Bộ lọc dòng');

  const resBar = node('div', undefined, 'st-res-bar');
  const resButtons = [['day', 'Ngày'], ['week', 'Tuần'], ['month', 'Tháng']].map(([k, text]) => {
    const b = node('button', text); b.type = 'button'; b.dataset.res = k;
    b.addEventListener('click', () => { state.resolution = k; state.offset = 0; state.activeScenario = null; syncControls(); runQuery(); });
    return b;
  });
  resBar.append(...resButtons);

  const exportCsvBtn = node('button', 'Tải CSV', 'st-export-btn'); exportCsvBtn.type = 'button';
  const exportXlsxBtn = node('button', 'Tải Excel', 'de-xlsx-btn'); exportXlsxBtn.type = 'button';
  const exportPdfBtn = node('button', 'Tải PDF', 'st-export-btn'); exportPdfBtn.type = 'button';
  const exportActions = node('div', undefined, 'de-export-actions');
  exportActions.append(exportCsvBtn, exportXlsxBtn, exportPdfBtn);
  const groupBar = node('div', undefined, 'de-groups');
  groupBar.setAttribute('role', 'group'); groupBar.setAttribute('aria-label', 'Cột thêm vào bảng và tệp tải về');

  const filterControls = node('div', undefined, 'station-controls');
  filterControls.append(
    field('Từ ngày', fromEl),
    field('Đến ngày', toEl),
    field('Gom theo', resBar),
    field('Kiểu đo mặn', statEl),
    field('Lọc dòng', rowFilterEl),
  );

  filterCard.append(node('h3', '2. Thời gian và kiểu số liệu'), filterControls);

  // ---- Summary KPI + Table + Pagination + Dictionary
  const summaryBar = node('div', undefined, 'st-summary-bar');
  const chartHost = node('div');
  const tableHost = node('div', undefined, 'de-table-host');
  const pagerHost = node('div', undefined, 'de-pager');
  const dictDetails = node('details', undefined, 'de-dict-details');
  dictDetails.append(node('summary', 'Giải thích các cột'));
  const dictBody = node('div');
  dictDetails.append(dictBody);

  const previewCard = node('article', undefined, 'panel de-card');
  const previewHead = node('div', undefined, 'de-station-header');
  previewHead.append(node('h3', '3. Xem trước và tải'), exportActions);
  previewCard.append(previewHead, groupBar, summaryBar, chartHost, tableHost, pagerHost);
  root.append(scenarioBar, stationCard, filterCard, previewCard, dictDetails);
  host.replaceChildren(root);

  const foldText = value => String(value || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();

  function renderStationGrid() {
    if (!catalogData) return;
    const q = foldText((stationSearch.value || '').trim());
    stationGrid.replaceChildren();
    stationCountLabel.textContent = `Đã chọn ${state.stations.length}/${catalogData.limits.max_stations} trạm`;
    for (const s of catalogData.stations) {
      if (state.onlyReadyPicker && !state.stations.includes(s.station_id) && !isPresentationStation(s)) continue;
      if (q && !foldText(`${s.name} ${s.station_id} ${s.branch || ''}`).includes(q)) continue;
      const checked = state.stations.includes(s.station_id);
      const item = node('label', undefined, `de-station-item${checked ? ' is-checked' : ''}`);
      const cb = node('input'); cb.type = 'checkbox'; cb.checked = checked;
      cb.addEventListener('change', () => {
        if (cb.checked) {
          if (state.stations.length >= catalogData.limits.max_stations) { cb.checked = false; return; }
          if (!state.stations.includes(s.station_id)) state.stations.push(s.station_id);
        } else {
          if (state.stations.length <= 1) { cb.checked = true; return; }
          state.stations = state.stations.filter(id => id !== s.station_id);
        }
        state.offset = 0;
        state.activeScenario = null;
        syncControls();
        runQuery();
      });
      const daysVal = Number.isFinite(s.days) ? s.days : s.rows;
      const meta = `${s.chainage_km != null ? `${fmt(s.chainage_km, 1)} km · ` : ''}${daysVal} ngày`;
      const ready = isPresentationStation(s);
      const dot = node('span', undefined, `de-dot ${ready ? 'is-ready' : 'is-thin'}`);
      dot.title = ready ? 'Đủ dữ liệu' : 'Thiếu dữ liệu';
      dot.setAttribute('aria-label', dot.title);
      item.append(cb, dot, node('span', s.name, 'de-st-name'), node('small', meta));
      stationGrid.append(item);
    }
  }

  function renderDictionary() {
    if (!catalogData) return;
    const wrap = node('div', undefined, 'station-table-wrap');
    const tbl = node('table', undefined, 'station-table');
    const head = node('tr');
    for (const h of ['Cột', 'Đơn vị', 'Nghĩa']) head.append(node('th', h));
    const thead = node('thead'); thead.append(head); tbl.append(thead);
    const tbody = node('tbody');
    const chosen = new Set(sourceColumns(chosenColumns()));
    for (const c of catalogData.columns.filter(column => chosen.has(column.key))) {
      const tr = node('tr');
      tr.append(node('td', c.label_vi), node('td', c.unit), node('td', c.description));
      tbody.append(tr);
    }
    tbl.append(tbody); wrap.append(tbl);
    dictBody.replaceChildren(wrap);
  }

  function syncControls() {
    fromEl.value = state.dateFrom;
    toEl.value = state.dateTo;
    statEl.value = state.statistic;
    rowFilterEl.value = state.rowFilter;
    resButtons.forEach(b => b.setAttribute('aria-pressed', String(b.dataset.res === state.resolution)));
    scenarioBtns.forEach(b => b.setAttribute('aria-pressed', String(b.dataset.scenario === state.activeScenario)));
    renderStationGrid();
  }

  const chosenColumns = () => groupColumnKeys(catalogData?.columns || [], state.groups);

  function setGroups(groups) {
    state.groups = groups;
    renderDictionary();
    if (lastQuery) renderTable(lastQuery);
  }

  function renderGroupBar() {
    groupBar.replaceChildren(node('span', 'Thêm cột:', 'station-small'), ...COLUMN_GROUPS.map(group => {
      const tick = node('input'); tick.type = 'checkbox'; tick.checked = state.groups.includes(group.id);
      tick.addEventListener('change', () => setGroups(tick.checked ? [...state.groups, group.id] : state.groups.filter(id => id !== group.id)));
      const label = node('label'); label.append(tick, node('span', group.label));
      return label;
    }));
  }

  function renderTable(data) {
    const cols = previewColumns(data.columns, chosenColumns());
    const wrap = node('div', undefined, 'station-table-wrap de-table-wrap');
    const tbl = node('table', undefined, 'station-table');
    const head = node('tr');
    for (const c of cols) {
      const th = node('th', c.label);
      head.append(th);
    }
    const thead = node('thead'); thead.append(head); tbl.append(thead);
    const tbody = node('tbody');
    if (!data.rows.length) {
      const tr = node('tr');
      const td = node('td', 'Không có dòng nào khớp bộ lọc hiện tại.');
      td.colSpan = Math.max(1, cols.length);
      tr.append(td); tbody.append(tr);
    } else {
      for (const r of data.rows) {
        const tr = node('tr');
        for (const c of cols) {
          const text = cellText(r, c.key);
          tr.append(node('td', text, text === '—' ? 'st-null-cell' : undefined));
        }
        tbody.append(tr);
      }
    }
    tbl.append(tbody); wrap.append(tbl);
    tableHost.replaceChildren(wrap);

    // Pagination bar
    const startIdx = data.total_rows ? data.offset + 1 : 0;
    const endIdx = Math.min(data.total_rows, data.offset + data.rows.length);
    const prevBtn = node('button', '← Trang trước'); prevBtn.type = 'button'; prevBtn.disabled = data.offset <= 0;
    const nextBtn = node('button', 'Trang sau →'); nextBtn.type = 'button'; nextBtn.disabled = data.offset + data.rows.length >= data.total_rows;
    prevBtn.addEventListener('click', () => { state.offset = Math.max(0, state.offset - state.limit); runQuery(); });
    nextBtn.addEventListener('click', () => { state.offset = state.offset + state.limit; runQuery(); });
    pagerHost.replaceChildren(
      prevBtn,
      node('span', `Đang xem dòng ${startIdx.toLocaleString('vi-VN')}–${endIdx.toLocaleString('vi-VN')} / ${data.total_rows.toLocaleString('vi-VN')} dòng`, 'station-small'),
      nextBtn,
    );
  }

  let reqId = 0;
  async function runQuery() {
    if (!catalogData) return;
    if (state.dateFrom && state.dateTo && state.dateFrom > state.dateTo) {
      tableHost.replaceChildren(node('p', 'Khoảng ngày không hợp lệ (Từ ngày phải trước Đến ngày).', 'notice error'));
      return;
    }
    const mine = ++reqId;
    summaryBar.replaceChildren(node('span', 'Đang truy vấn Kho dữ liệu…', 'station-small'));
    try {
      const get = params => workspaceAPI(`/station-research/data-explorer/query?${explorerQueryParams(params)}`, { timeoutMs: 90_000 });
      const [data, series] = await Promise.all([get(state), get({ ...state, rowFilter: state.rowFilter === 'all' ? 'observed_only' : state.rowFilter, limit: CHART_LIMIT, offset: 0 })]);
      if (destroyed || mine !== reqId) return;
      lastQuery = data;
      chartHost.replaceChildren(salinityChart(series.rows, { week: 10, month: 45 }[state.resolution] || 3),
        ...(series.total_rows > series.rows.length ? [node('p', `Biểu đồ hiện ${series.rows.length} dòng mới nhất.`, 'station-small')] : []));
      const sum = data.summary || {};
      summaryBar.replaceChildren(
        badge(`${sum.total_rows?.toLocaleString('vi-VN') ?? 0} bản ghi`, 'info'),
        badge(`${sum.station_count ?? 0} trạm`, 'muted'),
        badge(`${sum.observed_rows?.toLocaleString('vi-VN') ?? 0} dòng có đo mặn (${sum.observed_pct ?? 0}%)`, 'input'),
        badge(`Đỉnh thực đo: ${sum.max_salinity_obs_g_l != null ? `${fmt(sum.max_salinity_obs_g_l)} g/L` : '—'}`, 'bad'),
        badge(`Mốc ≥1 g/L: ${sum.rows_ge_1gl ?? 0} · ≥4 g/L: ${sum.rows_ge_4gl ?? 0}`, 'warn'),
      );
      renderTable(data);
    } catch (error) {
      if (!destroyed && mine === reqId) tableHost.replaceChildren(node('p', `Lỗi truy vấn Kho dữ liệu: ${error.message}`, 'notice error'));
    }
  }

  async function downloadFile(ext) {
    const q = explorerQueryParams({ ...state, columns: sourceColumns(chosenColumns()) }, { forExport: true });
    const endpoint = ext === 'xlsx' ? 'export.xlsx' : 'export.csv';
    try {
      const response = await fetch(`/api/v1/workspace/station-research/data-explorer/${endpoint}?${q}`, { headers: getAuthorizationHeader() });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const blob = await response.blob();
      save(explorerFilename(state, ext), blob);
    } catch (error) {
      summaryBar.append(node('p', `Không tải được ${ext.toUpperCase()}: ${error.message}`, 'station-small'));
    }
  }

  // PDF goes through the browser's print window ("Lưu dưới dạng PDF"): no extra library, Vietnamese renders correctly.
  async function printPdf() {
    const q = explorerQueryParams({ ...state, columns: sourceColumns(chosenColumns()) }, { forExport: true });
    try {
      const response = await fetch(`/api/v1/workspace/station-research/data-explorer/export.csv?${q}`, { headers: getAuthorizationHeader() });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const [headings, ...rows] = parseCsv(await response.text());
      if (rows.length > PDF_MAX_ROWS) throw new Error(`${rows.length} dòng, PDF chỉ nhận tối đa ${PDF_MAX_ROWS}. Thu hẹp thời gian hoặc tải Excel.`);
      const sheet = node('div', undefined, 'de-print');
      const table = node('table'), head = node('tr'), body = node('tbody');
      head.append(...headings.map(h => node('th', h)));
      const thead = node('thead'); thead.append(head);
      for (const values of rows) {
        const tr = node('tr');
        tr.append(...values.map(v => node('td', v === '' ? '—' : Number.isFinite(Number(v)) ? fmt(Number(v)) : v))); body.append(tr);
      }
      table.append(thead, body);
      sheet.append(node('h1', 'Số liệu xâm nhập mặn'), node('p', `${state.dateFrom} đến ${state.dateTo} · ${rows.length} dòng`), table);
      const done = () => { sheet.remove(); document.body.classList.remove('de-printing'); window.removeEventListener('afterprint', done); };
      document.body.append(sheet);
      document.body.classList.add('de-printing');
      window.addEventListener('afterprint', done);
      window.print();
    } catch (error) {
      summaryBar.append(node('p', `Không tạo được PDF: ${error.message}`, 'station-small'));
    }
  }

  async function loadCatalogAndQuery() {
    summaryBar.replaceChildren(node('span', 'Đang tải danh mục Kho dữ liệu…', 'station-small'));
    try {
      const data = await workspaceAPI('/station-research/data-explorer/catalog', { timeoutMs: 60_000 });
      if (destroyed) return;
      catalogData = data;
      if (!state.dateFrom) state.dateFrom = data.default_date_from;
      if (!state.dateTo) state.dateTo = data.default_date_to;
      if (!state.stations.length) state.stations = [...data.default_station_ids];

      presetRow.replaceChildren(node('span', 'Bộ trạm nhanh:', 'station-small'));
      for (const p of data.presets) {
        const b = node('button', p.label, 'st-preset-btn'); b.type = 'button';
        b.addEventListener('click', () => {
          state.stations = p.station_ids.slice(0, data.limits.max_stations);
          state.offset = 0;
          state.activeScenario = null;
          syncControls();
          runQuery();
        });
        presetRow.append(b);
      }
      renderGroupBar();
      renderDictionary();
      syncControls();
      runQuery();
    } catch (error) {
      if (!destroyed) tableHost.replaceChildren(node('p', `Không tải được danh mục Kho dữ liệu: ${error.message}`, 'notice error'));
    }
  }

  stationSearch.addEventListener('input', renderStationGrid);
  fromEl.addEventListener('change', () => { state.dateFrom = fromEl.value; state.offset = 0; state.activeScenario = null; syncControls(); runQuery(); });
  toEl.addEventListener('change', () => { state.dateTo = toEl.value; state.offset = 0; state.activeScenario = null; syncControls(); runQuery(); });
  statEl.addEventListener('change', () => { state.statistic = statEl.value; state.offset = 0; state.activeScenario = null; syncControls(); runQuery(); });
  rowFilterEl.addEventListener('change', () => { state.rowFilter = rowFilterEl.value; state.offset = 0; state.activeScenario = null; syncControls(); runQuery(); });
  exportCsvBtn.addEventListener('click', () => downloadFile('csv'));
  exportXlsxBtn.addEventListener('click', () => downloadFile('xlsx'));
  exportPdfBtn.addEventListener('click', printPdf);

  return {
    load() {
      if (loaded) return;
      loaded = true;
      loadCatalogAndQuery();
    },
    reload() {
      loaded = true;
      loadCatalogAndQuery();
    },
    focusStation(stationId) {
      if (!stationId) return;
      if (!state.stations.includes(stationId)) state.stations = [stationId, ...state.stations].slice(0, 15);
      state.offset = 0;
      if (!loaded) { loaded = true; loadCatalogAndQuery(); }
      else { renderStationGrid(); runQuery(); }
    },
    destroy() { destroyed = true; },
  };
}
