import { $, num, node } from '../shared/ui.js';
import { workspaceAPI as api } from '../shared/workspace-api.js';
import { createRequestGate } from '../api.js';
import { loadMultivariateForecastContext } from '../shared/forecast-map-overlay.js';
import { createSpatialGateDraft } from './gate-simulation-draft.js';
import { createGateIntakeScreening } from './gate-intake-screening.js';
import { createGateTemplates } from './gate-templates.js';
import { createGateDrafts } from './gate-drafts.js';
import { sourceLocatorText } from '../shared/source-locator.js';
import { guideButton } from '../shared/help.js';

export function createGateDossiers(map, role = 'PUBLIC', { initialSimulationFrame = null } = {}) {
  $('gateGuideHost')?.replaceChildren(guideButton('gates'));
  const screening = createGateIntakeScreening($('gateIntakeScreeningHost'), { role });
  const templates = createGateTemplates($('gateTemplatesHost'));
  if ($('gateTemplatesHost')) $('gateTemplatesHost').hidden = role === 'PUBLIC';   // template files are a staff tool
  const drafts = createGateDrafts($('gateDraftsHost'), { role });
  const candidateRequests = createRequestGate(), databaseRequests = createRequestGate(), forecastRequests = createRequestGate();
  let gates = [], catalog = [], spatialGates = [], databaseGates = [], publicSpatialCatalog = [];
  let researchStations = [];
  if (initialSimulationFrame) {
    spatialGates = (Array.isArray(initialSimulationFrame.gates) ? initialSimulationFrame.gates : []).map(gate => ({ ...gate, spatial_catalog: true }));
    screening.setSpatialFrame(initialSimulationFrame);
    drafts.setSimulationFrame(initialSimulationFrame);
  }

  function rebuildOptions(preferred = $('gateSelect').value) {
    const merged = new Map();
    for (const gate of [...catalog, ...databaseGates, ...publicSpatialCatalog, ...spatialGates]) {
      if (!gate?.gate_code) continue;
      merged.set(gate.gate_code, { ...merged.get(gate.gate_code), ...gate });
    }
    gates = [...merged.values()];
    $('gateSelect').replaceChildren();
    for (const gate of gates) {
      const suffix = gate.database_catalog ? ' · danh mục lưu trữ' : gate.spatial_catalog ? ' · GIS' : '';
      const option = node('option', `${gate.gate_name || gate.gate_code}${suffix}`);
      option.value = gate.gate_code;
      $('gateSelect').append(option);
    }
    $('gateSelect').value = gates.some(gate => gate.gate_code === preferred) ? preferred : gates[0]?.gate_code || '';
  }

  async function selectGate() {
    const req = candidateRequests.next();
    const code = $('gateSelect').value, gate = gates.find(item => item.gate_code === code);
    map.setCandidates?.(null, []);
    $('databaseGateStatus').textContent = '';
    $('gateInfo').textContent = '';
    screening.setGate(gate || null);
    templates.setGate(gate || null);
    drafts.setGate(gate || null);
    if (!gate) return;
    const staffView = role !== 'PUBLIC';
    const description = [`Mã ${code}`];
    if (gate.admin_label_source) description.push(gate.admin_label_source);
    if (Number.isFinite(gate.service_area_ha)) description.push(`Diện tích phục vụ ${num(gate.service_area_ha)} ha`);
    if (Number.isFinite(gate.opening_width_m)) description.push(`Khẩu độ ${num(gate.opening_width_m)} m`);
    if (gate.waterway_name) description.push(gate.waterway_name);
    if (Number.isFinite(gate.chainage_km)) description.push(`Lý trình ${num(gate.chainage_km)} km`);
    const locator = sourceLocatorText(gate.source_locator);
    if (locator && staffView) description.push(locator);
    $('gateInfo').textContent = description.join(' · ');
    $('gateInfo').title = staffView ? gate.source_locator || '' : '';
    const publicNearby = $('publicGateNearby');
    if (publicNearby) {
      const xy = gate.geometry?.coordinates || gate.coordinates;
      if (Array.isArray(xy) && xy.length === 2 && xy.every(Number.isFinite)) {
        const rad = v => v * Math.PI / 180;
        const nearby = researchStations.filter(s => s.location).map(s => {
          const a = Math.sin(rad(s.location.lat - xy[1]) / 2) ** 2 + Math.cos(rad(xy[1])) * Math.cos(rad(s.location.lat)) * Math.sin(rad(s.location.lon - xy[0]) / 2) ** 2;
          return { name: s.name, km: 6371 * 2 * Math.asin(Math.sqrt(a)) };
        }).filter(s => s.km <= 50).sort((a, b) => a.km - b.km).slice(0, 3);
        publicNearby.textContent = nearby.length ? `Trạm gần (đường chim bay): ${nearby.map(s => `${s.name} (${num(s.km)} km)`).join('; ')}.` : 'Chưa có trạm trong bán kính 50 km.';
      } else publicNearby.textContent = 'Công trình này chưa có tọa độ.';
    }
    if (!gate.database_catalog) return;
    try {
      const candidates = await api(`/database-gates/${encodeURIComponent(code)}/candidate-stations`, req);
      if (!req.isCurrent()) return;
      if (!Array.isArray(candidates.items)) throw new Error('Danh sách trạm ứng viên không hợp lệ.');
      map.setCandidates?.(candidates.gate_geometry, candidates.items);
      $('databaseGateStatus').textContent = candidates.items.length
        ? `Trạm ứng viên theo khoảng cách: ${candidates.items.map(row => `${row.site_name} (${num(row.distance_m / 1000)} km)`).join('; ')}. ${staffView ? candidates.note || '' : ''}`
        : 'Không có trạm trong bán kính 50 km. Chưa xác lập trạm đại diện cho cống.';
    } catch (error) {
      if (req.isCurrent() && error.name !== 'AbortError') $('databaseGateStatus').textContent = error.message;
    }
  }

  function onSpatialFrame(event) {
    spatialGates = (Array.isArray(event.detail?.gates) ? event.detail.gates : []).map(gate => ({ ...gate, spatial_catalog: true }));
    drafts.setSimulationFrame(event.detail || null);
    rebuildOptions();
    const current = gates.find(gate => gate.gate_code === $('gateSelect').value) || null;
    screening.setGate(current);
    templates.setGate(current);
    drafts.setGate(current);
  }
  function onMapGate(event) {
    if (!createSpatialGateDraft(event.detail)) return;
    if (event.detail?.frame) drafts.setSimulationFrame(event.detail.frame);
    const gate = { ...event.detail.gate, spatial_catalog: true };
    const index = spatialGates.findIndex(item => item.gate_code === gate.gate_code);
    if (index < 0) spatialGates.push(gate); else spatialGates[index] = gate;
    rebuildOptions(gate.gate_code);
    selectGate();
    location.hash = 'gates';
  }
  async function onForecast(event) {
    if (event.detail?.kind === 'SPATIAL_SIMULATION') return;
    const req = forecastRequests.next();
    const status = $('gateContextStatus');
    status.textContent = 'Đang lấy ngữ cảnh dự báo đa biến tại ba trạm…';
    try {
      const context = await loadMultivariateForecastContext(event.detail, api, req);
      if (!req.isCurrent()) return;
      screening.setForecastContext(context);
      status.textContent = `Đã dùng dự báo đa biến tháng ${context.targetMonth} làm ngữ cảnh kiểm tra cống. Nhập số đo hiện trường ở Phần B để đánh giá.`;
    } catch (error) {
      if (req.isCurrent() && error.name !== 'AbortError') status.textContent = `Chưa áp dụng được dự báo: ${error.message}`;
    }
  }
  function onActiveForecast() {
    forecastRequests.next();
    $('gateContextStatus').textContent = '';
  }
  async function loadDatabaseGates({ silent = false } = {}) {
    const req = databaseRequests.next();
    const status = $('databaseGateStatus');
    if (!silent && role !== 'PUBLIC' && status) status.textContent = 'Đang tải danh mục cống đã lưu…';
    try {
      const response = await api('/database-gates', req);
      if (!req.isCurrent()) return;
      if (!Array.isArray(response.items)) throw new Error('Danh mục cống không hợp lệ.');
      databaseGates = response.items.map(gate => ({ ...gate, database_catalog: true }));
      if (databaseGates.length) {
        rebuildOptions();
        map.setGates?.(response.items);
        await selectGate();
      }
      if (!silent && role !== 'PUBLIC' && req.isCurrent() && status) {
        status.textContent = `${response.items.length} cống trong database. ${response.note || ''}`;
      }
    } catch (error) {
      if (!silent && req.isCurrent() && error.name !== 'AbortError' && status) {
        status.textContent = error.message;
      }
    }
  }

  const listeners = [['workspace:simulation-frame', onSpatialFrame], ['workspace:apply-simulation-gate', onMapGate],
    ['workspace:apply-forecast-to-gate', onForecast], ['workspace:active-forecast-context', onActiveForecast]];
  listeners.forEach(([name, listener]) => window.addEventListener(name, listener));
  $('gateSelect').addEventListener('change', selectGate);
  return {
    async load(items) {
      catalog = Array.isArray(items) ? items.map(gate => ({ ...gate })) : [];
      if (role === 'PUBLIC' && $('publicGateNearby')) {
        try {
          const [stations, corridor] = await Promise.all([api('/station-research/catalog'), api('/simulation/corridor')]);
          researchStations = stations.stations;
          publicSpatialCatalog = (corridor.gates || []).map(g => ({ ...g, spatial_catalog: true }));
        } catch { /* Original catalogue remains usable; no fabricated coordinate fallback. */ }
      }
      rebuildOptions();
      await selectGate();
    },
    loadDatabaseGates,
    destroy() {
      candidateRequests.next(); databaseRequests.next(); forecastRequests.next(); screening.destroy(); templates.destroy(); drafts.destroy();
      listeners.forEach(([name, listener]) => window.removeEventListener(name, listener));
      $('gateSelect').removeEventListener('change', selectGate);
    },
  };
}
