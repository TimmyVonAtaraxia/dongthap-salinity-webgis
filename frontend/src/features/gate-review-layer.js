// Irrigation structures in three verification groups. Colour follows reviewed decisions only, never a research score.
import Feature from 'ol/Feature.js';
import Point from 'ol/geom/Point.js';
import VectorLayer from 'ol/layer/Vector.js';
import VectorSource from 'ol/source/Vector.js';
import { Fill, RegularShape, Stroke, Style } from 'ol/style.js';
import { fromLonLat } from 'ol/proj.js';
import { requestJSON, sharedJSON } from '../api.js';
import { node } from '../shared/ui.js';
import { bulletinSummary } from '../shared/gate-bulletin-view.js';

export const GROUPS = { VERIFIED: ['Đã xác minh', '#15803d'], REVIEW: ['Chờ xác minh / chờ duyệt', '#d97706'], REJECTED: ['Sai lệch hoặc bị bác bỏ', '#b91c1c'] };
const plain = value => String(value || '').normalize('NFD').replace(/[̀-ͯ]/g, '').replace(/đ/gi, 'd').toLowerCase();

const km = (a, b) => {
  const rad = v => v * Math.PI / 180;
  const s = Math.sin(rad(b.lat - a.lat) / 2) ** 2 + Math.cos(rad(a.lat)) * Math.cos(rad(b.lat)) * Math.sin(rad(b.lon - a.lon) / 2) ** 2;
  return 6371 * 2 * Math.asin(Math.sqrt(s));
};

/** Nearest research stations in a straight line; proximity is not a hydraulic connection. Pure. */
export function nearbyStations(gate, stations, limit = 3, within = 15) {
  if (gate.lat == null || gate.placeholder) return [];
  return stations.filter(s => s.location).map(s => ({ station: s, km: km(gate, s.location) }))
    .filter(x => x.km <= within).sort((a, b) => a.km - b.km).slice(0, limit);
}

/** Records of the selected groups and text. A rejected or placeholder point appears only in reconciliation mode. Pure. */
export function filterGates(gates, { group = '', text = '', river = '', reconcile = false } = {}) {
  return gates.filter(g => (!group || g.group === group)
    && (!river || riverLabel(g) === river)
    && (!text || plain(`${g.name} ${g.gate_id} ${g.locality}`).includes(plain(text)))
    && (reconcile || g.group !== 'REJECTED'));
}

export function riverLabel(gate) {
  const stated = /^Gần (.+?) theo GRIT/.exec(gate.river || '')?.[1];
  return stated || gate.members_detail?.['Vùng dự án']?.value || '';
}

export const mappableGates = (gates, filters) => filterGates(gates, filters).filter(g => g.lat != null && (filters?.reconcile || g.show_by_default));

export function createGateReviewLayer(map, host) {
  const source = new VectorSource();
  const layer = new VectorLayer({ source, zIndex: 27 });
  map.addLayer(layer);
  const styles = new Map();
  const style = group => {
    if (!styles.has(group)) styles.set(group, new Style({ image: new RegularShape({ points: 4, angle: Math.PI / 4, radius: 7,
      fill: new Fill({ color: GROUPS[group][1] }), stroke: new Stroke({ color: '#fff', width: 1.5 }) }) }));
    return styles.get(group);
  };
  const doc = host?.ownerDocument;
  let data = null, loading = null;
  const panel = doc ? node('aside', undefined, 'research-panel gate-review-panel') : null;
  const controls = {};

  function build() {
    if (!panel) return;
    panel.hidden = true; panel.setAttribute('aria-label', 'Công trình thủy lợi');
    const close = node('button', 'Đóng'); close.type = 'button'; close.addEventListener('click', () => { panel.hidden = true; });
    controls.count = node('p', '', 'research-count');
    controls.group = node('select'); controls.group.setAttribute('aria-label', 'Nhóm xác minh');
    for (const [value, label] of [['', 'Mọi nhóm'], ...Object.entries(GROUPS).map(([key, [text]]) => [key, text])]) { const o = node('option', label); o.value = value; controls.group.append(o); }
    controls.text = node('input'); controls.text.type = 'search'; controls.text.placeholder = 'Tên, mã, địa bàn';
    controls.text.setAttribute('aria-label', 'Tìm công trình');
    controls.river = node('select'); controls.river.setAttribute('aria-label', 'Sông gần nhất hoặc vùng dự án');
    controls.reconcile = node('input'); controls.reconcile.type = 'checkbox';
    const reconcileLabel = node('label'); reconcileLabel.append(controls.reconcile, doc.createTextNode(' Chế độ đối soát: hiện cả tọa độ giữ chỗ / bị bác bỏ (không phải vị trí chính thức)'));
    controls.list = node('ul', undefined, 'research-list');
    controls.detail = node('div', undefined, 'research-detail');
    for (const control of [controls.group, controls.river, controls.text, controls.reconcile]) control.addEventListener('input', render);
    panel.append(node('h3', 'Công trình thủy lợi'), close, controls.count, controls.group, controls.river, controls.text, reconcileLabel, controls.detail, controls.list);
    host.append(panel);
  }

  async function load() {
    if (data) return data;
    loading ||= sharedJSON('/gate-review').then(value => {
      data = value;
      if (controls.river) {
        const names = [...new Set(value.gates.map(riverLabel).filter(Boolean))].sort((a, b) => a.localeCompare(b, 'vi'));
        controls.river.replaceChildren(...['', ...names].map(name => { const o = node('option', name || 'Mọi sông / vùng dự án'); o.value = name; return o; }));
      }
      render(); return value;
    })
      .catch(error => { loading = null; if (controls.count) controls.count.textContent = `Chưa đọc được danh mục công trình: ${error.message}`; return null; });
    return loading;
  }

  function filters() {
    return { group: controls.group?.value || '', river: controls.river?.value || '', text: controls.text?.value || '', reconcile: Boolean(controls.reconcile?.checked) };
  }

  function render() {
    if (!data) return;
    const current = filters();
    source.clear();
    for (const gate of mappableGates(data.gates, current)) {
      const feature = new Feature({ geometry: new Point(fromLonLat([gate.lon, gate.lat])), reviewGate: gate });
      feature.setStyle(style(gate.placeholder && current.reconcile ? 'REJECTED' : gate.group));
      source.addFeature(feature);
    }
    if (!controls.count) return;
    const c = data.counts;
    controls.count.textContent = `${data.total} hồ sơ ứng viên (chưa phải số cống đã xác minh) · xanh ${c.VERIFIED} · vàng ${c.REVIEW} · đỏ ${c.REJECTED} · ${data.with_coordinate} có tọa độ · ${data.without_coordinate} chưa có · ${data.position_withheld || 0} chưa công bố vị trí · ${data.placeholder} tọa độ giữ chỗ. Màu chỉ đổi khi owner duyệt.`;
    const matched = filterGates(data.gates, current).sort((a, b) => (a.lat == null) - (b.lat == null) || a.name.localeCompare(b.name, 'vi'));
    controls.list.replaceChildren(...matched.slice(0, 200).map(gate => {
      const button = node('button', `${gate.name} · ${gate.locality || 'chưa rõ địa bàn'}${gate.lat == null ? ' · chưa có tọa độ' : ''}`); button.type = 'button';
      button.addEventListener('click', () => show(gate, true));
      const item = node('li'); item.append(button); return item;
    }), ...(matched.length > 200 ? [node('li', `Còn ${matched.length - 200} hồ sơ; thu hẹp bằng ô tìm.`)] : []));
  }

  function show(gate, move = false) {
    if (!panel) return;
    panel.hidden = false;
    if (move && gate.lat != null && gate.show_by_default) map.getView().animate({ center: fromLonLat([gate.lon, gate.lat]), zoom: Math.max(12, map.getView().getZoom()), duration: 400 });
    const add = node('button', 'Bổ sung hồ sơ cống'); add.type = 'button';
    add.addEventListener('click', () => { location.hash = 'gates'; window.dispatchEvent(new CustomEvent('workspace:gate-submit', { detail: { gate } })); });
    const link = gate.source ? node('a', 'Nguồn đã dùng ↗') : null;
    if (link) { link.href = gate.source; link.target = '_blank'; link.rel = 'noopener'; }
    controls.detail.replaceChildren(node('h4', gate.name),
      ...(gate.name_source ? [node('p', `Tên ghi trong nguồn: ${gate.name_source}`, 'research-small')] : []),
      node('p', GROUPS[gate.group][0]),
      node('p', `Địa bàn: ${gate.locality || 'chưa rõ'}`),
      node('p', gate.lat == null ? 'Chưa có tọa độ; không tạo vị trí giả.' : gate.placeholder ? 'Tọa độ đang lưu là giữ chỗ, không phải vị trí công trình.'
        : `Tọa độ ${gate.lat.toFixed(5)}, ${gate.lon.toFixed(5)}${gate.has_conflict ? ' · đang mâu thuẫn giữa các nguồn' : ''}`),
      node('p', gate.evidence, 'research-small'),
      node('p', 'Còn thiếu để xét vận hành: số đo EC và mực nước hai phía, trạng thái cơ khí, quan hệ thủy lực. Màu không cho biết cống đóng hay mở.', 'research-small'),
      ...(link ? [link] : []), add, ...facts(gate), bulletin(gate), context(gate));
  }

  function facts(gate) {
    const rows = Object.entries(gate.members_detail || {});
    const river = node('p', `Sông / kênh: ${gate.river || 'chưa có nguồn xác định'}`);
    if (!rows.length) return [river, node('p', 'Chưa có thông số kỹ thuật có nguồn.', 'research-small')];
    const table = node('table');
    table.append(...rows.map(([label, fact]) => { const tr = node('tr'); tr.title = fact.source; tr.append(node('th', label), node('td', fact.value)); return tr; }));
    return [river, node('h5', 'Thông số kỹ thuật'), table, node('p', `Nguồn: ${[...new Set(rows.map(([, f]) => f.source))].join('; ')}. Chưa đối chiếu thực địa.`, 'research-small'),
      node('p', 'Chưa có hình ảnh được phép công bố.', 'research-small')];
  }

  function bulletin(gate) {
    const box = node('details'); box.append(node('summary', 'Bản tin thủy lợi: mực nước, độ mặn và vận hành tại cống'));
    const body = node('div'); box.append(body);
    box.addEventListener('toggle', async () => {
      if (!box.open || body.dataset.loaded) return;
      body.replaceChildren(node('p', 'Đang đọc…'));
      try {
        const data = await requestJSON(`/gate-review/${encodeURIComponent(gate.gate_id)}/bulletin?days=7`, { timeoutMs: 30_000 });
        body.dataset.loaded = '1';
        body.replaceChildren(...bulletinView(data));
      } catch (error) { body.replaceChildren(node('p', `Chưa đọc được: ${error.message}`)); }
    });
    return box;
  }

  function bulletinView(data) {
    const view = bulletinSummary(data);
    if (view.empty) return [node('p', view.empty, 'research-small')];
    const parts = [node('p', data.note, 'research-small')];
    if (view.warning) parts.push(node('p', view.warning, 'research-small'));
    if (view.points) parts.push(node('p', `Điểm đo: ${view.points}`));
    if (view.rows.length) {
      const table = node('table');
      const head = node('tr'); head.append(...['Ngày (7h)', 'Mực nước đồng', 'Mặn tại cống (g/L)', 'Cách cống 200 m', 'Mưa'].map(t => node('th', t)));
      table.append(head, ...view.rows.map(cells => { const tr = node('tr'); tr.append(...cells.map(c => node('td', c))); return tr; }));
      parts.push(node('h5', `${view.rows.length} ngày gần nhất / ${data.total_readings} ngày có số`), table);
    }
    if (view.operations.length) {
      const list = node('ul'); list.append(...view.operations.map(t => node('li', t)));
      parts.push(node('h5', 'Vận hành ghi trong bản tin'), list);
    }
    return parts;
  }

  function context(gate) {
    const box = node('details'); box.append(node('summary', 'Quan trắc, dự báo và bối cảnh gần công trình'));
    const body = node('div'); box.append(body);
    box.addEventListener('toggle', async () => {
      if (!box.open) return;
      if (gate.lat == null || gate.placeholder) { body.replaceChildren(node('p', 'Chưa có tọa độ dùng được nên không tính khoảng cách.')); return; }
      body.replaceChildren(node('p', 'Đang đọc…'));
      try {
        const [catalog, forecast] = await Promise.all([requestJSON('/workspace/station-research/catalog', { timeoutMs: 60_000 }),
          requestJSON('/workspace/station-research/forecast/summary', { timeoutMs: 60_000 })]);
        const near = nearbyStations(gate, catalog.stations);
        const covered = new Set(forecast.stations.filter(s => s.group === 'A' || s.group === 'B').map(s => s.station_id));
        body.replaceChildren(node('p', 'Khoảng cách đường chim bay. Chưa xác minh liên thông thủy lực giữa công trình và các trạm này.', 'research-small'),
          ...(near.length ? near.map(({ station, km: distance }) => node('p', `${station.name}: ${distance.toFixed(1)} km · ${covered.has(station.station_id) ? 'có dự báo hồi cứu' : 'chưa có dự báo'}${station.branch ? ` · nhánh ${station.branch}` : ''}`))
            : [node('p', 'Không có trạm nghiên cứu có tọa độ trong 15 km.')]),
          node('p', 'Bối cảnh thủy văn: xem triều, gió, mưa ở thanh đại lượng (giá trị tại ô đại diện ngoài cửa sông, không phải tại công trình).', 'research-small'));
      } catch (error) { body.replaceChildren(node('p', `Chưa đọc được: ${error.message}`)); }
    });
    return box;
  }

  build();
  window.addEventListener('workspace:gate-panel', () => { if (panel) panel.hidden = false; load(); });
  load();
  return {
    layer,
    handleClick(event) {
      const feature = map.forEachFeatureAtPixel(event.pixel, f => f, { layerFilter: item => item === layer, hitTolerance: 6 });
      if (!feature) return false;
      show(feature.get('reviewGate'));
      return true;
    },
  };
}
