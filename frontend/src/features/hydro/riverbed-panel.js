import { createRequestGate } from '../../api.js';
import { node } from '../../shared/ui.js';
import { hydroAPI, downloadPrivate, hydroQuery } from './hydro-api.js';
import { getCurrentRole } from '../../auth/auth-service.js';
import { createHydroMap } from './hydro-map.js';
import { binAtChainage, describeBin, drawProfile, FLAG_LABEL } from './riverbed-chart.js';

const ROUTE_LABEL = { CUA_TIEU: 'Cửa Tiểu – Mỹ Tho – Mỹ Thuận', CUA_DAI: 'Cửa Đại – Mỹ Tho – Mỹ Thuận' };

export function createRiverbedPanel(host, api = hydroAPI) {
  const gate = createRequestGate();
  const state = { route: 'CUA_TIEU', source: 'hull', from: '', to: '', profile: null, selectedKm: null, routes: null };
  host.replaceChildren();
  host.innerHTML = `
    <div class="hydro-grid">
      <div class="hydro-main">
        <form class="hydro-controls" aria-label="Chọn tuyến, nguồn và khoảng cách dọc sông">
          <label>Tuyến<select name="route"><option value="CUA_TIEU">Cửa Tiểu</option><option value="CUA_DAI">Cửa Đại</option></select></label>
          <fieldset class="hydro-radio"><legend>Nguồn cao trình đáy</legend>
            <label><input type="radio" name="source" value="hull" checked> Hull 2018 <small>(Hòn Dấu MSL)</small></label>
            <label><input type="radio" name="source" value="pangaea"> PANGAEA 2018 <small>(EGM2008)</small></label>
          </fieldset>
          <label>Từ khoảng cách (km)<input name="from" type="number" min="0" max="400" step="1" inputmode="decimal"></label>
          <label>Đến khoảng cách (km)<input name="to" type="number" min="0" max="400" step="1" inputmode="decimal"></label>
          <button type="submit">Áp dụng</button>
          <button type="button" data-action="reset" class="secondary">Toàn tuyến</button>
        </form>
        <p class="hydro-status" role="status" data-slot="status">Đang tải…</p>
        <div class="hydro-sourcebar" data-slot="sourcebar"></div>
        <div class="hydro-chart-wrap" data-slot="chart"></div>
        <ul class="hydro-legend" aria-label="Chú giải">
          <li><i class="sw ok"></i>Hộp: phân vị 5–95 %, vạch ngang: trung vị, vạch mảnh: giá trị thấp nhất</li>
          <li><i class="sw ambiguous"></i>Nguy cơ gắn nhầm nhánh</li>
          <li><i class="sw sparse"></i>Mật độ thấp hoặc liên kết xa</li>
          <li><i class="sw nodata"></i>Khoảng trống dữ liệu</li>
        </ul>
        <div class="hydro-actions"><button type="button" data-action="export" class="text-button" hidden>Tải CSV khoảng đang xem ↓</button><span class="subtle" data-slot="exportStatus" role="status"></span></div>
        <ul class="hydro-warnings" data-slot="warnings"></ul>
      </div>
      <aside class="hydro-side">
        <div class="hydro-map" data-slot="map" role="application" aria-label="Bản đồ tuyến sông và các đoạn khảo sát"></div>
        <div class="hydro-detail" data-slot="detail" aria-live="polite"><p class="subtle">Chọn một đoạn khảo sát trên biểu đồ hoặc một chấm trên bản đồ để xem tọa độ, nguồn, năm khảo sát, đơn vị và datum.</p></div>
        <details class="hydro-note"><summary>Giới hạn khoa học</summary>
          <ul><li>Đây là thống kê cao trình đáy <b>dọc tuyến</b> theo đoạn khảo sát 1 km, không phải mặt cắt ngang.</li>
          <li>Chưa tính độ sâu thực tế, diện tích mặt cắt ướt hay vận tốc.</li>
          <li>Hull (Hòn Dấu MSL) và PANGAEA (EGM2008) không được ghép; chênh lệch trung vị −0,96 m chỉ là chẩn đoán, không phải phép chuyển datum.</li>
          <li>Hull / Vasilopoulos 2018: CC BY-NC-SA 4.0 (phi thương mại, ghi nguồn, chia sẻ tương tự). PANGAEA 909665: CC BY 4.0. Tải tệp dành cho tài khoản nhân viên.</li></ul></details>
      </aside>
    </div>`;
  const $$ = name => host.querySelector(`[data-slot="${name}"]`);
  const form = host.querySelector('form');
  const mapApi = createHydroMap($$('map'), { onPick: km => select(km) });
  let routeContextLoaded = false;

  function setStatus(text, kind = '') { const s = $$('status'); s.textContent = text; s.className = `hydro-status ${kind}`; }

  async function loadRouteContext(req) {
    if (routeContextLoaded) return;
    const features = await Promise.all(['CUA_TIEU', 'CUA_DAI'].map(route => api.routeSegment({ route }, { signal: req.signal })));
    if (!req.isCurrent()) return;
    mapApi.setRouteContext(features);
    routeContextLoaded = true;
  }

  async function load() {
    const req = gate.next();
    setStatus('Đang đọc cao trình đáy từ máy chủ…');
    state.selectedKm = null;
    $$('detail').innerHTML = '<p class="subtle">Chọn một đoạn khảo sát trên biểu đồ hoặc một chấm trên bản đồ.</p>';
    mapApi.setMarker(null);
    try {
      const params = { route: state.route, source: state.source, from_km: state.from, to_km: state.to };
      const [profile, segment] = await Promise.all([
        api.riverbedProfile(params, { signal: req.signal }),
        // PANGAEA reaches past the route end (Mỹ Thuận), so its bins fit the map instead of a route segment
        state.source === 'pangaea' ? Promise.resolve(null) : api.routeSegment({ route: state.route, from_km: state.from, to_km: state.to }, { signal: req.signal }),
        loadRouteContext(req).catch(() => {}),
      ]);
      if (!req.isCurrent()) return;
      state.profile = profile;
      render(profile);
      mapApi.setSegment(segment);
      mapApi.setBins(profile.bins, { fit: !segment });
    } catch (error) {
      if (error.name === 'AbortError' || !req.isCurrent()) return;
      state.profile = null;
      $$('chart').replaceChildren();
      $$('warnings').replaceChildren();
      $$('sourcebar').replaceChildren();
      setStatus(error.status === 503 ? `Dữ liệu chưa sẵn sàng: ${error.message}` : error.message, 'error');
    }
  }

  function render(profile) {
    const src = profile.source;
    $$('sourcebar').replaceChildren(...[
      ['Nguồn', src.label], ['Khảo sát', `${src.survey} (${src.survey_year})`], ['Đơn vị · datum', `${src.unit} · ${src.datum}`],
      ['Giấy phép', src.license], ['Truy cập', src.access],
    ].map(([k, v]) => { const d = node('div'); d.append(node('b', k + ': '), node('span', v)); return d; }));
    if (profile.status === 'NOT_AVAILABLE' || profile.status === 'NO_DATA_IN_RANGE') {
      $$('chart').replaceChildren(node('p', profile.reason || 'Không có số liệu khảo sát trong khoảng cách đã chọn. Không có giá trị nào được suy ra hoặc nội suy.', 'hydro-empty'));
      setStatus(profile.reason || 'Không có dữ liệu trong khoảng chọn.', 'warn');
    } else {
      const s = profile.summary;
      setStatus(`${s.n_bins_with_data}/${s.n_bins} đoạn có dữ liệu · ${new Intl.NumberFormat('vi-VN').format(s.points_total)} điểm (hoặc ô) · ${s.bins_branch_ambiguity_risk.length} đoạn có nguy cơ gắn nhầm nhánh · ${s.bins_low_density.length} đoạn mật độ thấp · ${profile.gaps.length} khoảng trống`);
      drawProfile($$('chart'), profile, { onSelect: select, selectedKm: state.selectedKm });
    }
    $$('warnings').replaceChildren(...profile.warnings.map(w => node('li', w)),
      ...profile.gaps.slice(0, 6).map(g => node('li', `Khoảng trống dữ liệu: ${g.from_km.toFixed(1)} – ${g.to_km.toFixed(1)} km (không nội suy).`)));
  }

  async function select(km) {
    if (!state.profile) return;
    state.selectedKm = km;
    const req = gate.next();
    const bin = binAtChainage(state.profile.bins, km);
    const src = state.profile.source;
    drawProfile($$('chart'), state.profile, { onSelect: select, selectedKm: km });
    const detail = $$('detail');
    detail.replaceChildren();
    if (!bin) { detail.append(node('p', 'Vị trí này không có đoạn khảo sát trong khoảng đang xem.', 'subtle')); return; }
    const info = describeBin(bin, src);
    const dl = node('dl');
    for (const [k, v] of info.rows) { dl.append(node('dt', k), node('dd', v)); }
    detail.append(node('h4', `Đoạn ${bin.chainage_from_km}–${bin.chainage_to_km} km`), dl);
    if (info.flags.length) { const ul = node('ul', undefined, 'hydro-flags'); info.flags.forEach(t => ul.append(node('li', t))); detail.append(ul); }
    mapApi.setMarker(bin.lon_lat);
    mapApi.map.getView().animate({ center: mapApi.map.getView().getCenter(), duration: 0 });
    try {
      if (state.source === 'hull') {
        const pt = await api.riverbedPoint({ route: state.route, chainage_km: km, source: 'hull' }, { signal: req.signal });
        if (req.isCurrent()) mapApi.setMarker(pt.route_lon_lat);
      }
    } catch { /* the marker from the bin stays */ }
  }

  form.addEventListener('submit', event => {
    event.preventDefault();
    const data = new FormData(form);
    state.route = data.get('route'); state.source = data.get('source'); state.from = data.get('from'); state.to = data.get('to');
    load();
  });
  form.route.addEventListener('change', () => { state.route = form.route.value; load(); });
  form.querySelectorAll('input[name="source"]').forEach(r => r.addEventListener('change', () => { state.source = r.value; load(); }));
  host.querySelector('[data-action="reset"]').addEventListener('click', () => { form.from.value = ''; form.to.value = ''; state.from = ''; state.to = ''; load(); });
  if (getCurrentRole() === 'PUBLIC') host.querySelector('[data-action="export"]').hidden = true;     // the server refuses it too
  host.querySelector('[data-action="export"]').addEventListener('click', async () => {
    const out = $$('exportStatus');
    out.textContent = 'Đang tạo tệp…';
    try {
      await downloadPrivate(`/hydro/riverbed/export.csv${hydroQuery({ route: state.route, source: state.source, from_km: state.from, to_km: state.to })}`, `riverbed_${state.route}_${state.source}.csv`);
      out.textContent = 'Đã tải. Tệp là dữ liệu nghiên cứu riêng tư; không đăng công khai.';
    } catch (error) { out.textContent = error.message; }
  });
  return { load, resize: () => mapApi.resize(), destroy: () => mapApi.destroy(), get state() { return state; } };
}
