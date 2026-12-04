import { createRequestGate } from '../../api.js';
import { node } from '../../shared/ui.js';
import { hydroAPI } from './hydro-api.js';
import { createHydroMap } from './hydro-map.js';
import { demean, drawLines, PALETTE } from './line-chart.js';

const nf = (d = 2) => new Intl.NumberFormat('vi-VN', { maximumFractionDigits: d, minimumFractionDigits: d });
const fmt = v => (v === null || v === undefined ? '—' : nf(3).format(v));
const OBS_LABEL = { none: 'Không hiển thị', hull_published: 'Hull Vũng Tàu, đồng hồ như công bố', hull_utc7: 'Hull Vũng Tàu, đồng hồ đọc như UTC+7 (giả thuyết)' };

export function seriesForChart(data, { anomaly, show }) {
  const f = anomaly ? demean : v => v;
  const out = [];
  if (show.twl) out.push({ name: 'GTSM mực nước tổng (mô hình)', color: PALETTE.model, width: 1.8, values: f(data.total_water_level_m), unit: 'm' });
  if (show.tide) out.push({ name: 'GTSM chỉ triều = TWL − nước dâng (suy ra)', color: PALETTE.derived, dash: '5 3', values: f(data.tide_only_m), unit: 'm' });
  if (show.fes && data.fes_tide_m) out.push({ name: 'FES2022b triều thiên văn (mô hình khác, vị trí khác)', color: PALETTE.fes, dash: '2 2', values: f(data.fes_tide_m), unit: 'm' });
  if (show.obs && data.observed_hull_vungtau_m) out.push({ name: `Quan trắc Hull Vũng Tàu (${data.observed_distance_km} km từ điểm này)`, color: PALETTE.observed, width: 2.2, values: demean(data.observed_hull_vungtau_m), unit: 'm (dị thường)' });
  return out;
}

export function createCoastalPanel(host, api = hydroAPI) {
  const gate = createRequestGate();
  const state = { point: '16651', year: 2018, start: '2018-06-01', end: '2018-06-14', observed: 'none', anomaly: true,
    show: { twl: true, tide: true, fes: true, obs: true }, meta: null };
  host.innerHTML = `
    <div class="hydro-grid">
      <div class="hydro-main">
        <form class="hydro-controls" aria-label="Chọn điểm, thời gian và chuỗi hiển thị">
          <label>Điểm GTSM<select name="point"></select></label>
          <label>Năm<select name="year"></select></label>
          <label>Từ ngày<input type="date" name="start" required></label>
          <label>Đến ngày<input type="date" name="end" required></label>
          <label>Quan trắc đối chiếu<select name="observed"></select></label>
          <button type="submit">Áp dụng</button>
        </form>
        <fieldset class="hydro-checks"><legend>Chuỗi hiển thị</legend>
          <label><input type="checkbox" name="twl" checked> Mực nước tổng (mô hình)</label>
          <label><input type="checkbox" name="tide" checked> Chỉ triều (suy ra)</label>
          <label><input type="checkbox" name="fes" checked> FES2022b</label>
          <label><input type="checkbox" name="obs" checked> Quan trắc Hull</label>
          <label><input type="checkbox" name="anomaly" checked> Dị thường (trừ trung bình khoảng chọn)</label>
        </fieldset>
        <p class="hydro-status" role="status" data-slot="status">Đang tải…</p>
        <div class="hydro-chart-wrap" data-slot="level"></div>
        <h4 class="hydro-h">Nước dâng khí tượng (GTSM storm surge residual)</h4>
        <div class="hydro-chart-wrap" data-slot="surge"></div>
        <h4 class="hydro-h">Biên độ ngày của triều suy ra theo năm (chu kỳ triều cường – triều kém)</h4>
        <p class="subtle" data-slot="dailyNote"></p>
        <div class="hydro-chart-wrap" data-slot="daily"></div>
        <h4 class="hydro-h">Đối chiếu trong khoảng đã chọn (dị thường, lag 0, không dịch thời gian)</h4>
        <div class="table-wrap" data-slot="metrics"></div>
        <ul class="hydro-warnings" data-slot="notes"></ul>
      </div>
      <aside class="hydro-side">
        <div class="hydro-map" data-slot="map" role="application" aria-label="Bản đồ 14 điểm GTSM ngoài khơi"></div>
        <div class="hydro-detail" data-slot="detail" aria-live="polite"></div>
        <details class="hydro-note" open><summary>Phân biệt bốn loại mực nước</summary><dl data-slot="defs"></dl></details>
        <details class="hydro-note"><summary>Giới hạn khoa học</summary><ul data-slot="limits"></ul></details>
      </aside>
    </div>`;
  const $$ = name => host.querySelector(`[data-slot="${name}"]`);
  const form = host.querySelector('form');
  const checks = host.querySelector('.hydro-checks');
  const mapApi = createHydroMap($$('map'));
  let loadedPoints = false;

  const setStatus = (t, kind = '') => { const s = $$('status'); s.textContent = t; s.className = `hydro-status ${kind}`; };

  async function init(req) {
    const meta = await api.coastalPoints({ signal: req.signal });
    state.meta = meta;
    const sel = form.point;
    sel.replaceChildren(...meta.points.map(p => { const o = node('option', `${p.point}${p.role !== 'OTHER_OFFSHORE_POINT' ? ' · đại diện ' + (p.role === 'CUA_TIEU' ? 'Cửa Tiểu' : 'Cửa Đại') : ''}`); o.value = p.point; return o; }));
    sel.value = state.point;
    form.year.replaceChildren(...meta.years_with_data.map(y => { const o = node('option', y); o.value = y; return o; }));
    form.year.value = String(state.year);
    form.observed.replaceChildren(...Object.entries(OBS_LABEL).map(([k, v]) => { const o = node('option', v); o.value = k; return o; }));
    form.start.value = state.start; form.end.value = state.end;
    const defs = $$('defs'); defs.replaceChildren();
    for (const [k, v] of Object.entries(meta.definitions)) { defs.append(node('dt', { total_water_level: 'Mực nước mô hình', storm_surge_residual: 'Nước dâng khí tượng', tide_only: 'Chỉ triều (suy ra)', fes: 'Triều thiên văn (FES)', observed: 'Mực nước quan trắc' }[k] || k), node('dd', v)); }
    $$('limits').replaceChildren(...meta.limitations.map(t => node('li', t)));
    mapApi.setExtra(meta.points.map(p => ({ lon: p.lon, lat: p.lat, label: p.role === 'OTHER_OFFSHORE_POINT' ? '' : p.point, fill: p.role === 'OTHER_OFFSHORE_POINT' ? '#ffffff' : '#fde68a', stroke: '#0b4f6c', dashed: p.role === 'OTHER_OFFSHORE_POINT' })));
    mapApi.map.getView().fit(mapApi.map.getView().calculateExtent(), { duration: 0 });
    loadedPoints = true;
  }

  function highlight() {
    const p = state.meta.points.find(x => x.point === state.point);
    mapApi.setMarker([p.lon, p.lat]);
    $$('detail').replaceChildren(node('h4', `Điểm GTSM ${p.point}`),
      Object.assign(node('p'), { textContent: `${p.lat.toFixed(3)}° N, ${p.lon.toFixed(3)}° E · ${p.role_note}${p.fes_pair ? ` · đối chiếu ${p.fes_pair}` : ' · không có cặp FES'}` }));
    mapApi.map.getView().animate({ center: mapApi.map.getView().getCenter(), duration: 0 });
  }

  function gapsOf(data) { return (data.gaps || []).map(g => ({ x0: Date.parse(g.from), x1: Date.parse(g.to) + 3600_000 })); }

  async function load() {
    const req = gate.next();
    try {
      if (!loadedPoints) await init(req);
      if (!req.isCurrent()) return;
      highlight();
      setStatus('Đang đọc chuỗi GTSM từ máy chủ…');
      const base = { point: state.point, start: state.start, end: state.end, observed: state.observed };
      const [series, compare, daily] = await Promise.all([
        api.coastalSeries(base, { signal: req.signal }), api.coastalCompare(base, { signal: req.signal }),
        api.coastalDaily({ point: state.point, year: state.year }, { signal: req.signal }),
      ]);
      if (!req.isCurrent()) return;
      render(series, compare, daily);
    } catch (error) {
      if (error.name === 'AbortError' || !req.isCurrent()) return;
      for (const k of ['level', 'surge', 'daily', 'metrics']) $$(k).replaceChildren();
      setStatus(error.status === 503 ? `Dữ liệu chưa sẵn sàng: ${error.message}` : error.message, 'error');
    }
  }

  function render(series, compare, daily) {
    const xs = series.t.map(Date.parse);
    const c = series.counts;
    setStatus(`${c.hours} giờ UTC · mực nước tổng có ${c.twl_present}/${c.hours} giờ · nước dâng ${c.surge_present} · chỉ triều ${c.tide_present} · ${series.gaps.length} khoảng thiếu (không điền)`);
    const chart = seriesForChart(series, { anomaly: state.anomaly, show: state.show });
    drawLines($$('level'), { xs, series: chart, gaps: gapsOf(series), yLabel: state.anomaly ? 'Dị thường mực nước (m, đã trừ trung bình khoảng chọn)' : 'Mực nước (m; mốc khác nhau giữa các chuỗi)', title: `Mực nước tại điểm GTSM ${series.point}` });
    drawLines($$('surge'), { xs, series: [{ name: 'Nước dâng khí tượng (GTSM surge residual)', color: PALETTE.surge, width: 1.6, values: series.storm_surge_residual_m, unit: 'm' }], gaps: gapsOf(series), yLabel: 'Nước dâng (m)', height: 170, title: 'Nước dâng khí tượng GTSM' });
    const dx = daily.items.map(i => Date.parse(`${i.date}T12:00:00Z`));
    $$('dailyNote').textContent = `Năm ${daily.year}: biên độ ngày trung bình ${fmt(daily.summary.mean_tide_range_m)} m · triều cường (20 % cao nhất) ${fmt(daily.summary.spring_top20_mean_m)} m · triều kém (20 % thấp nhất) ${fmt(daily.summary.neap_bottom20_mean_m)} m · tỷ lệ ${daily.summary.spring_over_neap ?? '—'}. ${daily.summary.class_definition}. Bấm vào biểu đồ để đặt khoảng xem 14 ngày.`;
    drawLines($$('daily'), {
      xs: dx, height: 200, yLabel: 'Biên độ ngày (m)', title: `Biên độ ngày của triều năm ${daily.year}`, zeroLine: false,
      xFormat: v => new Date(v).toISOString().slice(0, 10),
      series: [
        { name: 'GTSM chỉ triều (TWL − surge)', color: PALETTE.derived, width: 1.8, values: daily.items.map(i => i.tide_range_m), unit: 'm' },
        { name: 'GTSM mực nước tổng', color: PALETTE.model, values: daily.items.map(i => i.twl_range_m), unit: 'm' },
        ...(daily.summary.mean_daily_range_fes_m === null ? [] : [{ name: 'FES2022b', color: PALETTE.fes, dash: '2 2', values: daily.items.map(i => i.fes_range_m), unit: 'm' }]),
      ],
      onPick: ms => { const s = new Date(ms).toISOString().slice(0, 10); const e = new Date(ms + 13 * 86400_000).toISOString().slice(0, 10); form.start.value = s; form.end.value = e.startsWith(String(state.year)) ? e : `${state.year}-12-31`; state.start = form.start.value; state.end = form.end.value; load(); },
    });
    renderMetrics(compare);
    $$('notes').replaceChildren(...[compare.metrics_basis, 'Mọi mốc thời gian là UTC; không chuỗi nào bị dịch.', series.datum_note,
      series.observed_clock ? `Quan trắc Hull: ${series.observed_clock}. ${series.observed_station_note}.` : null].filter(Boolean).map(t => node('li', t)));
  }

  function renderMetrics(c) {
    const head = ['Chuỗi', 'Số giờ', 'r (lag 0)', 'RMSE dị thường (m)', 'MAE dị thường (m)', 'Tỷ lệ độ lệch chuẩn', 'Chênh trung bình, KHÔNG áp dụng (m)', 'M2', 'S2', 'K1', 'O1'];
    const table = node('table', undefined, 'hydro-table');
    const tr = node('tr'); head.forEach(h => tr.append(node('th', h))); table.append(node('thead')); table.firstChild.append(tr);
    const body = node('tbody');
    for (const r of c.rows) {
      const row = node('tr');
      const amps = r.harmonic_amplitude_m || {};
      [r.series, r.n_hours, r.r_lag0, r.rmse_demeaned_m, r.mae_demeaned_m, r.std_ratio_vs_reference, r.mean_offset_m_NOT_APPLIED, amps.M2, amps.S2, amps.K1, amps.O1]
        .forEach((v, i) => row.append(node('td', i === 0 ? v : v === undefined || v === null ? (i >= 7 ? 'cần ≥ 30 ngày' : '—') : (i === 1 ? String(v) : nf(3).format(v)), i ? 'num' : '')));
      body.append(row);
    }
    table.append(body);
    $$('metrics').replaceChildren(table, node('p', `Chuỗi tham chiếu: ${c.reference}. Biên độ điều hòa là trong cả khoảng chọn (hiển thị khi từ 30 ngày). Khoảng cách điểm tới Vũng Tàu: ${c.observed_distance_km ?? '—'} km.`, 'subtle'));
  }

  form.addEventListener('submit', e => {
    e.preventDefault();
    state.point = form.point.value; state.year = Number(form.year.value); state.start = form.start.value; state.end = form.end.value; state.observed = form.observed.value;
    load();
  });
  form.year.addEventListener('change', () => {
    state.year = Number(form.year.value);
    form.start.value = `${state.year}-06-01`; form.end.value = `${state.year}-06-14`;
    state.start = form.start.value; state.end = form.end.value; load();
  });
  form.point.addEventListener('change', () => { state.point = form.point.value; load(); });
  form.observed.addEventListener('change', () => { state.observed = form.observed.value; load(); });
  checks.addEventListener('change', () => {
    for (const k of ['twl', 'tide', 'fes', 'obs']) state.show[k] = checks.querySelector(`[name=${k}]`).checked;
    state.anomaly = checks.querySelector('[name=anomaly]').checked;
    load();
  });
  return { load, resize: () => mapApi.resize(), destroy: () => mapApi.destroy(), get state() { return state; } };
}
