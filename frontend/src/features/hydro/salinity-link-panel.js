import { createRequestGate } from '../../api.js';
import { node } from '../../shared/ui.js';
import { stationName, term } from '../../shared/vocab.js';
import { hydroAPI } from './hydro-api.js';
import { createHydroMap } from './hydro-map.js';
import { drawProfile } from './riverbed-chart.js';

const nf = (d = 1) => new Intl.NumberFormat('vi-VN', { maximumFractionDigits: d, minimumFractionDigits: d });
// [key, short label, kind]; kind drives badge colour and is always accompanied by text
const LAYERS = [
  ['ec_observed', 'EC trong ngày', 'observed'], ['anchors', 'Điểm neo', 'observed'], ['support_domain', 'Miền nội suy', 'derived'],
  ['bed_2018', 'Cao trình đáy 2018', 'research'], ['tide', 'Triều', 'model'], ['upstream_discharge', 'Lưu lượng Tân Châu', 'observed'],
];
const KIND_TEXT = { observed: 'Quan trắc', derived: 'Nội suy tuyến tính', research: 'Khảo sát 2018', model: 'Mô hình' };

/** Short value shown on a layer chip; "—" when the layer has no data. */
export function chipValue(key, layer) {
  if (layer.status !== 'OK') return 'Không có dữ liệu';
  const f = (v, d = 1) => (v === null || v === undefined ? '—' : nf(d).format(v));
  switch (key) {
    case 'ec_observed': return `${layer.n_stations_observed} trạm`;
    case 'anchors': return `${layer.n_anchors} neo`;
    case 'support_domain': return `${f(layer.domain_km[0])}–${f(layer.domain_km[1])} km`;
    case 'bed_2018': return `${f(layer.z_median_min, 1)} đến ${f(layer.z_median_max, 1)} m`;
    case 'tide': return `${f(layer.tide_range_m, 2)} m · ${layer.spring_neap_class.replace(/ \(.*/, '').replace('TRIEU_CUONG', 'triều cường').replace('TRIEU_KEM', 'triều kém').replace('TRUNG_GIAN', 'trung gian')}`;
    case 'upstream_discharge': return `${f(layer.mean_m3s, 0)} m³/s`;
    default: return '';
  }
}

/** Detail rows of one layer. Pure; a layer without data yields no rows (the reason is shown instead). */
export function layerRows(key, layer) {
  if (layer.status !== 'OK') return [];
  const f = (v, d = 1) => (v === null || v === undefined ? '—' : nf(d).format(v));
  switch (key) {
    case 'ec_observed': return [['Số trạm có số liệu', String(layer.n_stations_observed)], ['Kiểu số liệu', `${term(layer.observation_type)} · ${term(layer.label_rule)}`], ['Đơn vị', `${layer.unit} (EC; không phải độ mặn đo trực tiếp)`]];
    case 'anchors': return [['Chính sách neo', term(layer.policy)], ['Số neo', String(layer.n_anchors)], ['Khoảng cách giữa các neo (km)', layer.anchor_spacing_km.map(x => f(x)).join(' · ') || '—'], ['Giới hạn khoảng cách', `${layer.max_anchor_spacing_km} km (giới hạn kỹ thuật, chưa hiệu chuẩn)`]];
    case 'support_domain': return [['Miền theo khoảng cách dọc sông (km)', layer.domain_km.map(x => f(x)).join(' – ')], ['Phương pháp', `${term(layer.method)} · ${term(layer.method_status)}`], ['Số đoạn theo trạng thái', Object.entries(layer.segments_by_status).map(([k, v]) => `${term(k)}: ${v}`).join(' · ')]];
    case 'bed_2018': return [['Khoảng khảo sát (km)', layer.range_km.map(x => f(x)).join(' – ')], ['Số đoạn khảo sát 1 km', String(layer.n_bins)], ['Trung vị từ – đến (m)', `${f(layer.z_median_min, 2)} – ${f(layer.z_median_max, 2)}`], ['Thấp nhất (m)', f(layer.z_min_overall, 2)], ['Datum', layer.datum],
      ['Đoạn có nguy cơ gắn nhầm nhánh', layer.bins_branch_ambiguity_risk.length ? layer.bins_branch_ambiguity_risk.join(', ') : 'không'], ['Phạm vi', layer.bounded_by_support_domain ? 'trong miền nội suy' : 'toàn tuyến (không có miền nội suy)']];
    case 'tide': return [['Nguồn', layer.source], ['Biên độ ngày của triều (m)', f(layer.tide_range_m, 2)], ['Loại', layer.spring_neap_class], ['Trung bình triều cường / kém của năm (m)', `${f(layer.year_spring_mean_m, 2)} / ${f(layer.year_neap_mean_m, 2)}`],
      ['Nước dâng trung bình (m)', f(layer.surge_mean_m, 3)], ['Mốc thời gian', layer.time_basis], ['Điểm', `${layer.point}: ${layer.point_note}`]];
    case 'upstream_discharge': return [['Trạm', layer.station], ['Trung bình ngày (m³/s)', f(layer.mean_m3s, 0)], ['Nhỏ nhất – lớn nhất giờ (m³/s)', `${f(layer.min_m3s, 0)} – ${f(layer.max_m3s, 0)}`], ['Số giờ âm', `${layer.negative_hours}/${layer.hours} (không diễn giải là dòng ngược)`]];
    default: return [];
  }
}

export function createSalinityLinkPanel(host, api = hydroAPI) {
  const gate = createRequestGate();
  const state = { route: 'CUA_TIEU', policy: 'RESEARCH', date: '', dates: null, result: null, active: 'ec_observed', selectedKm: null, profile: null };
  host.innerHTML = `
    <div class="hl">
      <div class="hl-bar">
        <div class="seg" role="radiogroup" aria-label="Tuyến sông"><button type="button" role="radio" data-route="CUA_TIEU" aria-checked="true">Cửa Tiểu</button><button type="button" role="radio" data-route="CUA_DAI" aria-checked="false">Cửa Đại</button></div>
        <div class="datenav"><button type="button" data-step="-1" aria-label="Ngày trước đó có số liệu">‹</button><label class="visually-hidden" for="hlDate">Ngày xem</label><input id="hlDate" type="date" required><button type="button" data-step="1" aria-label="Ngày kế tiếp có số liệu">›</button></div>
        <label class="inline">Gợi ý<select data-slot="quick"><option value="">Chọn ngày…</option></select></label>
        <label class="inline">Neo<select data-slot="policy"><option value="RESEARCH">Gồm neo tọa độ gần đúng</option><option value="STRICT">Chỉ neo đã xác minh</option></select></label>
        <span class="hl-count" role="status" data-slot="status">Đang tải…</span>
      </div>
      <div class="hl-strip" role="tablist" aria-label="Các lớp dữ liệu của ngày" data-slot="strip"></div>
      <div class="hl-main">
        <div class="hl-map" data-slot="map" role="application" aria-label="Bản đồ tuyến sông, điểm neo và miền nội suy"></div>
        <aside class="hl-side" aria-live="polite" data-slot="detail"></aside>
      </div>
      <section class="hl-profile">
        <h3>Cao trình đáy 2018 dọc tuyến, trong miền nội suy của ngày <small data-slot="profileNote"></small></h3>
        <div class="hydro-chart-wrap" data-slot="bed"></div>
      </section>
      <details class="hl-limits"><summary>Giới hạn khoa học của màn hình này</summary><ul data-slot="limits"></ul></details>
    </div>`;
  const $$ = name => host.querySelector(`[data-slot="${name}"]`);
  const mapApi = createHydroMap($$('map'), { onPick: km => select(km) });
  const dateInput = host.querySelector('#hlDate');
  let contextLoaded = false;
  const setStatus = (t, kind = '') => { const s = $$('status'); s.textContent = t; s.className = `hl-count ${kind}`; };

  async function loadDates(req) {
    state.dates = await api.linkDates({ policy: state.policy }, { signal: req.signal });
    const quick = $$('quick');
    quick.replaceChildren(Object.assign(node('option', 'Chọn ngày…'), { value: '' }));
    const best = [...state.dates.items].sort((a, b) => b.anchors - a.anchors || b.stations_observed - a.stations_observed)[0];
    const picks = [];
    if (best) picks.push([`Nhiều neo nhất · ${best.date}`, best.date]);
    picks.push(['Có thủy văn, không có độ mặn · 10/06/2018', '2018-06-10'], ['Có triều mô hình · 01/03/2024', '2024-03-01']);
    for (const [t, v] of picks) quick.append(Object.assign(node('option', t), { value: v }));
    if (!state.date) { state.date = best ? best.date : '2026-01-15'; dateInput.value = state.date; }
  }

  function step(delta) {
    const days = (state.dates?.items || []).map(i => i.date).sort();
    let next;
    if (days.length) { next = delta > 0 ? days.find(d => d > state.date) : [...days].reverse().find(d => d < state.date); }
    if (!next) { const t = new Date(`${state.date}T00:00:00Z`); t.setUTCDate(t.getUTCDate() + delta); next = t.toISOString().slice(0, 10); }
    state.date = next; dateInput.value = next; load();
  }

  async function load() {
    const req = gate.next();
    try {
      if (!state.dates) await loadDates(req);
      if (!req.isCurrent()) return;
      setStatus('Đang tổng hợp…');
      const r = await api.linkDay({ date: state.date, route: state.route, policy: state.policy }, { signal: req.signal });
      if (!req.isCurrent()) return;
      state.result = r; state.selectedKm = null;
      if (!contextLoaded) {
        const feats = await Promise.all(['CUA_TIEU', 'CUA_DAI'].map(route => api.routeSegment({ route }, { signal: req.signal })));
        mapApi.setRouteContext(feats); contextLoaded = true;
      }
      await render(r, req);
    } catch (error) {
      if (error.name === 'AbortError' || !req.isCurrent()) return;
      $$('strip').replaceChildren();
      $$('detail').replaceChildren(node('p', error.status === 503 ? `Dữ liệu chưa sẵn sàng: ${error.message}` : error.message, 'state-line error'));
      setStatus('Không tải được', 'error');
    }
  }

  function renderStrip(r) {
    $$('strip').replaceChildren(...LAYERS.map(([key, label, kind]) => {
      const layer = r.layers[key], ok = layer.status === 'OK';
      const b = node('button', undefined, `chip ${ok ? kind : 'none'}${state.active === key ? ' active' : ''}`);
      b.type = 'button'; b.setAttribute('role', 'tab'); b.setAttribute('aria-selected', String(state.active === key));
      b.title = ok ? KIND_TEXT[kind] : layer.reason;
      b.append(node('span', label, 'chip-l'), node('span', chipValue(key, layer), 'chip-v'));
      b.addEventListener('click', () => { state.active = key; renderStrip(r); renderDetail(r); });
      return b;
    }));
  }

  function renderDetail(r) {
    const key = state.active, layer = r.layers[key], [, label, kind] = LAYERS.find(l => l[0] === key);
    const box = $$('detail');
    const head = node('div', undefined, 'hl-head'); head.append(node('h3', label), node('span', layer.status === 'OK' ? KIND_TEXT[kind] : 'Không có dữ liệu', `badge-st ${layer.status === 'OK' ? kind : 'none'}`));
    box.replaceChildren(head);
    if (layer.status !== 'OK') { box.append(node('p', layer.reason, 'state-line')); return; }
    if (key === 'anchors') {
      const t = node('table', undefined, 'hydro-table');
      t.innerHTML = '<thead><tr><th>Trạm</th><th>Khoảng cách (km)</th><th>EC (mS/m)</th><th>Tọa độ</th></tr></thead>';
      const b = node('tbody');
      for (const a of layer.anchors) { const tr = node('tr'); [stationName(a.station), nf(1).format(a.chainage_km), a.ec_mS_m == null ? '—' : nf(0).format(a.ec_mS_m), a.coordinate_quality === 'VERIFIED' ? 'Đã xác minh' : 'Gần đúng'].forEach((v, i) => tr.append(node('td', v, i === 1 || i === 2 ? 'num' : ''))); b.append(tr); }
      t.append(b); box.append(t);
    }
    if (key === 'ec_observed') {
      const t = node('table', undefined, 'hydro-table');
      t.innerHTML = '<thead><tr><th>Trạm</th><th>EC (mS/m)</th><th>Giờ</th></tr></thead>';
      const b = node('tbody');
      for (const s of layer.stations) { const tr = node('tr'); [stationName(s.station), s.ec_mS_m == null ? '—' : nf(0).format(s.ec_mS_m), s.observation_time_local || '—'].forEach((v, i) => tr.append(node('td', v, i === 1 ? 'num' : ''))); b.append(tr); }
      t.append(b); const w = node('div', undefined, 'table-wrap tall'); w.append(t); box.append(w);
    } else {
      const dl = node('dl'); for (const [k, v] of layerRows(key, layer)) dl.append(node('dt', k), node('dd', v)); box.append(dl);
    }
    if (layer.value_withheld) box.append(node('p', layer.reason, 'subtle'));
    if (layer.note) box.append(node('p', layer.note, 'subtle'));
  }

  async function render(r, req) {
    const c = r.concurrency;
    setStatus(`${c.layers_with_data}/${c.layers_total} lớp có dữ liệu`);
    renderStrip(r); renderDetail(r);
    $$('limits').replaceChildren(...r.limitations.map(t => node('li', t)));
    const anchors = r.layers.anchors.status === 'OK' ? r.layers.anchors.anchors : [];
    const dom = r.layers.support_domain.domain_km;
    mapApi.setExtra(anchors.map(a => ({ lon: a.lon_lat?.[0], lat: a.lon_lat?.[1], label: a.ec_mS_m == null ? stationName(a.station) : `${stationName(a.station)} ${nf(0).format(a.ec_mS_m)}`, fill: '#fde68a', stroke: '#b91c1c', dashed: a.coordinate_quality !== 'VERIFIED' })).filter(x => Number.isFinite(x.lon)));
    $$('profileNote').textContent = dom ? `(${nf(1).format(dom[0])}–${nf(1).format(dom[1])} km)` : '(không có miền nội suy: hiển thị toàn tuyến)';
    try {
      const seg = await api.routeSegment({ route: r.route, from_km: dom ? dom[0] : '', to_km: dom ? dom[1] : '' }, { signal: req.signal });
      if (!req.isCurrent()) return;
      mapApi.setSegment(seg);
      const prof = await api.riverbedProfile({ route: r.route, source: 'hull', from_km: dom ? dom[0] : '', to_km: dom ? dom[1] : '' }, { signal: req.signal });
      if (!req.isCurrent()) return;
      state.profile = prof; mapApi.setBins(prof.bins);
      redrawProfile(anchors);
    } catch (error) {
      if (error.name === 'AbortError') return;
      $$('bed').replaceChildren(node('p', error.status === 503 ? `Dữ liệu chưa sẵn sàng: ${error.message}` : error.message, 'state-line error'));
    }
  }

  function redrawProfile(anchors) {
    if (!state.profile) return;
    drawProfile($$('bed'), state.profile, { selectedKm: state.selectedKm, onSelect: select, markers: (anchors || state.result?.layers.anchors.anchors || []).map((a, i) => ({ km: a.chainage_km, label: a.ec_mS_m == null ? stationName(a.station) : `${stationName(a.station)} · ${nf(0).format(a.ec_mS_m)} mS/m`, row: i % 3 })) });
  }

  function select(km) {
    state.selectedKm = km;
    const bin = state.profile?.bins.find(b => b.chainage_from_km <= km && km < b.chainage_to_km);
    mapApi.setMarker(bin?.lon_lat || null);
    redrawProfile();
  }

  host.querySelector('.seg').addEventListener('click', e => {
    const b = e.target.closest('[data-route]'); if (!b) return;
    state.route = b.dataset.route;
    host.querySelectorAll('[data-route]').forEach(x => x.setAttribute('aria-checked', String(x === b)));
    load();
  });
  dateInput.addEventListener('change', () => { if (dateInput.value) { state.date = dateInput.value; load(); } });
  host.querySelectorAll('[data-step]').forEach(b => b.addEventListener('click', () => step(Number(b.dataset.step))));
  $$('quick').addEventListener('change', e => { if (e.target.value) { state.date = e.target.value; dateInput.value = state.date; e.target.value = ''; load(); } });
  $$('policy').addEventListener('change', e => { state.policy = e.target.value; state.dates = null; load(); });
  return { load, resize: () => mapApi.resize(), destroy: () => mapApi.destroy(), get state() { return state; } };
}
