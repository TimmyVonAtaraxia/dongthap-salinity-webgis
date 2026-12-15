import Feature from 'ol/Feature.js';
import Point from 'ol/geom/Point.js';
import LineString from 'ol/geom/LineString.js';
import VectorLayer from 'ol/layer/Vector.js';
import VectorSource from 'ol/source/Vector.js';
import { Circle, Fill, RegularShape, Stroke, Style, Text } from 'ol/style.js';
import { fromLonLat } from 'ol/proj.js';
import { workspaceAPI } from '../shared/workspace-api.js';
import { node } from '../shared/ui.js';
import { createSeriesExplorer, SONDOC_SERIES } from './series-explorer.js';
import { seriesChart, splitSeries, stationMatches, mapCounts, CAPABILITY_TEXT, STATISTIC_TEXT } from './station-research-model.js';
import { LABEL_TEXT, resultLine } from './research-public.js';
import { compareChart } from './compare-chart.js';
import { ecWarningLevel } from './gated-waterways.js';
import { isPresentationStation, shouldShowStationOnMap } from './map-reading.js';
import { streakPieces, STREAK_LEGEND } from './station-streaks.js';

// Research station catalogue on the observation map: positions, rights-checked history, survey, gauge and model points.
// Marker shapes never mix: circle = salinity station, diamond = survey campaign point, triangle = gauge, square = model cell.
const QUALITY = { VERIFIED: ['#0f4c5c', '#fff'], APPROXIMATE: ['#0d9488', '#fff'], PENDING: ['#fff', '#b45309'] };
// DISPLAY_ONLY: owner-approved display position (market, commune centre, office), never the measuring point.
// Hollow grey dashed ring; drawn from `display_location`, which no distance, chainage or interpolation code reads.
const displayOnlyStyle = () => new Style({ image: new Circle({ radius: 5.5, fill: new Fill({ color: 'rgba(255,255,255,0.15)' }), stroke: new Stroke({ color: '#64748b', width: 2, lineDash: [2, 3] }) }) });
const stationStyle = quality => {
  const [fill, stroke] = QUALITY[quality] || QUALITY.PENDING;
  return new Style({ image: new Circle({ radius: 6.5, fill: new Fill({ color: fill }), stroke: new Stroke({ color: quality === 'PENDING' ? stroke : '#ffffff', width: 2.2, lineDash: quality === 'PENDING' ? [3, 2] : undefined }) }) });
};
const shape = (points, angle, fill, stroke, radius = 6) => new Style({ image: new RegularShape({ points, angle, radius, fill: new Fill({ color: fill }), stroke: new Stroke({ color: stroke, width: 1.5 }) }) });
const LAYER_STYLES = {
  survey: shape(4, 0, 'rgba(124,58,237,.65)', '#fff', 5),
  GAUGE: shape(3, 0, '#1d4ed8', '#fff', 7),
  MODEL: shape(4, Math.PI / 4, 'rgba(255,255,255,.7)', '#475569', 6),
};
const greyStyle = () => new Style({ image: new Circle({ radius: 4.5, fill: new Fill({ color: '#94a3b8' }), stroke: new Stroke({ color: '#fff', width: 1.5 }) }) });
const DAY_COLORS = { safe: '#10b981', caution: '#f59e0b', risk: '#ef4444', unknown: '#94a3b8' };
const rgba = (hex, alpha) => `rgba(${[1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16)).join(',')},${alpha})`;
const vi = (value, digits = 2) => Number(value).toLocaleString('vi-VN', { maximumFractionDigits: digits });
const option = (value, label) => { const element = node('option', label); element.value = value; return element; };

export function createStationResearch(map, target, externalLayers = {}) {
  const sources = Object.fromEntries(['streaks', 'stations', 'anchors', 'forecast', 'reach', 'survey', 'gauge', 'model'].map(name => [name, new VectorSource()]));
  const ORDER = { streaks: 19, reach: 20, survey: 22, gauge: 22, model: 22, anchors: 23, stations: 24, forecast: 25 };
  const layers = Object.fromEntries(Object.entries(sources).map(([name, source]) => [name, new VectorLayer({ source, zIndex: ORDER[name], visible: name === 'stations' || name === 'streaks' })]));
  Object.values(layers).forEach(layer => map.addLayer(layer));
  const host = target?.parentElement;
  const doc = target?.ownerDocument;
  if (!host || !doc?.createElement) return { handleClick: () => false, setFrame() {} };

  let catalog = null, selected = null, seriesList = null, forecast = null, frame = null;
  const counter = node('span', '', 'map-station-count'); counter.id = 'mapCatalogCount'; counter.setAttribute('role', 'status');
  doc.getElementById('mapCount')?.after(counter);
  const loadedExtras = new Set();
  const explorer = createSeriesExplorer(host);
  const toggle = node('button', 'Danh mục nghiên cứu', 'research-toggle');
  toggle.type = 'button'; toggle.id = 'researchCatalogToggle'; toggle.setAttribute('aria-expanded', 'false'); toggle.setAttribute('aria-controls', 'researchPanel');
  const actions = doc.querySelector('.map-header-actions');
  (actions || host).append(toggle);
  const panel = node('aside', undefined, 'research-panel');
  panel.id = 'researchPanel'; panel.hidden = true; panel.setAttribute('aria-label', 'Danh mục trạm và lớp dữ liệu nghiên cứu');
  host.append(panel);
  const historyPanel = node('aside', undefined, 'station-history-panel');
  historyPanel.id = 'stationHistoryPanel'; historyPanel.hidden = true; historyPanel.setAttribute('aria-label', 'Lịch sử số đo trạm');
  host.append(historyPanel);

  const status = node('p', '', 'research-status'); status.setAttribute('role', 'status');
  const layerBox = node('fieldset'); layerBox.append(node('legend', 'Lớp bản đồ'));
  const layerCheckboxes = new Map();
  for (const [name, label] of [['observations', '● Trạm quan trắc MRC / RIA2'], ['stations', '● Trạm nghiên cứu (danh mục)'], ['day', '● Quan trắc tại ngày chọn'],
    ['anchors', '◯ Neo nội suy Expanded'], ['interpolation', '━ Kết quả nội suy quan trắc'], ['forecast', '★ Trạm có độ phủ dự báo hồi cứu'], ['reach', '━ Phân bố dự báo tương lai'],
    ['gates', '▣ Công trình thủy lợi'],
    ['survey', '◆ Điểm khảo sát theo đợt'], ['gauge', '▲ Trạm thủy văn, khí tượng'], ['model', '■ Ô lưới và điểm mô hình']]) {
    const input = node('input'); input.type = 'checkbox'; input.checked = layers[name]?.getVisible() ?? externalLayers[name]?.some(l => l.getVisible()) ?? false; input.dataset.layer = name;
    layerCheckboxes.set(name, input);
    const wrap = node('label'); wrap.append(input, doc.createTextNode(` ${label}`)); layerBox.append(wrap);
    input.addEventListener('change', () => {
      if (layers[name]) layers[name].setVisible(input.checked);
      for (const layer of externalLayers[name] || []) layer.setVisible(input.checked);
      if (input.checked && layers[name]) loadExtra(name);
      updateCounter();
    });
  }
  let showAllStations = false;
  const showSupplementInput = node('input');
  showSupplementInput.type = 'checkbox';
  showSupplementInput.checked = false;
  showSupplementInput.dataset.layer = 'showAllStations';
  const showSupplementWrap = node('label');
  showSupplementWrap.append(showSupplementInput, doc.createTextNode(' Hiện cả trạm ít dữ liệu & điểm bổ sung'));
  layerBox.append(showSupplementWrap);
  function setShowAllStations(next) {
    showAllStations = Boolean(next);
    showSupplementInput.checked = showAllStations;
    render();
    doc.defaultView?.dispatchEvent?.(new CustomEvent('workspace:station-scope-changed', { detail: { showAll: showAllStations } }));
  }
  showSupplementInput.addEventListener('change', () => setShowAllStations(showSupplementInput.checked));
  const scope = node('select'); scope.setAttribute('aria-label', 'Phạm vi');
  scope.append(option('dongthap', 'Đồng Tháp mới (trong và giáp)'), option('all', 'Toàn bộ dữ liệu'));
  const branch = node('select'); branch.setAttribute('aria-label', 'Nhánh sông'); branch.append(option('', 'Mọi nhánh'));
  const search = node('input'); search.type = 'search'; search.placeholder = 'Tìm trạm'; search.setAttribute('aria-label', 'Tìm trạm');
  const count = node('p', '', 'research-count');
  const list = node('ul', undefined, 'research-list');
  const detail = node('div', undefined, 'research-detail');
  const legend = node('p', 'Màu trạm theo chất lượng tọa độ: đậm = đã xác minh · xanh = gần đúng · viền cam đứt = chờ xác minh · vòng xám rỗng đứt = vị trí chỉ để hiển thị (chợ, tâm xã, văn phòng; không dùng tính khoảng cách, lý trình, nội suy). Duyệt cho nghiên cứu không phải xác minh.', 'research-legend');
  const close = node('button', 'Đóng'); close.type = 'button';
  const benchmarkBox = node('details'); benchmarkBox.append(node('summary', 'Kết quả kiểm định nội suy (bỏ một trạm)'));
  const benchmarkBody = node('div'); benchmarkBox.append(benchmarkBody);
  benchmarkBox.addEventListener('toggle', async () => {
    if (!benchmarkBox.open || benchmarkBody.childElementCount) return;
    try {
      const data = await workspaceAPI('/station-research/benchmark', { timeoutMs: 60_000 });
      const table = node('table');
      table.append(...[['Cấu hình', 'Luồng', 'Phương pháp', 'Ca', 'Trạm', 'MAE g/L', 'Bắt ≥4'], ...data.metrics.map(m => [m.config, m.stream, m.method, m.n, m.stations, vi(m.MAE, 3), m.POD4 == null ? '—' : `${vi(m.POD4 * 100, 0)}%`])]
        .map((cells, row) => { const tr = node('tr'); tr.append(...cells.map(text => node(row ? 'td' : 'th', String(text)))); return tr; }));
      benchmarkBody.replaceChildren(node('p', `${data.river} · ${data.units.length} neo · đã chạy ngày 03/12, không chạy lại.`, 'research-small'), table, ...data.limitations.map(text => node('p', text, 'research-small')));
    } catch (error) { benchmarkBody.replaceChildren(node('p', `Chưa đọc được bảng sai số: ${error.message}`, 'research-small')); }
  });
  const chainageBox = node('details'); chainageBox.append(node('summary', 'Độ mặn theo khoảng cách từ cửa sông (chưa mở)'));
  const chainageBody = node('div'); chainageBox.append(chainageBody);
  panel.append(node('h3', 'Dữ liệu nghiên cứu'), close, status, layerBox, legend, benchmarkBox, chainageBox, scope, branch, search, count, list, detail);

  const setOpen = open => { panel.hidden = !open; toggle.setAttribute('aria-expanded', String(open)); if (open) { historyPanel.hidden = true; load(); } };
  toggle.addEventListener('click', () => setOpen(panel.hidden));
  close.addEventListener('click', () => { setOpen(false); toggle.focus(); });
  for (const control of [scope, branch, search]) control.addEventListener('input', render);

  async function load() {
    if (catalog) return;
    status.textContent = 'Đang đọc danh mục…';
    try {
      catalog = await workspaceAPI('/station-research/catalog', { timeoutMs: 60_000 });
      for (const name of [...new Set(catalog.stations.map(s => s.branch).filter(Boolean))].sort()) branch.append(option(name, name));
      const chainage = catalog.source_chainage;
      if (chainage) {
        const table = node('table');
        table.append(...[['Nhánh', 'Trạm', 'Kỳ', 'Km từ cửa', 'Dòng'], ...chainage.by_branch.map(b => [b.branch, b.stations, b.periods, `${vi(b.km_min, 0)}–${vi(b.km_max, 0)}`, vi(b.rows, 0)])]
          .map((cells, row) => { const tr = node('tr'); tr.append(...cells.map(text => node(row ? 'td' : 'th', String(text)))); return tr; }));
        chainageBody.replaceChildren(node('p', 'Nguồn có khoảng cách dọc sông đang hoãn vì chưa rõ quyền sử dụng: chỉ mô tả, không hiển thị giá trị, không vẽ hồ sơ.', 'research-small'), table);
      }
      const rule = catalog.province_rule;
      if (rule) legend.textContent += ` "Đồng Tháp mới": ${rule.boundary}; "giáp" là ${rule.near}.`;
      status.textContent = catalog.internal_access ? 'Đang xem với quyền nội bộ.' : 'Khách: xem số đo và kết quả mô hình; mỗi giá trị ghi rõ ngày, loại và nguồn.';
      render();
    } catch (error) { status.textContent = `Chưa đọc được danh mục: ${error.message}`; }
  }

  async function loadForecast() {
    if (forecast) return forecast;
    forecast = await workspaceAPI('/station-research/forecast/summary', { timeoutMs: 60_000 });
    return forecast;
  }

  function renderForecastMarkers() {
    if (!forecast || !catalog) return;
    sources.forecast.clear();
    const permitted = new Set(filtered().map(s => s.station_id));
    for (const item of forecast.stations.filter(s => permitted.has(s.station_id) && s.coordinate && (s.group === 'A' || s.group === 'B'))) {
      const feature = new Feature({ geometry: new Point(fromLonLat(item.coordinate)), forecastStation: item });
      feature.setStyle(shape(5, 0, item.group === 'A' ? '#be123c' : '#fb7185', '#fff', 8));
      sources.forecast.addFeature(feature);
    }
  }

  async function loadExtra(name) {
    if (name === 'stations' || name === 'anchors' || loadedExtras.has(name)) return;
    loadedExtras.add(name);
    try {
      if (name === 'forecast' || name === 'reach') {
        const data = await loadForecast();
        if (name === 'forecast') {
          renderForecastMarkers();
        } else {
          const future = await workspaceAPI('/station-research/forecast/future', { timeoutMs: 60_000 });
          for (const reach of future.segments) {
            const feature = new Feature({ geometry: new LineString(reach.geometry.map(c => fromLonLat(c))) });
            const average = (reach.values[0] + reach.values[1]) / 2;
            feature.setStyle(new Style({ stroke: new Stroke({ color: average >= 4 ? '#be123c' : average >= 1 ? '#c0841a' : '#0d9488', width: 4 }) }));
            sources.reach.addFeature(feature);
          }
          if (!future.segments.length) status.textContent = 'Phân bố dự báo tương lai: chưa có hai neo đã phát hành tương thích và đủ quyền công bố. Không có đoạn giá trị để vẽ.';
        }
        updateCounter();
        return;
      }
      const { items } = await workspaceAPI(`/station-research/${name === 'survey' ? 'surveys' : 'points'}`, { timeoutMs: 60_000 });
      for (const item of items) {
        const gauge = name !== 'survey' && item.kind.startsWith('GAUGE');
        if ((name === 'gauge' && !gauge) || (name === 'model' && gauge)) continue;
        const feature = new Feature({ geometry: new Point(fromLonLat([item.lon, item.lat])) });
        feature.set(name === 'survey' ? 'survey' : 'sourcePoint', item);
        feature.setStyle(name === 'survey' ? LAYER_STYLES.survey : LAYER_STYLES[gauge ? 'GAUGE' : 'MODEL']);
        sources[name].addFeature(feature);
      }
      updateCounter();
    } catch (error) { loadedExtras.delete(name); status.textContent = `Chưa đọc được lớp: ${error.message}`; }
  }

  function updateCounter() {
    if (!catalog) return;
    counter.textContent = mapCounts(catalog.stations, filtered(), frame);
    counter.title = `${catalog.stations.length} trạm trong danh mục · ${catalog.stations.filter(s => s.location).length} có vị trí.`;
    const visiblePointCount = Object.values(layers).filter(l => l.getVisible()).reduce((n, l) => n + l.getSource().getFeatures().filter(f => f.getGeometry()?.getType() === 'Point').length, 0)
      + Object.values(externalLayers).flat().filter(l => l.getVisible()).reduce((n, l) => n + (l.getSource()?.getFeatures?.() || []).filter(f => f.getGeometry()?.getType() === 'Point').length, 0);
    counter.title += ` ${visiblePointCount} marker từ các lớp đang bật.`;
  }

  function showForecast(item) {
    setOpen(true);
    const lines = Object.entries(item.labels).flatMap(([kind, v]) => [node('h5', `${LABEL_TEXT[kind]} · nhóm ${v.group}${v.proxy_tide ? ' · triều đại diện vùng' : ''}`),
      ...['1', '3', '7'].map(h => node('p', `Trước ${h} ngày: ${resultLine(v.results[h])}`, 'research-small'))]);
    detail.replaceChildren(node('h4', item.name), node('p', 'Sai số hồi cứu (g/L), không phải dự báo vừa phát hành.', 'research-small'), ...lines);
  }

  function filtered() {
    return catalog.stations.filter(s => stationMatches(s, { scope: scope.value, branch: branch.value, text: search.value }));
  }

  // Streaks follow the day's values, not the catalogue filter: the day layer draws those stations whatever the filter is.
  function renderStreaks() {
    if (!frame?.observation_date) return;
    for (const station of catalog.stations) {
      if (!shouldShowStationOnMap(station, { showAll: showAllStations, selectedId: selected })) continue;
      const reading = frame.daily_station_observations?.find(r => r.station === station.station_id);
      // only with a value at this station on the chosen day; the colour is that value, never a value between stations
      if (!station.location || !station.streak || !Number.isFinite(reading?.ec_mS_m) || reading?.value_withheld) continue;
      const color = DAY_COLORS[ecWarningLevel(reading.ec_mS_m, frame.thresholds)];
      for (const piece of streakPieces(station.streak.coordinates, station.streak.station_fraction)) {
        const line = new Feature({ geometry: new LineString(piece.coordinates.map(p => fromLonLat(p))), streakStation: station.station_id });
        line.setStyle(new Style({ stroke: new Stroke({ color: rgba(color, piece.alpha), width: 5, lineCap: 'butt', lineDash: [10, 4] }) }));
        sources.streaks.addFeature(line);
      }
    }
  }

  function render() {
    if (!catalog) return;
    if (frame?.observation_date) legend.textContent=`Màu trạm theo ngưỡng cảnh báo của ngày đang xem: xanh / vàng / đỏ; xám là chưa có giá trị. Tọa độ và nguồn giữ nguyên trạng thái xác minh trong hồ sơ. ${STREAK_LEGEND}`;
    const items = filtered().sort((a, b) => a.name.localeCompare(b.name, 'vi'));
    sources.stations.clear(); sources.anchors.clear(); sources.streaks.clear();
    const anchorIds = new Set(Object.values(catalog.systems).flatMap(s => s.anchors));
    for (const station of items) {
      if (!shouldShowStationOnMap(station, { showAll: showAllStations, selectedId: selected })) continue;
      const subtleExtra = showAllStations && !isPresentationStation(station);
      if (!station.location && station.display_location) {
        const shown = new Feature({ geometry: new Point(fromLonLat([station.display_location.lon, station.display_location.lat])), researchStation: station });
        const style = displayOnlyStyle();
        if (selected === station.station_id) style.setText(new Text({ text: station.name, offsetY: -15, font: '600 12px "Be Vietnam Pro", "Inter", system-ui, sans-serif', fill: new Fill({ color: '#0f172a' }), stroke: new Stroke({ color: 'rgba(255,255,255,0.96)', width: 3.5 }) }));
        shown.setStyle(style);
        sources.stations.addFeature(shown);
        continue;
      }
      if (!station.location) continue;
      if (anchorIds.has(station.station_id) && !subtleExtra) {
        const ring = new Feature({ geometry: new Point(fromLonLat([station.location.lon, station.location.lat])), researchStation: station });
        ring.setStyle(new Style({ image: new Circle({ radius: 9, stroke: new Stroke({ color: '#7c3aed', width: 2 }) }) }));
        sources.anchors.addFeature(ring);
      }
      const feature = new Feature({ geometry: new Point(fromLonLat([station.location.lon, station.location.lat])), researchStation: station });
      // in day mode a station without a value that day is subtle grey; observed and model markers are drawn on top by the day layer
      const missing = frame?.observation_date && !frame.daily_station_observations?.some(r => r.station === station.station_id);
      const reading=frame?.daily_station_observations?.find(r=>r.station===station.station_id);
      const color=DAY_COLORS[ecWarningLevel(reading?.ec_mS_m,frame?.thresholds)];
      const style = frame?.observation_date
        ? new Style({image:new Circle({radius:subtleExtra ? 3.5 : (missing ? 4.5 : 6.5),fill:new Fill({color:missing?'#cbd5e1':color}),stroke:new Stroke({color:'#ffffff',width:(missing || subtleExtra)?1.2:2.2})})})
        : (subtleExtra ? greyStyle() : stationStyle(station.location.coordinate_quality));
      if (selected === station.station_id) {
        const halo = new Feature({ geometry: new Point(fromLonLat([station.location.lon, station.location.lat])) });
        halo.setStyle(new Style({ zIndex: 1, image: new Circle({ radius: 12, fill: new Fill({ color: 'rgba(15,118,110,0.16)' }), stroke: new Stroke({ color: '#0f766e', width: 3.5 }) }) }));
        sources.stations.addFeature(halo);
        style.setZIndex(2);
        style.setText(new Text({ text: station.name, offsetY: -16, font: '600 12px "Be Vietnam Pro", "Inter", system-ui, sans-serif', fill: new Fill({ color: '#0f172a' }), stroke: new Stroke({ color: 'rgba(255,255,255,0.96)', width: 3.5 }) }));
      }
      feature.setStyle(style);
      sources.stations.addFeature(feature);
    }
    renderStreaks();
    const placed = items.filter(s => s.location).length;
    const displayOnly = items.filter(s => !s.location && s.display_location).length;
    renderForecastMarkers();
    count.textContent = `${items.length} trạm · ${placed} có vị trí trên bản đồ · ${displayOnly} vị trí chỉ để hiển thị · ${items.length - placed - displayOnly} chưa có tọa độ (vẫn tra cứu được) · ${items.filter(s => s.capabilities.E).length} có thể làm neo`;
    updateCounter();
    list.replaceChildren(...items.map(station => {
      const button = node('button', `${station.name} · ${station.branch || 'chưa rõ nhánh'} · ${vi(station.days, 0)} ngày${station.location ? '' : station.display_location ? ' · vị trí chỉ để hiển thị' : ' · chưa có tọa độ'}`);
      button.type = 'button'; button.setAttribute('aria-pressed', String(selected === station.station_id));
      button.addEventListener('click', () => show(station, true));
      const item = node('li'); item.append(button); return item;
    }));
  }

  function show(station, move = false) {
    selected = station.station_id;
    setOpen(true);
    render();
    if (move && station.location) map.getView().animate({ center: fromLonLat([station.location.lon, station.location.lat]), zoom: Math.max(11, map.getView().getZoom()), duration: 400 });
    const loc = station.location;
    const capabilities = node('ul', undefined, 'research-capabilities');
    for (const [key, text] of Object.entries(CAPABILITY_TEXT)) capabilities.append(node('li', `${station.capabilities[key] ? 'Có' : 'Không'} · ${text}`, station.capabilities[key] ? 'yes' : 'no'));
    const table = node('table');
    table.append(...[['Nguồn', 'Loại', 'Dòng', 'Giai đoạn', 'Quyền nguồn'], ...station.series.map(s => [s.source_dataset, STATISTIC_TEXT[s.statistic] || s.statistic, vi(s.rows, 0), `${s.first} – ${s.last}`, s.rights_status])]
      .map((cells, row) => { const tr = node('tr'); tr.append(...cells.map(text => node(row ? 'td' : 'th', text))); return tr; }));
    const statistic = node('select'); statistic.setAttribute('aria-label', 'Loại quan trắc');
    statistic.append(...[...new Set(station.series.map(s => s.statistic))].map(value => option(value, STATISTIC_TEXT[value] || value)));
    const from = node('input'); from.type = 'date'; from.setAttribute('aria-label', 'Từ ngày');
    const to = node('input'); to.type = 'date'; to.setAttribute('aria-label', 'Đến ngày');
    const source = node('select'); source.setAttribute('aria-label', 'Nguồn');
    source.append(option('', 'Mọi nguồn'), ...[...new Set(station.series.map(s => s.source_dataset))].map(value => option(value, value)));
    const go = node('button', 'Xem lịch sử'); go.type = 'button';
    const output = node('div', undefined, 'research-history');
    go.addEventListener('click', () => history(station, { statistic: statistic.value, source: source.value, date_from: from.value, date_to: to.value }, output));
    const openReading = node('button', 'Mở thẻ độ mặn + khí tượng', 'map-history-button'); openReading.type = 'button';
    openReading.addEventListener('click', () => window.dispatchEvent(new CustomEvent('workspace:read-station', { detail: { station_id: station.station_id } })));
    detail.replaceChildren(
      node('h4', station.name),
      openReading,
      node('p', `Nhánh: ${station.branch || 'chưa rõ'}${station.chainage_km != null ? ` · km ${vi(station.chainage_km)} dọc mạng sông` : ''} · ${loc ? ({ INSIDE: 'trong Đồng Tháp', NEAR: 'giáp Đồng Tháp', OUTSIDE: 'ngoài Đồng Tháp' }[loc.province]) : 'chưa có tọa độ'}`),
      node('p', loc ? `Tọa độ ${vi(loc.lat, 5)}, ${vi(loc.lon, 5)} · ${loc.coordinate_quality} · ${loc.basis}` : 'Không tạo tọa độ giả: trạm chỉ có trong danh mục và lịch sử.'),
      ...(station.candidates.length > 1 ? [node('p', `Ứng viên khác: ${station.candidates.filter(c => !c.used).map(c => `${c.candidate_id} (${c.quality})`).join('; ') || 'không'}`, 'research-small')] : []),
      ...(frame?.observation_date ? [factorsBlock(station)] : []),
      compareBlock(station),
      capabilities, table, statistic, source, from, to, go, output,
      ...(station.station_id === 'SONDOC' ? [seriesButton(SONDOC_SERIES, 'Sơn Đốc: đối chiếu với triều, lưu lượng, gió, áp suất, mưa'),
        node('p', 'Chuỗi lịch sử 1996–2016, đo theo đợt; không có dự báo mới.', 'research-small')] : []),
    );
  }

  function factorsBlock(station) {
    const box = node('details'); box.append(node('summary', `Yếu tố mô hình đang đọc cho ngày ${frame.observation_date}`));
    const body = node('div'); box.append(body);
    const day = frame.observation_date, type = frame.observation_type;
    box.addEventListener('toggle', async () => {
      if (!box.open) return;
      const value = id => doc.getElementById(id)?.value;
      body.replaceChildren(node('p', 'Đang đọc…'));
      const query = new URLSearchParams({ station_id: station.station_id, date: day, config: value('mapModelConfig') || 'M1',
        h: value('mapModelH') || '1', observation_type: ['at_07h', 'daily_max_2peaks', 'max_to_morning'].includes(type) ? type : 'daily_max_2peaks' });
      try {
        const data = await workspaceAPI(`/station-research/map/factors?${query}`, { timeoutMs: 60_000 });
        const table = node('table');
        table.append(...[['Yếu tố', 'Giá trị', 'Loại', 'Đang dùng'], ...data.factors.map(f => [f.label,
          f.value == null ? (f.status === 'WITHHELD' ? 'không công khai' : '—') : `${vi(f.value, 2)} ${f.unit}`, f.kind, f.used ? 'có' : 'không'])]
          .map((cells, row) => { const tr = node('tr'); tr.append(...cells.map(text => node(row ? 'td' : 'th', String(text)))); return tr; }));
        body.replaceChildren(node('p', `Cấu hình ${data.config}, dự báo trước ${data.horizon} ngày, phát hành giả định ngày ${data.issue_date}. Biển: ${data.mouth}${data.mouth_is_regional_proxy ? ' (đại diện vùng, chưa xác minh tuyến)' : ''}.`, 'research-small'),
          table, ...data.notes.map(text => node('p', text, 'research-small')));
      } catch (error) { body.replaceChildren(node('p', `Chưa đọc được: ${error.message}`)); }
    });
    return box;
  }

  function compareBlock(station) {
    const box = node('details'); box.append(node('summary', 'Thực đo và mô hình tại trạm này'));
    const body = node('div'); box.append(body);
    box.addEventListener('toggle', async () => {
      if (!box.open) return;
      const value = id => doc.getElementById(id)?.value;
      const type = frame?.observation_type;
      const query = new URLSearchParams({ station_id: station.station_id, config: value('mapModelConfig') || 'M1', model: value('mapModelFamily') || 'RF',
        h: value('mapModelH') || '1', observation_type: ['at_07h', 'daily_max_2peaks', 'max_to_morning'].includes(type) ? type : 'daily_max_2peaks' });
      body.replaceChildren(node('p', 'Đang đọc…'));
      try {
        const data = await workspaceAPI(`/station-research/map/compare?${query}`, { timeoutMs: 60_000 });
        const c = data.counts;
        const head = node('p', `${data.config} ${data.model} · dự báo trước ${data.horizon} ngày · ${c.observed} ngày thực đo · ${c.model_on_observed_days} dự báo ngoài tập học ngày có đo · ${c.hindcast_on_missing_days} tái dựng ngày thiếu đo.`, 'research-small');
        const chart = compareChart(doc, data);
        body.replaceChildren(head, ...(chart ? [chart, node('p', '● thực đo · — mô hình ngày có đo · ○ tái dựng ngày thiếu đo (không chấm được)', 'research-small')] : [node('p', 'Không có chuỗi được phép hiển thị.')]),
          ...(data.withheld_observations ? [node('p', `${data.withheld_observations} số đo không công khai.`, 'research-small')] : []), node('p', data.note, 'research-small'));
      } catch (error) { body.replaceChildren(node('p', `Chưa đọc được: ${error.message}`)); }
    });
    return box;
  }

  function seriesButton(ids, heading) {
    const button = node('button', 'Mở biểu đồ đồng bộ'); button.type = 'button';
    button.addEventListener('click', () => explorer.open(ids, heading));
    return button;
  }

  async function history(station, filters, output) {
    output.replaceChildren(node('p', 'Đang đọc…'));
    const query = new URLSearchParams(Object.fromEntries(Object.entries({ ...filters, limit: 20000 }).filter(([, value]) => value !== '' && value != null)));
    try {
      const data = await workspaceAPI(`/station-research/stations/${encodeURIComponent(station.station_id)}/observations?${query}`, { timeoutMs: 90_000 });
      const parts = [node('p', `${vi(data.total, 0)} quan trắc${data.items.length < data.total ? ` (đang vẽ ${vi(data.items.length, 0)} dòng đầu, thu hẹp thời gian để xem tiếp)` : ''}${data.withheld_rows ? ` · ${vi(data.withheld_rows, 0)} dòng không công khai` : ''}`)];
      if (data.withheld_reason) parts.push(node('p', data.withheld_reason, 'research-small'));
      if (data.items.length) {
        const { segments, unit } = splitSeries(data.items);
        parts.push(seriesChart(doc, segments, unit));
        parts.push(node('p', `Đường chỉ nối các lần đo liền nhau; ${segments.length} đoạn rời. Khoảng trống không được nối.`, 'research-small'));
        const table = node('table');
        table.append(...[['Ngày', 'Giờ đo / độ chính xác', 'Giá trị', 'Thông số', 'Loại', 'Nguồn', 'Cờ chất lượng', 'Đọc từ app lúc', 'Tham chiếu ảnh/bản tin'], ...data.items.slice(-30).reverse().map(r => [r.day, r.observation_time_local || (r.time_precision ? r.time_precision.split(' (')[0] : '—'), `${vi(r.value_native, 3)} ${r.unit_native}`, r.parameter, STATISTIC_TEXT[r.statistic] || r.statistic, r.source_app || r.source_dataset, r.value_note ? `${r.quality_flag} · ${r.value_note}` : r.quality_flag, r.captured_at_local || '—', r.evidence_ref || '—'])]
          .map((cells, row) => { const tr = node('tr'); tr.append(...cells.map(text => node(row ? 'td' : 'th', String(text)))); return tr; }));
        parts.push(table);
      }
      for (const citation of Object.values(data.citations || {})) parts.push(node('p', citation, 'research-small'));
      output.replaceChildren(...parts);
    } catch (error) { output.replaceChildren(node('p', `Chưa đọc được: ${error.message}`)); }
  }

  async function showPoint(item, kind) {
    setOpen(true);
    if (kind === 'survey') {
      detail.replaceChildren(node('h4', `Điểm khảo sát ${item.point}`), node('p', `Một đợt đo, không phải trạm cố định · ${item.first} – ${item.last} · ${item.rows} giá trị · CC0`),
        node('p', item.values.slice(0, 12).map(v => `${v.date}: ${vi(v.salinity, 3)} ${v.unit}${v.depth_m != null ? ` ở ${vi(v.depth_m)} m` : ''}`).join(' · ')));
    } else {
      detail.replaceChildren(node('h4', item.name), node('p', `${item.kind.startsWith('GAUGE') ? 'Trạm đo' : item.kind.startsWith('REANALYSIS') ? 'Tái phân tích (không phải trạm đo)' : 'Mô hình (không phải trạm đo)'} · ${item.source}`),
        node('p', `${item.data} · ${item.period}`));
      try { seriesList ||= (await workspaceAPI('/station-research/series', { timeoutMs: 60_000 })).items; } catch { seriesList = null; }
      const linked = (seriesList || []).filter(s => s.point === item.id);
      if (linked.length) detail.append(seriesButton(linked.map(s => s.id), item.name), node('p', `${linked.length} chuỗi lịch sử: ${linked.map(s => s.label).join('; ')}`, 'research-small'));
      else {
        const link = node('a', 'Xem ở workspace Phân tích thủy văn'); link.href = '#hydro';
        detail.append(link);
      }
    }
  }

  const ready = load().catch(() => {});
  let counterQueued = false;
  for (const layer of [...Object.values(layers), ...Object.values(externalLayers).flat()]) {
    const refreshCount = () => {
      if (counterQueued) return;
      counterQueued = true;
      queueMicrotask(() => { counterQueued = false; updateCounter(); });
    };
    layer.getSource()?.on?.('change', refreshCount);
    layer.on?.('change:visible', refreshCount);
  }
  return {
    ready,
    getStations() { return catalog?.stations || []; },
    stationAt(event) { return map.forEachFeatureAtPixel(event.pixel, f => f.get('researchStation') || f.get('forecastStation') || null,
      { layerFilter: layer => [layers.stations, layers.anchors, layers.forecast].includes(layer), hitTolerance: 8 }); },
    setFrame(value) { frame = value; render(); updateCounter(); },
    setSelected(id) { selected = id || null; render(); },
    setShowAllStations,
    getShowAllStations() { return showAllStations; },
    setStationsVisible(visible) { layers.stations.setVisible(visible); layers.streaks.setVisible(visible); layers.anchors.setVisible(visible && layers.anchors.getVisible()); },
    syncLayerCheckbox(name, visible) { const box = layerCheckboxes.get(name); if (box) box.checked = Boolean(visible); },
    showStation(id) { const station = catalog?.stations.find(s => s.station_id === id); if (station) show(station); },
    async showStationHistory(id) {
      if (!catalog) {
        try { await load(); } catch { return; }
      }
      const station = catalog?.stations.find(s => s.station_id === id || s.source_codes?.includes(id));
      if (!station) return;
      setOpen(false);
      const gp = host.querySelector('.gate-review-panel'); if (gp) gp.hidden = true;
      const fp = host.querySelector('.feature-panel'); if (fp) fp.hidden = true;
      const mc = host.querySelector('.meteo-detail-card'); if (mc) mc.hidden = true;
      historyPanel.hidden = false;

      const closeBtn = node('button', 'Đóng'); closeBtn.type = 'button';
      closeBtn.addEventListener('click', () => { historyPanel.hidden = true; });
      const head = node('div', undefined, 'station-history-head');
      const titleWrap = node('div');
      titleWrap.append(
        node('h3', `Lịch sử trạm ${station.name}`),
        node('p', `${station.branch || 'Sông Tiền'}${station.chainage_km != null ? ` · km ${vi(station.chainage_km)} từ cửa` : ''}`, 'research-small'),
      );
      head.append(titleWrap, closeBtn);

      const statistic = node('select'); statistic.setAttribute('aria-label', 'Loại quan trắc');
      const stats = [...new Set((station.series || []).map(s => s.statistic))];
      statistic.append(...(stats.length ? stats : ['instantaneous_2hourly']).map(value => option(value, STATISTIC_TEXT[value] || value)));
      const from = node('input'); from.type = 'date'; from.setAttribute('aria-label', 'Từ ngày');
      const to = node('input'); to.type = 'date'; to.setAttribute('aria-label', 'Đến ngày');
      const filterBtn = node('button', 'Lọc'); filterBtn.type = 'button';
      const researchBtn = node('button', 'Hồ sơ nghiên cứu đầy đủ', 'secondary'); researchBtn.type = 'button';
      researchBtn.addEventListener('click', () => { historyPanel.hidden = true; show(station); });

      const controls = node('div', undefined, 'station-history-controls');
      const statLabel = node('label', 'Loại đo'); statLabel.append(statistic);
      const fromLabel = node('label', 'Từ ngày'); fromLabel.append(from);
      const toLabel = node('label', 'Đến ngày'); toLabel.append(to);
      controls.append(statLabel, fromLabel, toLabel, filterBtn);

      const output = node('div', undefined, 'research-history');
      const loadSeries = () => history(station, { statistic: statistic.value, source: '', date_from: from.value, date_to: to.value }, output);
      filterBtn.addEventListener('click', loadSeries);
      statistic.addEventListener('change', loadSeries);

      const footer = node('div', undefined, 'station-history-footer');
      footer.append(researchBtn);
      historyPanel.replaceChildren(head, controls, output, footer);
      loadSeries();
    },
    closePanel() { setOpen(false); },
    closeHistory() { historyPanel.hidden = true; },
    handleClick(event) {
      const feature = map.forEachFeatureAtPixel(event.pixel, f => f, { layerFilter: layer => Object.values(layers).includes(layer), hitTolerance: 6 });
      if (!feature) return false;
      // a daily observation marker drawn on top keeps its own popup
      const daily = map.forEachFeatureAtPixel(event.pixel, f => f, { layerFilter: layer => layer.getZIndex?.() === 28, hitTolerance: 6 });
      if (daily) return false;
      if (feature.get('survey')) showPoint(feature.get('survey'), 'survey');
      else if (feature.get('sourcePoint')) showPoint(feature.get('sourcePoint'), 'point');
      else return false;
      return true;
    },
  };
}
