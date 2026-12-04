import { createRequestGate } from '../../api.js';
import { node } from '../../shared/ui.js';
import { hydroAPI } from './hydro-api.js';
import { demean, drawDots, drawLines, drawScatter, linearFit, PALETTE } from './line-chart.js';

const nf = (d = 3) => new Intl.NumberFormat('vi-VN', { maximumFractionDigits: d, minimumFractionDigits: d });
const f = v => (v === null || v === undefined ? '—' : nf(3).format(v));
const STATION_COLOR = { Vungtau: '#009E73', Anthuan: '#E69F00', Trande: '#CC79A7', Mythuan: '#0072B2', Cantho: '#D55E00', Vamnao: '#56B4E9' };
const SEASON_COLOR = { dry: '#D55E00', flood: '#0072B2', other: '#9aa5b1' };
const SEASON_TEXT = { dry: 'Mùa khô (tháng 2–4)', flood: 'Mùa lũ (tháng 8–10)', other: 'Các tháng còn lại' };

/** Group harmonic rows into dot items. CI of the ratio only reflects the station amplitude (reference amplitude held fixed). */
export function harmonicItems(rows, { constituent, measure, groupOf, colorOf }) {
  return rows.filter(r => r.station && r.station !== 'Vungtau' && r.constituent === constituent).map(r => {
    const ratio = measure === 'ratio';
    return {
      label: r.label, group: groupOf(r), color: colorOf(r),
      value: ratio ? r.amp_ratio_to_ref : r.phase_lag_h_vs_ref,
      lo: ratio ? r.amp_ci_lo / r.ref_amplitude_m : r.lag_ci_lo, hi: ratio ? r.amp_ci_hi / r.ref_amplitude_m : r.lag_ci_hi,
    };
  });
}

export function createPropagationPanel(host, api = hydroAPI) {
  const gate = createRequestGate();
  const state = { year: 2018, season: 'year', variant: 'published', constituent: 'M2', measure: 'ratio', start: '2018-06-01', end: '2018-06-14',
    stations: new Set(['Vungtau', 'Mythuan']), relStation: 'Cantho', options: null };
  host.innerHTML = `
    <div class="tide-notice" role="note">
      <span class="badge-st research">Hồi cứu 2016 và 2018, không phải dự báo</span>
      <span class="badge-st research">Đồng hồ Hull UTC+7 là giả thuyết</span>
      <span class="badge-st research">Độ lệch pha không phải thời gian vận chuyển muối</span>
      <details class="hydro-must-read"><summary>Xem đủ các giới hạn khi diễn giải</summary><ul data-slot="caveats"></ul></details>
    </div>
    <form class="hydro-controls tide-ctl" aria-label="Chọn năm, mùa và đồng hồ Hull">
      <label class="inline">Năm<select name="year"><option>2016</option><option selected>2018</option></select></label>
      <label class="inline">Mùa<select name="season"><option value="year">Cả năm</option><option value="dry">Mùa khô (2–4)</option><option value="flood">Mùa lũ (8–10)</option></select></label>
      <label class="inline">Đồng hồ Hull<select name="variant"><option value="published">Như công bố</option><option value="utc7">Giả thuyết UTC+7</option></select></label>
      <label class="inline">Thành phần<select name="constituent"><option>M2</option><option>S2</option><option>K1</option><option>O1</option></select></label>
      <label class="inline">Đại lượng<select name="measure"><option value="ratio">Tỷ lệ biên độ</option><option value="lag">Độ lệch pha</option></select></label>
      <span class="hl-count" role="status" data-slot="status">Đang tải…</span>
    </form>
    <div class="subtabs" role="tablist" aria-label="Nhóm phân tích truyền triều" data-slot="grpTabs">
      <button type="button" role="tab" data-grp="series">Chuỗi mực nước</button><button type="button" role="tab" data-grp="amp">Biên độ và độ lệch pha</button>
      <button type="button" role="tab" data-grp="season">Mùa khô và mùa lũ</button><button type="button" role="tab" data-grp="disc">Lưu lượng Tân Châu</button>
    </div>
    <div class="grp" data-grp="series">
      <form class="hydro-controls" data-slot="seriesForm">
        <fieldset class="hydro-checks" data-slot="stationChecks"><legend>Chuỗi so sánh (mặc định: Vũng Tàu và Mỹ Thuận)</legend></fieldset>
        <label class="inline">Từ ngày<input type="date" name="start"></label><label class="inline">Đến ngày<input type="date" name="end"></label><button type="submit">Vẽ</button>
      </form>
      <p class="subtle" data-slot="dependentNote"></p>
      <div class="hydro-chart-wrap" data-slot="series"></div>
      <div class="hydro-chart-wrap" data-slot="qseries"></div>
    </div>
    <div class="grp" data-grp="amp" hidden>
      <h4 class="hydro-h">Tỷ lệ biên độ và độ lệch pha so với Vũng Tàu <small>(thanh: khoảng bootstrap theo khối 72 giờ)</small></h4>
      <div class="hydro-chart-wrap" data-slot="harm"></div>
      <details class="hl-limits"><summary>Bảng số liệu</summary><div class="table-wrap" data-slot="harmTable"></div></details>
    </div>
    <div class="grp" data-grp="season" hidden>
      <h4 class="hydro-h">Mùa khô và mùa lũ, cùng năm và cùng thành phần</h4>
      <div class="hydro-chart-wrap" data-slot="seasons"></div>
    </div>
    <div class="grp" data-grp="disc" hidden>
      <form class="hydro-controls"><label class="inline">Trạm nội địa<select name="relStation"><option value="Mythuan">Mỹ Thuận (sông Tiền)</option><option value="Cantho" selected>Cần Thơ (sông Hậu)</option><option value="Vamnao">Vàm Nao (kênh nối)</option></select></label></form>
      <p class="subtle">Giải thích đồng thời, hồi cứu: không phải mô hình dự báo; R² không phải độ chính xác dự báo.</p>
      <div class="hydro-two"><div class="hydro-chart-wrap" data-slot="scatterRatio"></div><div class="hydro-chart-wrap" data-slot="scatterCoast"></div></div>
      <div class="table-wrap" data-slot="relTable"></div>
      <div class="table-wrap" data-slot="cvTable"></div>
      <ul class="hydro-warnings" data-slot="relReading"></ul>
      <details class="hl-limits"><summary>Tỷ lệ giờ có lưu lượng âm theo trạm và tháng (quy ước dấu chưa xác minh)</summary><div class="table-wrap" data-slot="negQ"></div></details>
    </div>`;
  const $$ = name => host.querySelector(`[data-slot="${name}"]`);
  const form = host.querySelector('form.tide-ctl');
  const seriesForm = $$('seriesForm');
  const grpTabs = $$('grpTabs');
  function showGroup(g) {
    state.group = g;
    host.querySelectorAll('.grp').forEach(x => { x.hidden = x.dataset.grp !== g; });
    grpTabs.querySelectorAll('[data-grp]').forEach(b => { b.setAttribute('aria-selected', String(b.dataset.grp === g)); });
  }
  grpTabs.addEventListener('click', e => { const b = e.target.closest('[data-grp]'); if (b) showGroup(b.dataset.grp); });
  showGroup('series');

  const setStatus = (t, kind = '') => { const s = $$('status'); s.textContent = t; s.className = `hydro-status ${kind}`; };

  async function init(req) {
    state.options = await api.tideOptions({ signal: req.signal });
    $$('caveats').replaceChildren(...state.options.caveats.map(t => node('li', t)));
    const box = $$('stationChecks');
    for (const s of state.options.stations) {
      const lab = node('label');
      const cb = node('input'); cb.type = 'checkbox'; cb.name = s.id; cb.checked = state.stations.has(s.id); cb.disabled = !s.independent;
      lab.append(cb, document.createTextNode(` ${s.label}${s.independent ? '' : ' (không độc lập)'}`));
      if (!s.independent) lab.title = s.note;
      box.append(lab);
    }
    $$('dependentNote').textContent = 'Bình Đại (= Vũng Tàu + 0,397 m) và Bến Trại (= 1,044 × An Thuận − 0,005) là bản sao tuyến tính, nên không được vẽ như quan trắc độc lập. Vị trí các trạm Hull chưa xác minh nên không đặt lên bản đồ.';
    form.season.value = state.season;
  }

  async function load() {
    const req = gate.next();
    try {
      if (!state.options) await init(req);
      if (!req.isCurrent()) return;
      setStatus('Đang đọc kết quả truyền triều…');
      const common = { year: state.year, variant: state.variant };
      const [seriesRes, h16, h18, hDry, hFlood, rel, daily, qs] = await Promise.all([
        api.tideSeries({ ...common, start: state.start, end: state.end, stations: [...state.stations].join(',') }, { signal: req.signal }),
        api.tideHarmonics({ year: 2016, season: state.season, variant: state.variant }, { signal: req.signal }),
        api.tideHarmonics({ year: 2018, season: state.season, variant: state.variant }, { signal: req.signal }),
        api.tideHarmonics({ ...common, season: 'dry' }, { signal: req.signal }),
        api.tideHarmonics({ ...common, season: 'flood' }, { signal: req.signal }),
        api.tideDischargeRelation({ signal: req.signal }),
        Promise.all([2016, 2018].map(y => api.tideDischargeDaily({ station: state.relStation, year: y, variant: state.variant }, { signal: req.signal }))),
        Promise.all([2016, 2018].map(y => api.tideDischargeSummary({ year: y }, { signal: req.signal }))),
      ]);
      if (!req.isCurrent()) return;
      setStatus(`${state.variant === 'utc7' ? 'Giả thuyết đồng hồ UTC+7 (chưa được tài liệu xác nhận)' : 'Đồng hồ Hull như công bố'} · năm ${state.year} · hồi cứu, không phải dự báo vận hành`);
      renderSeries(seriesRes); renderHarmonics(h16, h18); renderSeasons(hDry, hFlood); renderRelation(rel, daily); renderNegQ(qs);
    } catch (error) {
      if (error.name === 'AbortError' || !req.isCurrent()) return;
      setStatus(error.status === 503 ? `Dữ liệu chưa sẵn sàng: ${error.message}` : error.message, 'error');
    }
  }

  function renderSeries(res) {
    const xs = res.t.map(t => Date.parse(`${t}Z`));      // drawing arithmetic only: the Hull clock has no zone
    const series = Object.entries(res.stations).map(([id, s]) => ({ name: `${s.label} (${s.branch})`, color: STATION_COLOR[id], width: id === 'Vungtau' ? 2.2 : 1.6, values: demean(s.values_m), unit: 'm (dị thường)' }));
    drawLines($$('series'), { xs, series, yLabel: 'Dị thường mực nước (m)', title: 'Mực nước Hull theo giờ', xFormat: v => new Date(v).toISOString().slice(5, 13).replace('T', ' ') + 'h' });
    drawLines($$('qseries'), { xs, height: 170, series: [{ name: 'Lưu lượng giờ Tân Châu (dấu âm không được diễn giải là dòng ngược)', color: PALETTE.other, width: 1.6, values: res.tan_chau_q_m3s, unit: 'm³/s' }], yLabel: 'Q (m³/s)', title: 'Lưu lượng Tân Châu theo giờ', xFormat: v => new Date(v).toISOString().slice(5, 10) });
  }

  function dots(el, items, yLabel, ref) { drawDots(el, { items, yLabel, title: yLabel, refLine: ref }); }

  function renderHarmonics(h16, h18) {
    const rows = [...h16.rows.map(r => ({ ...r, _y: 2016 })), ...h18.rows.map(r => ({ ...r, _y: 2018 }))];
    const items = harmonicItems(rows, { constituent: state.constituent, measure: state.measure, groupOf: r => String(r._y), colorOf: r => (r._y === 2016 ? '#0072B2' : '#D55E00') });
    dots($$('harm'), items, state.measure === 'ratio' ? `Tỷ lệ biên độ ${state.constituent} so với Vũng Tàu (${h16.season_label})` : `Độ lệch pha ${state.constituent} so với Vũng Tàu (giờ; không phải thời gian vận chuyển)`, state.measure === 'ratio' ? 1 : 0);
    const table = node('table', undefined, 'hydro-table');
    table.innerHTML = '<thead><tr><th>Trạm</th><th>Nhánh</th><th>Năm</th><th>Số giờ</th><th>Biên độ (m)</th><th>Tỷ lệ</th><th>Độ lệch pha (giờ)</th><th>Khoảng pha</th></tr></thead>';
    const body = node('tbody');
    for (const r of rows.filter(x => x.station && x.station !== 'Vungtau' && x.constituent === state.constituent)) {
      const tr = node('tr');
      [r.label, r.branch, String(r._y), String(r.n_hours), f(r.amplitude_m), f(r.amp_ratio_to_ref), f(r.phase_lag_h_vs_ref), `${f(r.lag_ci_lo)} – ${f(r.lag_ci_hi)}`].forEach((v, i) => tr.append(node('td', v, i > 2 ? 'num' : '')));
      body.append(tr);
    }
    table.append(body);
    $$('harmTable').replaceChildren(table);
  }

  function renderSeasons(dry, flood) {
    const rows = [...dry.rows.map(r => ({ ...r, _s: 'dry' })), ...flood.rows.map(r => ({ ...r, _s: 'flood' }))];
    const items = harmonicItems(rows, { constituent: state.constituent, measure: state.measure, groupOf: r => (r._s === 'dry' ? 'Mùa khô' : 'Mùa lũ'), colorOf: r => SEASON_COLOR[r._s] });
    dots($$('seasons'), items, state.measure === 'ratio' ? `Tỷ lệ biên độ ${state.constituent}, năm ${state.year}` : `Độ lệch pha ${state.constituent} (giờ), năm ${state.year}`, state.measure === 'ratio' ? 1 : 0);
  }

  function renderRelation(rel, daily) {
    const pts = daily.flatMap(d => d.items.map(i => ({ ...i, year: d.year })));
    const ratio = pts.map(p => ({ x: p.ln_q, y: p.inland_range_m / p.coast_range_m, color: SEASON_COLOR[p.season], title: `${p.date}: Q ${p.q_m3s} m³/s, tỷ lệ ${f(p.inland_range_m / p.coast_range_m)}` }));
    const fit = linearFit(ratio.map(p => p.x), ratio.map(p => p.y));
    const legend = Object.entries(SEASON_TEXT).map(([k, t]) => ({ color: SEASON_COLOR[k], text: t }));
    drawScatter($$('scatterRatio'), { points: ratio, xLabel: 'ln Q Tân Châu (Q là m³/s, trung bình trượt 25 giờ căn giữa)', yLabel: 'Biên độ ngày nội địa / ven biển', title: 'Tỷ lệ biên độ theo ln Q', line: fit, legend });
    const coast = pts.map(p => ({ x: p.coast_range_m, y: p.inland_range_m, color: SEASON_COLOR[p.season], title: `${p.date}: ven biển ${f(p.coast_range_m)} m, nội địa ${f(p.inland_range_m)} m` }));
    drawScatter($$('scatterCoast'), { points: coast, xLabel: 'Biên độ ngày Vũng Tàu (m)', yLabel: 'Biên độ ngày nội địa (m)', title: 'Biên độ nội địa theo biên độ ven biển', legend });
    const mine = rel.in_sample.filter(r => r.station === state.relStation);
    const t = node('table', undefined, 'hydro-table');
    t.innerHTML = '<caption>R² trên biên độ ngày nội địa (mét), trong mẫu, n ngày mỗi năm; ΔR² là phần thêm của ln Q</caption><thead><tr><th>Năm</th><th>n</th><th>Chỉ ven biển</th><th>+ ln Q</th><th>+ mùa</th><th>+ mùa + ln Q</th><th>ΔR² ln Q</th><th>ΔR² ln Q khi đã có mùa</th><th>Khoảng ΔR² (khối 14 ngày)</th><th>Tự tương quan phần dư</th><th>n hiệu dụng</th></tr></thead>';
    const tb = node('tbody');
    for (const r of mine) { const tr = node('tr'); [String(r.year), String(r.n_days), f(r.R2_coast_only), f(r.R2_coast_plus_lnQ), f(r.R2_coast_plus_season), f(r.R2_coast_season_lnQ), f(r.dR2_lnQ_over_coast), f(r.dR2_lnQ_over_coast_and_season), `${f(r.dR2_block_ci_lo)} – ${f(r.dR2_block_ci_hi)}`, f(r.resid_lag1_autocorr), f(r.n_eff_lag1)].forEach(v => tr.append(node('td', v, 'num'))); tb.append(tr); }
    t.append(tb); $$('relTable').replaceChildren(t);
    const c = node('table', undefined, 'hydro-table');
    c.innerHTML = '<caption>MAE (m) của biên độ ngày nội địa trên năm kiểm tra; tham số ước lượng ở năm kia</caption><thead><tr><th>Huấn luyện → kiểm tra</th><th>Trung bình năm huấn luyện</th><th>Chỉ ven biển</th><th>+ ln Q</th><th>+ mùa</th><th>+ mùa + ln Q</th><th>Độ lệch chuẩn năm kiểm tra</th></tr></thead>';
    const cb = node('tbody');
    for (const r of rel.cross_year.filter(x => x.station === state.relStation)) { const tr = node('tr'); [`${r.train_year} → ${r.test_year}`, f(r.MAE_m_mean_of_train), f(r.MAE_m_coast_only), f(r.MAE_m_coast_lnQ), f(r.MAE_m_coast_season), f(r.MAE_m_coast_season_lnQ), f(r.std_test_inland_range_m)].forEach((v, i) => tr.append(node('td', v, i ? 'num' : ''))); cb.append(tr); }
    c.append(cb); $$('cvTable').replaceChildren(c);
    $$('relReading').replaceChildren(...rel.reading.map(x => node('li', x)));
  }

  function renderNegQ(qs) {
    const labelOf = {}; for (const q of qs) for (const r of q.rows) labelOf[r.station] = r.label;
    const stations = Object.keys(labelOf);
    const t = node('table', undefined, 'hydro-table');
    t.innerHTML = '<thead><tr><th>Trạm</th><th>Năm</th>' + Array.from({ length: 12 }, (_, i) => `<th>T${i + 1}</th>`).join('') + '</tr></thead>';
    const tb = node('tbody');
    for (const q of qs) for (const st of stations) {
      const tr = node('tr'); tr.append(node('td', labelOf[st]), node('td', String(q.year)));
      for (let m = 1; m <= 12; m++) { const r = q.rows.find(x => x.station === st && x.month === m); tr.append(node('td', r ? `${Math.round(r.negative_share * 100)} %` : '—', 'num')); }
      tb.append(tr);
    }
    t.append(tb);
    $$('negQ').replaceChildren(t, node('p', qs[0].sign_note, 'subtle'));
  }

  form.addEventListener('change', () => {
    state.year = Number(form.year.value); state.season = form.season.value; state.variant = form.variant.value; state.constituent = form.constituent.value; state.measure = form.measure.value;
    state.start = `${state.year}-06-01`; state.end = `${state.year}-06-14`; seriesForm.start.value = state.start; seriesForm.end.value = state.end;
    load();
  });
  seriesForm.addEventListener('submit', e => {
    e.preventDefault();
    state.start = seriesForm.start.value; state.end = seriesForm.end.value;
    state.stations = new Set([...seriesForm.querySelectorAll('input[type=checkbox]:checked')].map(c => c.name));
    load();
  });
  host.querySelector('[name=relStation]').addEventListener('change', e => { state.relStation = e.target.value; load(); });
  seriesForm.start.value = state.start; seriesForm.end.value = state.end;
  return { load, resize() {}, destroy() {}, get state() { return state; } };
}
