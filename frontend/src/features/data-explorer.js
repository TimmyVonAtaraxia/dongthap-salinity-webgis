import { getAuthorizationHeader } from '../auth/auth-service.js';
import { node, save } from '../shared/ui.js';
import { workspaceAPI } from '../shared/workspace-api.js';
import { COLUMN_GROUPS, explorerFilename, explorerQueryParams, visibleColumns } from './data-explorer-model.js';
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
  NO_SALINITY_DATA: ['NULL (thiếu đo)', 'muted'],
};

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
    limit: 100,
    offset: 0,
    activeScenario: null,
    readinessFilter: 'ready',
    onlyReadyPicker: true,
    activeGroups: new Set(['basic', 'salinity', 'rf', 'tide', 'meteo', 'provenance', 'hydro_internal']),
  };

  const root = node('div', undefined, 'de-root');
  root.append(
    node('h2', 'Kho dữ liệu dùng chung (Self-Service Data Explorer)'),
    node('p', 'Truy cập, lọc nhiều trạm cùng lúc và tải về dữ liệu sạch đã chuẩn hóa (độ mặn g/L & EC, dự báo RF, triều FES2022b, khí tượng Open-Meteo theo tọa độ) để tự phân tích báo cáo hoặc huấn luyện mô hình (LSTM, XGBoost, tương quan).', 'station-small'),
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
    makeScenarioBtn('ml', '🔬 Nghiên cứu ML (LSTM / XGBoost)', '365 ngày liên tục · Ngày · 8 trạm Sông Tiền', () => {
      if (!catalogData) return;
      const preset = catalogData.presets.find(p => p.id === 'song_tien_key');
      if (preset) state.stations = [...preset.station_ids];
      const end = new Date(`${catalogData.default_date_to}T00:00:00Z`);
      const start = new Date(end.getTime() - 364 * 86_400_000);
      state.dateFrom = start.toISOString().slice(0, 10);
      state.dateTo = catalogData.default_date_to;
      state.resolution = 'day'; state.rowFilter = 'all'; state.offset = 0;
      syncControls(); runQuery();
    }),
    makeScenarioBtn('gates', '🚪 Báo cáo vận hành cống', 'Mùa khô 2025–2026 · Chỉ ngày có đo mặn thực tế', () => {
      if (!catalogData) return;
      const preset = catalogData.presets.find(p => p.id === 'song_tien_key');
      if (preset) state.stations = [...preset.station_ids];
      state.dateFrom = '2025-12-01'; state.dateTo = '2026-05-31';
      state.resolution = 'day'; state.rowFilter = 'observed_only'; state.offset = 0;
      syncControls(); runQuery();
    }),
    makeScenarioBtn('ge4', '⚠️ Lọc các mốc mặn ≥ 4 g/L', '2024–2026 · Ngưỡng ngăn mặn nghiêm trọng', () => {
      if (!catalogData) return;
      const preset = catalogData.presets.find(p => p.id === 'song_tien_key');
      if (preset) state.stations = [...preset.station_ids];
      state.dateFrom = '2024-01-01'; state.dateTo = catalogData.default_date_to;
      state.resolution = 'day'; state.rowFilter = 'ge_4gl'; state.offset = 0;
      syncControls(); runQuery();
    }),
  );

  // ---- Station readiness summary table
  const readinessCard = node('article', undefined, 'panel de-card de-readiness-card');
  const readinessSummary = node('span', '', 'station-small');
  const readinessFilters = node('div', undefined, 'de-readiness-filters');
  const readinessBtns = [
    ['ready', 'Đủ dữ liệu'],
    ['intraday', 'Có sóng 2 giờ'],
    ['rf', 'Có RF trực tiếp'],
    ['all', 'Tất cả trạm'],
  ].map(([key, label]) => {
    const b = node('button', label, 'st-preset-btn'); b.type = 'button';
    b.dataset.filter = key;
    b.setAttribute('aria-pressed', String(key === state.readinessFilter));
    b.addEventListener('click', () => { state.readinessFilter = key; renderReadinessTable(); });
    return b;
  });
  readinessFilters.append(...readinessBtns);
  const readinessHead = node('div', undefined, 'de-readiness-head');
  readinessHead.append(node('h3', 'Thống kê mức độ đầy đủ dữ liệu các trạm'), readinessSummary, readinessFilters);
  const readinessHost = node('div', undefined, 'station-table-wrap de-readiness-wrap');
  readinessCard.append(readinessHead, readinessHost);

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
  stationHeader.append(node('h3', '1. Chọn các trạm muốn lấy dữ liệu (tối đa 15 trạm)'), stationSearch, onlyReadyWrap, stationCountLabel);
  const stationGrid = node('div', undefined, 'de-station-grid');
  stationCard.append(stationHeader, presetRow, stationGrid);

  // ---- Filters & export bar
  const filterCard = node('article', undefined, 'panel de-card');
  const fromEl = node('input'); fromEl.type = 'date';
  const toEl = node('input'); toEl.type = 'date';
  const statEl = select([['at_07h', 'Độ mặn 07h'], ['daily_max', 'Cực đại ngày']], 'at_07h', 'Kiểu số đo');
  const rowFilterEl = select([
    ['all', 'Tất cả ngày liên tục (giữ NULL nếu thiếu đo)'],
    ['observed_only', 'Chỉ dòng có bản tin đo mặn thực tế'],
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

  const exportCsvBtn = node('button', 'Tải CSV (UTF-8 BOM)', 'st-export-btn'); exportCsvBtn.type = 'button';
  const exportXlsxBtn = node('button', 'Tải Excel (.xlsx)', 'de-xlsx-btn'); exportXlsxBtn.type = 'button';
  const exportActions = node('div', undefined, 'de-export-actions');
  exportActions.append(exportCsvBtn, exportXlsxBtn);

  const filterControls = node('div', undefined, 'station-controls');
  filterControls.append(
    field('Từ ngày', fromEl),
    field('Đến ngày', toEl),
    field('Độ phân giải (DATE_TRUNC)', resBar),
    field('Kiểu đo mặn', statEl),
    field('Lọc dòng', rowFilterEl),
    exportActions,
  );

  const colToggles = node('div', undefined, 'de-col-toggles');
  filterCard.append(node('h3', '2. Lọc thời gian, độ phân giải & Xuất file'), filterControls, colToggles);

  // ---- Summary KPI + Table + Pagination + Dictionary
  const summaryBar = node('div', undefined, 'st-summary-bar');
  const policyNote = node('p', '', 'station-small');
  const tableHost = node('div', undefined, 'de-table-host');
  const pagerHost = node('div', undefined, 'de-pager');
  const dictDetails = node('details', undefined, 'de-dict-details');
  dictDetails.append(node('summary', 'Từ điển cột, đơn vị & nguồn gốc dữ liệu (Data Dictionary)'));
  const dictBody = node('div');
  dictDetails.append(dictBody);

  root.append(scenarioBar, readinessCard, stationCard, filterCard, summaryBar, policyNote, tableHost, pagerHost, dictDetails);
  host.replaceChildren(root);

  const foldText = value => String(value || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();

  function renderReadinessTable() {
    if (!catalogData) return;
    const all = catalogData.stations || [];
    const readyCount = all.filter(isPresentationStation).length;
    const rfCount = all.filter(s => s.has_rf).length;
    const intradayCount = all.filter(s => s.has_intraday_2h).length;
    readinessSummary.textContent = `Đủ dữ liệu: ${readyCount}/${all.length} · Có RF trực tiếp: ${rfCount} · Có chuỗi 2 giờ (2019–2023): ${intradayCount}`;
    readinessBtns.forEach(b => b.setAttribute('aria-pressed', String(b.dataset.filter === state.readinessFilter)));

    const list = all.filter(s => {
      if (state.readinessFilter === 'ready') return isPresentationStation(s);
      if (state.readinessFilter === 'intraday') return Boolean(s.has_intraday_2h);
      if (state.readinessFilter === 'rf') return Boolean(s.has_rf);
      return true;
    });
    const tbl = node('table', undefined, 'station-table');
    const head = node('tr');
    for (const h of ['Trạm', 'Tuyến / Nhánh', 'Số ngày đo', 'Giai đoạn', 'RF trực tiếp', 'Sóng 2 giờ', 'Thao tác']) head.append(node('th', h));
    const thead = node('thead'); thead.append(head); tbl.append(thead);
    const tbody = node('tbody');
    for (const s of list) {
      const tr = node('tr');
      const daysVal = Number.isFinite(s.days) ? s.days : s.rows;
      const daysText = `${fmt(daysVal, 0)} ngày${s.has_intraday_2h ? ' · +2h' : ''}`;
      const period = s.first && s.last ? `${s.first.slice(0, 7)} → ${s.last.slice(0, 7)}` : '—';
      const rfTd = node('td');
      rfTd.append(s.has_rf ? badge('Có', 'ok') : badge('Không', 'muted'));
      const i2Td = node('td');
      i2Td.append(s.has_intraday_2h ? badge('Có (2019–2023)', 'ok') : badge('Nội suy/Chưa có', 'muted'));
      const actTd = node('td', undefined, 'de-row-actions');
      const mapBtn = node('button', 'Xem trên bản đồ', 'de-mini-btn'); mapBtn.type = 'button';
      mapBtn.addEventListener('click', () => {
        window.dispatchEvent(new CustomEvent('workspace:focus-station-on-map', { detail: { station_id: s.station_id } }));
      });
      const pickBtn = node('button', 'Lấy dữ liệu', 'de-mini-btn is-primary'); pickBtn.type = 'button';
      pickBtn.addEventListener('click', () => {
        state.stations = [s.station_id];
        state.offset = 0;
        state.activeScenario = null;
        syncControls();
        runQuery();
        filterCard.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
      });
      actTd.append(mapBtn, pickBtn);
      tr.append(
        node('td', `${s.name}${s.chainage_km != null ? ` (${fmt(s.chainage_km, 1)} km)` : ''}`),
        node('td', s.branch || s.river_system || '—'),
        node('td', daysText),
        node('td', period),
        rfTd,
        i2Td,
        actTd,
      );
      tbody.append(tr);
    }
    tbl.append(tbody);
    readinessHost.replaceChildren(tbl);
  }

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
      const meta = `${s.chainage_km != null ? `${fmt(s.chainage_km, 1)} km · ` : ''}${daysVal} ngày${s.has_rf ? ' · RF' : ''}${s.has_intraday_2h ? ' · Sóng 2h' : ''}`;
      item.append(cb, node('span', s.name, 'de-st-name'), node('small', meta));
      stationGrid.append(item);
    }
  }

  function renderColumnToggles() {
    if (!catalogData) return;
    colToggles.replaceChildren(node('span', 'Nhóm cột hiển thị:', 'station-small'));
    for (const g of COLUMN_GROUPS) {
      if (g.staffOnly && !catalogData.internal_access) continue;
      const lbl = node('label', undefined, 'de-col-check');
      const cb = node('input'); cb.type = 'checkbox';
      cb.checked = state.activeGroups.has(g.id);
      if (g.alwaysOn) cb.disabled = true;
      cb.addEventListener('change', () => {
        if (cb.checked) state.activeGroups.add(g.id);
        else state.activeGroups.delete(g.id);
        if (lastQuery) renderTable(lastQuery);
      });
      lbl.append(cb, document.createTextNode(` ${g.label}`));
      colToggles.append(lbl);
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

  function renderTable(data) {
    const cols = visibleColumns(data.columns, state.activeGroups, data.internal_access);
    const wrap = node('div', undefined, 'station-table-wrap de-table-wrap');
    const tbl = node('table', undefined, 'station-table');
    const head = node('tr');
    for (const c of cols) {
      const th = node('th', `${c.label_vi}${c.unit && c.unit !== '—' && c.unit !== 'YYYY-MM-DD' ? ` (${c.unit})` : ''}`);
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
          const v = r[c.key];
          if (c.key === 'salinity_source_flag') {
            const td = node('td');
            const [txt, tone] = FLAG_META[v] || [v || '—', 'muted'];
            td.append(badge(txt, tone));
            tr.append(td);
          } else if (v === null || v === undefined) {
            tr.append(node('td', 'NULL', 'st-null-cell'));
          } else if (typeof v === 'number') {
            const digits = c.key.includes('days') ? 0 : (c.key.includes('salinity') || c.key.includes('onshore') ? 3 : 2);
            tr.append(node('td', fmt(v, digits)));
          } else {
            tr.append(node('td', String(v)));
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
        badge(data.aggregation_engine === 'POSTGRES_DATE_TRUNC' ? 'PostgreSQL DATE_TRUNC' : 'Archive fallback', 'ok'),
      );
      renderTable(data);
    } catch (error) {
      if (!destroyed && mine === reqId) tableHost.replaceChildren(node('p', `Lỗi truy vấn Kho dữ liệu: ${error.message}`, 'notice error'));
    }
  }

  async function downloadFile(ext) {
    const q = explorerQueryParams(state, { forExport: true });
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

  async function loadCatalogAndQuery() {
    summaryBar.replaceChildren(node('span', 'Đang tải danh mục Kho dữ liệu…', 'station-small'));
    try {
      const data = await workspaceAPI('/station-research/data-explorer/catalog', { timeoutMs: 60_000 });
      if (destroyed) return;
      catalogData = data;
      if (!state.dateFrom) state.dateFrom = data.default_date_from;
      if (!state.dateTo) state.dateTo = data.default_date_to;
      if (!state.stations.length) state.stations = [...data.default_station_ids];
      policyNote.textContent = data.policy_note;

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
      renderColumnToggles();
      renderReadinessTable();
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
