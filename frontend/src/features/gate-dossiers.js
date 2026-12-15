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

const LEGACY_MRC_IDS = new Set(['MYTHO', 'MYTHUAN', 'TANCHAU']);

export function nearbyCurrentStations(gate, researchStations = [], { maxKm = 50, limit = 3 } = {}) {
  if (!gate || gate.map_coordinate_status === 'PLACEHOLDER') return null;
  const xy = gate.geometry?.coordinates || gate.coordinates;
  if (!Array.isArray(xy) || xy.length !== 2 || !xy.every(Number.isFinite)) return null;
  const rad = v => v * Math.PI / 180;
  const candidates = [];
  for (const s of researchStations || []) {
    if (!s?.location || !Number.isFinite(s.location.lat) || !Number.isFinite(s.location.lon)) continue;
    if (LEGACY_MRC_IDS.has(s.station_id) || /^(MRC_|RIA2_)/i.test(s.station_id || '')) continue;
    if (Array.isArray(s.series) && s.series.length > 0 && s.series.every(item => item?.statistic === 'monthly_sample')) continue;
    const a = Math.sin(rad(s.location.lat - xy[1]) / 2) ** 2
      + Math.cos(rad(xy[1])) * Math.cos(rad(s.location.lat)) * Math.sin(rad(s.location.lon - xy[0]) / 2) ** 2;
    const km = 6371 * 2 * Math.asin(Math.sqrt(Math.min(1, Math.max(0, a))));
    if (km <= maxKm) candidates.push({ station: s, km });
  }
  candidates.sort((a, b) => (
    a.km - b.km
    || Number(Boolean(b.station.has_rf)) - Number(Boolean(a.station.has_rf))
    || (b.station.days || 0) - (a.station.days || 0)
    || String(a.station.station_id || '').localeCompare(String(b.station.station_id || ''))
  ));
  const seenNames = new Set();
  const seenCoords = new Set();
  const out = [];
  for (const { station, km } of candidates) {
    const nameKey = String(station.name || '').trim().toLowerCase();
    const coordKey = `${station.location.lat.toFixed(4)},${station.location.lon.toFixed(4)}`;
    if ((nameKey && seenNames.has(nameKey)) || seenCoords.has(coordKey)) continue;
    if (nameKey) seenNames.add(nameKey);
    seenCoords.add(coordKey);
    out.push({ station_id: station.station_id, name: station.name, km });
    if (out.length >= limit) break;
  }
  return out;
}

export function createGateDossiers(map, role = 'PUBLIC', { initialSimulationFrame = null, loadDailyContext = null } = {}) {
  $('gateGuideHost')?.replaceChildren(guideButton('gates'));
  const screening = createGateIntakeScreening($('gateIntakeScreeningHost'), { role, loadDailyContext });
  const templates = createGateTemplates($('gateTemplatesHost'));
  if ($('gateTemplatesHost')) $('gateTemplatesHost').hidden = role === 'PUBLIC';   // template files are a staff tool
  const drafts = createGateDrafts($('gateDraftsHost'), { role });
  const candidateRequests = createRequestGate(), databaseRequests = createRequestGate(), forecastRequests = createRequestGate();
  let gates = [], catalog = [], spatialGates = [], databaseGates = [], publicSpatialCatalog = [];
  let researchStations = [], corridorLoaded = false;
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
      const nearby = nearbyCurrentStations(gate, researchStations);
      if (nearby === null) publicNearby.textContent = 'Công trình này chưa có tọa độ xác minh.';
      else if (nearby.length) publicNearby.textContent = `Trạm quan trắc gần nhất (đường chim bay): ${nearby.map(s => `${s.name} (${num(s.km)} km)`).join('; ')}.`;
      else publicNearby.textContent = 'Chưa có trạm quan trắc hiện hành trong bán kính 50 km.';
    }
    if (!gate.database_catalog) return;
    try {
      const candidates = await api(`/database-gates/${encodeURIComponent(code)}/candidate-stations`, req);
      if (!req.isCurrent()) return;
      if (!Array.isArray(candidates.items)) throw new Error('Danh sách trạm ứng viên không hợp lệ.');
      map.setCandidates?.(candidates.gate_geometry, candidates.items);
      const currentCandidates = candidates.items.filter(row => !/^(MRC_|RIA2_)/i.test(row.site_code || '') && !/\bMRC\b/i.test(row.site_name || ''));
      $('databaseGateStatus').textContent = currentCandidates.length
        ? `Trạm ứng viên theo khoảng cách: ${currentCandidates.map(row => `${row.site_name} (${num(row.distance_m / 1000)} km)`).join('; ')}. ${staffView ? candidates.note || '' : ''}`
        : '';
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
      if (catalog.length && $('publicGateNearby') && !corridorLoaded) {
        try {
          const [corridor, stations] = await Promise.all([api('/simulation/corridor'), api('/station-research/catalog')]);
          if (stations?.stations) researchStations = stations.stations;
          publicSpatialCatalog = (corridor?.gates || []).map(g => ({ ...g, spatial_catalog: true }));
          corridorLoaded = true;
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
