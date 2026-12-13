import { systemLabel } from '../shared/system-label.js';
import { getAuthorizationHeader } from '../auth/auth-service.js';
import { node, save } from '../shared/ui.js';
import { workspaceAPI } from '../shared/workspace-api.js';
import { COLUMN_GROUPS, DEFAULT_GROUPS, cellText, groupColumnKeys, columnLabel, explorerFilename, explorerQueryParams, parseCsv, previewColumns,
  screenColumns, sourceColumns } from './data-explorer-model.js';
import { isPresentationStation } from './map-reading.js';

const fmt = (v, d = 2) => (Number.isFinite(v) ? v.toLocaleString('vi-VN', { maximumFractionDigits: d }) : '—');
const badge = (text, tone = 'muted') => node('span', text, `st-badge st-badge-${tone}`);
const field = (label, el) => { const w = node('label', undefined, 'station-field'); w.append(node('span', label), el); return w; };
const select = (options, val, aria) => {
  const s = node('select'); s.setAttribute('aria-label', aria);
  for (const [k, t] of options) { const o = node('option', t); o.value = k; s.append(o); }
  s.value = val; return s;
};

const FLAG_META = {
  OBSERVED_AND_RF: ['Thực đo + RF', 'ok'],
  OBSERVED_ONLY: ['Chỉ thực đo', 'info'],
  RF_FORECAST_ONLY: ['Chỉ RF', 'warn'],
  WITHHELD: ['Hạn chế', 'muted'],
  NO_SALINITY_DATA: ['Thiếu đo', 'muted'],
};

const PDF_MAX_ROWS = 2000;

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
    limit: 25,
    offset: 0,
    activeScenario: null,
    onlyReadyPicker: true,
    groups: [...DEFAULT_GROUPS],
    allColumns: false,
    unit: 'gl',
  };

  const root = node('div', undefined, 'de-root');
  root.append(
    node('h2', 'Xuất dữ liệu'),
    node('p', 'Tra cứu, lọc dữ liệu nhiều trạm cùng lúc (độ mặn, dự báo, thủy triều, thời tiết) và xuất CSV/Excel/PDF phục vụ theo dõi và vận hành cống.', 'station-small'),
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
    ['all', 'Tất cả ngày (ô trống nếu không đo)'],
    ['observed_only', 'Bỏ qua ngày trống'],
    ['ge_1gl', 'Các mốc ≥ 1 g/L (cảnh báo tưới/sinh hoạt)'],
    ['ge_4gl', 'Các mốc ≥ 4 g/L (ngưỡng ngăn mặn)'],
  ], 'all', 'Bộ lọc dòng');

  const resBar = node('div', undefined, 'st-res-bar');
  const resButtons = [['day', 'Ngày'], ['week', 'Tuần'], ['month', 'Tháng']].map(([k, text]) => {
    const b = node('button', text); b.type = 'button'; b.dataset.res = k;
    b.addEventListener('click', () => { state.resolution = k; state.offset = 0; state.activeScenario = null; syncControls(); runQuery(); });
    return b;
  });
  resBar.append(...resButtons);

  const exportCsvBtn = node('button', 'Tải CSV', 'st-export-btn'); exportCsvBtn.type = 'button';
  const exportXlsxBtn = node('button', 'Tải Excel (.xlsx)', 'de-xlsx-btn'); exportXlsxBtn.type = 'button';
  const exportActions = node('div', undefined, 'de-export-actions');
  const exportPdfBtn = node('button', 'Tải PDF', 'de-xlsx-btn'); exportPdfBtn.type = 'button';
  exportActions.append(exportCsvBtn, exportXlsxBtn, exportPdfBtn);
  const groupBar = node('div', undefined, 'de-groups');
  groupBar.setAttribute('role', 'group'); groupBar.setAttribute('aria-label', 'Nhóm dữ liệu hiển thị và tải về');
  const unitSelect = node('select');
  for (const [value, text] of [['gl', 'Độ mặn (g/L)'], ['ec', 'EC (mS/m)']]) { const o = node('option', text); o.value = value; unitSelect.append(o); }
  unitSelect.value = 'gl';
  unitSelect.addEventListener('change', () => { state.unit = unitSelect.value; if (lastQuery) renderTable(lastQuery); });
  exportActions.append(unitSelect);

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
  const tableHost = node('div', undefined, 'de-table-host');
  const pagerHost = node('div', undefined, 'de-pager');
  const dictDetails = node('details', undefined, 'de-dict-details');
  dictDetails.append(node('summary', 'Giải thích các cột'));
  const dictBody = node('div');
  dictDetails.append(dictBody);

  const previewCard = node('article', undefined, 'panel de-card');
  const previewHead = node('div', undefined, 'de-station-header');
  previewHead.append(node('h3', '3. Xem trước và tải'), exportActions);
  previewCard.append(previewHead, groupBar, summaryBar, tableHost, pagerHost);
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
    for (const h of ['Tên cột (key)', 'Ý nghĩa', 'Đơn vị', 'Nguồn dữ liệu', 'Quyền công bố', 'Mô tả']) head.append(node('th', h));
    const thead = node('thead'); thead.append(head); tbl.append(thead);
    const tbody = node('tbody');
    for (const c of catalogData.columns) {
      const tr = node('tr');
      tr.append(node('td', c.key), node('td', c.label_vi), node('td', c.unit), node('td', c.source), node('td', c.licence), node('td', c.description));
      tbody.append(tr);
    }
    tbl.append(tbody); wrap.append(tbl);
    dictBody.replaceChildren(node('p', 'Bảng xem trước và tệp tải về gồm đúng các nhóm dữ liệu đang chọn.', 'station-small'), wrap);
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

  const chosenColumns = () => groupColumnKeys(catalogData?.columns || [], state.groups, { all: state.allColumns, resolution: state.resolution });

  function setGroups(groups, all = false) {
    state.groups = groups;
    state.allColumns = all;
    renderGroupBar();
    if (lastQuery) renderTable(lastQuery);
  }

  function renderGroupBar() {
    if (!catalogData) return;
    const groups = COLUMN_GROUPS.filter(g => !g.staffOnly || catalogData.internal_access);
    const optional = groups.filter(g => !g.alwaysOn).map(g => g.id);
    const chips = groups.map(group => {
      const tick = node('input'); tick.type = 'checkbox';
      tick.checked = group.alwaysOn || state.groups.includes(group.id);
      tick.disabled = Boolean(group.alwaysOn);
      tick.addEventListener('change', () => setGroups(tick.checked ? [...state.groups, group.id] : state.groups.filter(id => id !== group.id)));
      const label = node('label'); label.append(tick, node('span', group.label));
      return label;
    });
    const all = node('button', 'Chọn tất cả', 'st-preset-btn'); all.type = 'button';
    all.setAttribute('aria-pressed', String(state.allColumns));
    all.addEventListener('click', () => state.allColumns ? setGroups([...DEFAULT_GROUPS]) : setGroups(optional, true));
    groupBar.replaceChildren(...chips, all);
  }

  function renderTable(data) {
    // in EC mode the converted salinity columns already show EC
    const shown = chosenColumns().filter(key => state.allColumns || state.unit !== 'ec' || key !== 'ec_obs_avg_mS_m');
    const cols = previewColumns(data.columns, shown, state.unit);
    const wrap = node('div', undefined, 'station-table-wrap de-table-wrap');
    const tbl = node('table', undefined, 'station-table');
    const head = node('tr');
    for (const c of cols) {
      const th = node('th', c.label);
      th.title = `${c.key} · ${c.source}`;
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
          if (c.key === 'salinity_source_flag') {
            const [txt, tone] = FLAG_META[r[c.key]] || [r[c.key] || '—', 'muted'];
            const td = node('td'); td.append(badge(txt, tone)); tr.append(td);
          } else {
            const text = cellText(r, c.key, state.unit);
            tr.append(node('td', text, text === '—' ? 'st-null-cell' : undefined));
          }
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
      const data = await workspaceAPI(`/station-research/data-explorer/query?${explorerQueryParams(state)}`, { timeoutMs: 90_000 });
      if (destroyed || mine !== reqId) return;
      lastQuery = data;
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
      const [keys, ...rows] = parseCsv(await response.text());
      if (rows.length > PDF_MAX_ROWS) throw new Error(`${rows.length} dòng, PDF chỉ nhận tối đa ${PDF_MAX_ROWS}. Thu hẹp thời gian hoặc tải Excel.`);
      const cols = previewColumns(catalogData.columns, chosenColumns(), state.unit);
      const sheet = node('div', undefined, 'de-print');
      const table = node('table'), head = node('tr'), body = node('tbody');
      head.append(...cols.map(c => node('th', c.label)));
      const thead = node('thead'); thead.append(head);
      for (const values of rows) {
        const row = Object.fromEntries(keys.map((key, i) => [key, values[i]])), tr = node('tr');
        tr.append(...cols.map(c => node('td', cellText(row, c.key, state.unit)))); body.append(tr);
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
