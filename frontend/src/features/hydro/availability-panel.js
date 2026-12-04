import { createRequestGate } from '../../api.js';
import { node } from '../../shared/ui.js';
import { hydroAPI } from './hydro-api.js';

const nf = new Intl.NumberFormat('vi-VN');
const GROUP = {
  'EC_rows_all_sources': 'obs', 'EC_MRC_monthly_rows(MY_THO,TAN_CHAU,MY_THUAN)': 'obs', 'EC_dense_daily_rows(bulletins,ODM)': 'obs', 'HullQ_unique_hours_all_stations': 'obs',
  'HullWL_hours_all_stations': 'obs', 'UHSLC_VungTau_hours': 'obs', 'FES2022b_hours(2 mouths proxies)': 'model', 'GTSM_v3_point_hours(14 pts x 2 vars)': 'model',
  'Bathymetry_Hull_2018_single_beam': 'surv', 'Bathymetry_PANGAEA_2018_multibeam(EGM2008)': 'surv',
};
const GROUP_TEXT = { obs: 'Quan trắc (mỗi cột đơn vị đếm riêng)', model: 'Mô hình (không phải quan trắc)', surv: 'Khảo sát một lần' };
const FOCUS = new Set([2016, 2018, 2025, 2026]);

/** Class of one matrix cell. Presence only; colours never encode the size of different units against each other. */
export function cellClass(key, value) {
  if (!value) return 'none';
  return `has-${GROUP[key] || 'obs'}`;
}
export function filterYears(rows, { from, to, onlyHydro }) {
  return rows.filter(r => r.year >= from && r.year <= to
    && (!onlyHydro || (r['HullQ_unique_hours_all_stations'] || r['HullWL_hours_all_stations'] || r['GTSM_v3_point_hours(14 pts x 2 vars)'])));
}

export function createAvailabilityPanel(host, api = hydroAPI) {
  const gate = createRequestGate();
  const state = { matrix: null, from: 2010, to: 2026, onlyHydro: false, selected: 2018, groups: new Set(['obs', 'model', 'surv']) };
  host.innerHTML = `
    <p class="hydro-must-read subtle">Mỗi cột có đơn vị đếm riêng (mẫu tháng, trạm-ngày, giờ, giờ-điểm). Các cột <b>không được cộng</b> thành tổng số mẫu huấn luyện. Màu chỉ cho biết có hay không có dữ liệu, không so sánh độ lớn giữa các đại lượng.</p>
    <form class="hydro-controls" aria-label="Lọc ma trận độ phủ">
      <label>Từ năm<input type="number" name="from" min="1985" max="2026" value="2010"></label><label>Đến năm<input type="number" name="to" min="1985" max="2026" value="2026"></label>
      <label class="check"><input type="checkbox" name="hydro"> Chỉ năm có thủy văn (Hull hoặc GTSM)</label>
      <fieldset class="hydro-checks" data-slot="groups"><legend>Loại đại lượng</legend></fieldset>
      <button type="submit">Áp dụng</button>
    </form>
    <p class="hydro-status" role="status" data-slot="status">Đang tải…</p>
    <div class="hydro-heat-wrap" data-slot="heat" tabindex="0" aria-label="Ma trận độ phủ theo năm và đại lượng"></div>
    <div class="hydro-grid">
      <div data-slot="detail" aria-live="polite"></div>
      <div data-slot="overlap"></div>
    </div>
    <details class="hydro-note"><summary>Danh mục tài sản dữ liệu (DATA_CATALOG)</summary><label>Tìm<input type="search" data-slot="catSearch" placeholder="tên, tham số, nguồn"></label><div class="table-wrap" data-slot="catalog"></div></details>`;
  const $$ = name => host.querySelector(`[data-slot="${name}"]`);
  const form = host.querySelector('form');
  let catalog = null;

  const setStatus = (t, kind = '') => { const s = $$('status'); s.textContent = t; s.className = `hydro-status ${kind}`; };

  async function load() {
    const req = gate.next();
    try {
      if (!state.matrix) {
        state.matrix = await api.availabilityMatrix({ signal: req.signal });
        const box = $$('groups');
        for (const [g, text] of Object.entries(GROUP_TEXT)) { const l = node('label'); const c = node('input'); c.type = 'checkbox'; c.name = g; c.checked = true; l.append(c, document.createTextNode(' ' + text)); box.append(l); }
        $$('overlap').replaceChildren(overlapTable(state.matrix.pairwise_overlap));
      }
      if (!req.isCurrent()) return;
      render();
      await select(state.selected, req);
    } catch (error) {
      if (error.name === 'AbortError' || !req.isCurrent()) return;
      setStatus(error.status === 503 ? `Dữ liệu chưa sẵn sàng: ${error.message}` : error.message, 'error');
    }
  }

  function overlapTable(rows) {
    const t = node('table', undefined, 'hydro-table');
    t.innerHTML = '<caption>Số năm hai nguồn cùng có dữ liệu</caption><thead><tr><th>Nguồn A</th><th>Nguồn B</th><th>Số năm</th><th>Các năm</th></tr></thead>';
    const b = node('tbody');
    for (const r of rows) { const tr = node('tr'); [r.a, r.b, String(r.years_overlap), r.years].forEach((v, i) => tr.append(node('td', v, i === 2 ? 'num' : ''))); b.append(tr); }
    t.append(b); return t;
  }

  function render() {
    const m = state.matrix;
    const quantities = m.quantities.filter(q => state.groups.has(GROUP[q.key]));
    const years = filterYears(m.years, state).sort((a, b) => b.year - a.year);
    setStatus(`${years.length} năm × ${quantities.length} đại lượng · bấm một năm để xem khả năng sử dụng cho từng bài toán`);
    const t = node('table', undefined, 'hydro-heat');
    const head = node('tr'); head.append(node('th', 'Năm'));
    for (const q of quantities) { const th = node('th', q.label); th.title = `${q.count_unit}. ${q.caution}`; head.append(th); }
    const thead = node('thead'); thead.append(head); t.append(thead);
    const body = node('tbody');
    for (const r of years) {
      const tr = node('tr', undefined, `${FOCUS.has(r.year) ? 'focus-year ' : ''}${r.year === state.selected ? 'selected' : ''}`);
      tr.append(node('th', String(r.year)));
      for (const q of quantities) {
        const v = r[q.key];
        const td = node('td', v ? nf.format(v) : '—', cellClass(q.key, v));
        td.title = `${q.label} · ${r.year}: ${v ? nf.format(v) + ' ' + q.count_unit : 'không có dữ liệu'}`;
        tr.append(td);
      }
      tr.addEventListener('click', () => select(r.year));
      body.append(tr);
    }
    t.append(body);
    $$('heat').replaceChildren(t);
    const legend = node('ul', undefined, 'hydro-legend');
    for (const [k, text] of Object.entries(GROUP_TEXT)) { const li = node('li'); li.append(node('i', '', `sw cell-${k}`), document.createTextNode(text)); legend.append(li); }
    const none = node('li'); none.append(node('i', '', 'sw cell-none'), document.createTextNode('Không có dữ liệu'));
    legend.append(none);
    $$('heat').after(legend);
    host.querySelectorAll('.hydro-legend').forEach((l, i, all) => { if (i < all.length - 1) l.remove(); });
  }

  async function select(year, existingReq) {
    state.selected = year;
    const req = existingReq || gate.next();
    host.querySelectorAll('.hydro-heat tbody tr').forEach(tr => tr.classList.toggle('selected', tr.firstChild.textContent === String(year)));
    const detail = $$('detail');
    try {
      const [us, ec, months] = await Promise.all([api.availabilityUsability({ year }, { signal: req.signal }), api.availabilityEc({ year }, { signal: req.signal }),
        api.availabilityMonths({ year }, { signal: req.signal }).catch(() => null)]);
      if (!req.isCurrent()) return;
      const box = node('div');
      box.append(node('h4', `Năm ${year}`));
      if (us.note) box.append(node('p', us.note, 'subtle'));
      const ul = node('ul', undefined, 'hydro-usable');
      for (const q of us.questions) { const li = node('li'); li.append(node('span', q.usable ? 'Dùng được ' : 'Không dùng được ', q.usable ? 'yes' : 'no'), document.createTextNode(`${q.question}. `), node('small', q.rule, 'subtle')); ul.append(li); }
      box.append(node('h5', 'Khả năng sử dụng cho từng bài toán'), ul);
      box.append(node('h5', 'EC/độ mặn trong bộ hợp nhất'));
      if (ec.status === 'NO_DATA') box.append(node('p', ec.reason, 'subtle'));
      else {
        const t = node('table', undefined, 'hydro-table');
        t.innerHTML = '<thead><tr><th>Kiểu tổng hợp</th><th>Nguồn</th><th>Dòng</th><th>Trạm</th><th>Ngày</th><th>Từ</th><th>Đến</th></tr></thead>';
        const b = node('tbody');
        for (const r of ec.rows) { const tr = node('tr'); [r.aggregation, r.source_id, nf.format(r.rows), String(r.stations), String(r.days), r.first, r.last].forEach((v, i) => tr.append(node('td', v, i >= 2 && i <= 4 ? 'num' : ''))); b.append(tr); }
        t.append(b); box.append(t, node('p', ec.total_rows_note, 'subtle'));
      }
      if (months && months.status === 'OK') {
        box.append(node('h5', 'Phủ theo tháng (mỗi cột đơn vị riêng)'));
        const t = node('table', undefined, 'hydro-heat');
        const hr = node('tr'); hr.append(node('th', 'Tháng')); months.columns.forEach(c => { const th = node('th', c.replace(/_/g, ' ')); hr.append(th); });
        const th = node('thead'); th.append(hr); t.append(th);
        const b = node('tbody');
        for (const m of months.months) { const tr = node('tr'); tr.append(node('th', m.month)); months.columns.forEach(c => tr.append(node('td', m[c] ? nf.format(m[c]) : '—', m[c] ? 'has-obs' : 'none'))); b.append(tr); }
        t.append(b);
        const wrap = node('div', undefined, 'hydro-heat-wrap'); wrap.append(t); box.append(wrap, node('p', months.note, 'subtle'));
      }
      detail.replaceChildren(box);
    } catch (error) {
      if (error.name === 'AbortError') return;
      detail.replaceChildren(node('p', error.message, 'hydro-status error'));
    }
  }

  async function loadCatalog() {
    if (catalog) return;
    try { catalog = (await api.availabilityCatalog()).items; } catch (e) { $$('catalog').textContent = e.message; return; }
    renderCatalog('');
  }
  function renderCatalog(q) {
    const rows = catalog.filter(r => !q || Object.values(r).join(' ').toLowerCase().includes(q.toLowerCase())).slice(0, 200);
    const t = node('table', undefined, 'hydro-table');
    t.innerHTML = '<thead><tr><th>Tài sản</th><th>Vòng đời</th><th>Tham số</th><th>Độ phân giải</th><th>Tổng hợp</th><th>Từ</th><th>Đến</th><th>Dòng quan trắc</th><th>Tọa độ</th><th>Quyền phân phối</th></tr></thead>';
    const b = node('tbody');
    for (const r of rows) { const tr = node('tr'); [r.asset_id, r.lifecycle, r.parameter, r.temporal_resolution, r.aggregation_type, r.time_start, r.time_end, r.observation_row_count, r.coordinate_status, r.redistribution_status].forEach(v => tr.append(node('td', v === null || v === undefined ? '—' : String(v)))); b.append(tr); }
    t.append(b); $$('catalog').replaceChildren(t);
  }
  host.querySelector('details').addEventListener('toggle', e => { if (e.target.open) loadCatalog(); });
  $$('catSearch').addEventListener('input', e => catalog && renderCatalog(e.target.value));
  form.addEventListener('submit', e => {
    e.preventDefault();
    state.from = Number(form.from.value) || 1985; state.to = Number(form.to.value) || 2026; state.onlyHydro = form.hydro.checked;
    state.groups = new Set([...form.querySelectorAll('[data-slot=groups] input:checked')].map(c => c.name));
    render();
  });
  return { load, resize() {}, destroy() {}, get state() { return state; } };
}
