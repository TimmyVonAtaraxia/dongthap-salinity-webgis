import { fmtSalinity, fmtEc } from '../shared/format.js';
import Map from 'ol/Map.js';
import View from 'ol/View.js';
import GeoJSON from 'ol/format/GeoJSON.js';
import TileLayer from 'ol/layer/Tile.js';
import VectorLayer from 'ol/layer/Vector.js';
import XYZ from 'ol/source/XYZ.js';
import Feature from 'ol/Feature.js';
import Point from 'ol/geom/Point.js';
import Polygon from 'ol/geom/Polygon.js';
import { getVectorContext } from 'ol/render.js';
import VectorSource from 'ol/source/Vector.js';
import { Circle, Fill, Stroke, Style, Text, RegularShape, Icon } from 'ol/style.js';
import { fromLonLat, toLonLat } from 'ol/proj.js';
import { defaults as controls, ScaleLine } from 'ol/control.js';
import { mapFeatures } from '../research-utils.js';
import { ecComparison } from '../shared/ec-scenario.js';
import { formatWater, advisoryColor, estuaryFitNote } from '../shared/simulation-display.js';
import { smoothRiverSegments, smoothCoordinates, riverRibbon } from './river-geometry.js';
import { createMapParticles, mapWindVector } from './map-particles.js';
import { inspectWaterPoint, validCoordinate } from './point-inspection.js';
import { cropAdvisories } from '../shared/water-advisory.js';
import { validPrediction } from '../shared/forecast-contract.js';
import { ecWarningLevel, splitGatedWaterways } from './gated-waterways.js';
import { createDailyStationsLayer, dailyObservationLines } from './daily-stations-layer.js';
import { createDailyStrictLayer, strictSegmentLabel, gateEstimateText, strictLegendItems, monthlyContextNotes } from './daily-strict-layer.js';
import Overlay from 'ol/Overlay.js';
import { node } from '../shared/ui.js';
import { createStationResearch } from './station-research.js';
import { createFeatureBar } from './feature-bar.js';
import { createGateReviewLayer } from './gate-review-layer.js';
import { createMeteoMapLayer, dailyWindForParticles } from './meteo-map-layer.js';
import { createStationDock } from './station-data-dock.js';
import { createStationDrawer } from './station-drawer.js';
import { createTideLayer } from './tide-layer.js';
import { todayIso } from '../shared/day-label.js';
import { workspaceAPI } from '../shared/workspace-api.js';
import { getCurrentRole } from '../auth/auth-service.js';
import { ROLE_PUBLIC } from '../auth/auth-roles.js';
import { stationReading, popupGroups, quantityLabel, frameMoment, stationPageUrl, STATION_ALIASES, resolveCatalogStation, seriesStatisticForObservationType, formatMonthlyLatestHeader, splitStationPickerGroups, isPresentationStation, stationOptionLabel, buildFocusMaskRings, SOVEREIGNTY_LABELS, SOVEREIGNTY_MIN_RESOLUTION } from './map-reading.js';

// Zero tangents keep every sampled point on its supplied vertex-to-vertex span.
// The ribbon, canal display and particles must follow the same constrained path.
const riverInterpolation = { tension: 0, samplesPerSpan: 12 };
const primaryStationLabels = new globalThis.Map([
  ['MRC_VN_019803', 'Tân Châu'],
  ['MRC_VN_019804', 'Mỹ Thuận'],
  ['MRC_VN_019805', 'Mỹ Tho'],
]);

// A single cached SVG label supplies rounded glass, a white keyline and a soft shadow.
function glassLabel(text, zIndex = 25) {
  const escaped = String(text).replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&apos;'}[char]));
  const context = document.createElement('canvas').getContext('2d');
  context.font = '600 12px Be Vietnam Pro, sans-serif';
  const width = Math.ceil(context.measureText(String(text)).width) + 24;
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${width + 24}" height="52"><defs><filter id="shadow" x="-30%" y="-60%" width="160%" height="220%"><feDropShadow dx="0" dy="4" stdDeviation="4" flood-color="#000" flood-opacity=".25"/></filter></defs><rect x="12" y="7" width="${width}" height="28" rx="14" fill="#0f172a" fill-opacity=".88" stroke="#fff" stroke-opacity=".22" filter="url(#shadow)"/><text x="${12 + width / 2}" y="25" text-anchor="middle" font-family="Be Vietnam Pro, sans-serif" font-size="12" font-weight="600" fill="#f8fafc">${escaped}</text></svg>`;
  return new Style({ image: new Icon({ src: `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`, anchor: [.5, 35 / 52], displacement: [0, 18] }), zIndex });
}

export function defaultMrcLayerVisible(mode, stationsEnabled = true) {
  return mode === 'month' && Boolean(stationsEnabled);
}

export function pointInspectionStations(frame, collection, showUnconfirmed = true) {
  if (frame?.mode === 'DAILY_STRICT') {
    return (frame.daily_station_observations || [])
      .filter(row => Array.isArray(row?.coordinate) && row.coordinate.length === 2 && row.coordinate.every(Number.isFinite))
      .map(row => ({
        type: 'Feature',
        geometry: { type: 'Point', coordinates: row.coordinate },
        properties: {
          site_code: row.station,
          site_name: row.name || String(row.station || '').replaceAll('_', ' '),
          last_observed_date: row.observation_date || frame.observation_date || null,
          latest_ec_mS_m: row.value_withheld ? null : row.ec_mS_m,
          value_withheld: Boolean(row.value_withheld),
          value_basis: row.value_basis || null,
          source_ids: row.source_ids || (row.source_id ? [row.source_id] : []),
          daily_row: true,
        },
      }));
  }
  return mapFeatures(collection, showUnconfirmed).features;
}

export function createResearchMap(target, { onSelect, onTileError }) {
  const token = name => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const warningColors = { safe: token('--ec-safe'), caution: token('--ec-caution'), risk: token('--ec-risk'), unknown: token('--ec-unknown') };
  const gateWarningColor = gate => warningColors[ecWarningLevel(gate?.simulated_outside_ec_mS_m, frame?.thresholds)];
  const source = new VectorSource(), boundarySource = new VectorSource(), focusMaskSource = new VectorSource(), gateSource = new VectorSource(), candidateSource = new VectorSource(), forecastSource = new VectorSource(), inspectSource = new VectorSource(), fieldSource = new VectorSource();
  const MAPTILER_KEY = (import.meta.env?.VITE_MAPTILER_KEY || '').trim();
  const MAPTILER_ATTR = '&copy; <a href="https://www.maptiler.com/copyright/" target="_blank" rel="noopener">MapTiler</a> &copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap contributors</a>';
  const maptilerTile = (style, ext = 'png') => new XYZ({
    url: `https://api.maptiler.com/maps/${style}/256/{z}/{x}/{y}@2x.${ext}?key=${encodeURIComponent(MAPTILER_KEY)}`,
    tilePixelRatio: 2,
    crossOrigin: 'anonymous',
    maxZoom: 20,
    attributions: MAPTILER_ATTR,
  });
  const ESRI_ATTR = 'Tiles &copy; Esri — Source: Esri, Maxar, Earthstar Geographics, and the GIS User Community';
  const esriTile = (service, maxZoom = 19) => new XYZ({
    url: `https://server.arcgisonline.com/ArcGIS/rest/services/${service}/MapServer/tile/{z}/{y}/{x}`,
    crossOrigin: 'anonymous',
    maxZoom,
    attributions: ESRI_ATTR,
  });
  const tileSource = (theme = 'light') => {
    if (MAPTILER_KEY) {
      if (theme === 'satellite') return maptilerTile('hybrid', 'jpg');
      if (theme === 'dark') return maptilerTile('streets-v2-dark', 'png');
      if (theme === 'gray' || theme === 'positron') return maptilerTile('dataviz-light', 'png');
      return maptilerTile('streets-v2-light', 'png');
    }
    if (theme === 'satellite') return esriTile('World_Imagery', 19);
    if (theme === 'dark') return esriTile('Canvas/World_Dark_Gray_Base', 16);
    if (theme === 'gray' || theme === 'positron') return esriTile('Canvas/World_Light_Gray_Base', 16);
    return esriTile('World_Topo_Map', 19);
  };
  const labelSource = (theme = 'light') => {
    if (MAPTILER_KEY) return null;
    if (theme === 'satellite') return esriTile('Reference/World_Boundaries_and_Places', 19);
    if (theme === 'dark') return esriTile('Canvas/World_Dark_Gray_Reference', 16);
    if (theme === 'gray' || theme === 'positron') return esriTile('Canvas/World_Light_Gray_Reference', 16);
    return null;
  };
  let currentBaseTheme = 'light';
  let baseVisible = true;
  const base = new TileLayer({ source: tileSource(currentBaseTheme), className: 'simulation-base-tiles' });
  const baseLabels = new TileLayer({ visible: false, zIndex: 4, className: 'simulation-base-labels' });
  const focusMaskStyle = theme => new Style({
    fill: new Fill({
      color: (theme === 'dark' || theme === 'satellite') ? 'rgba(15, 23, 42, 0.38)' : 'rgba(241, 245, 249, 0.35)',
    }),
  });
  const focusMaskLayer = new VectorLayer({ source: focusMaskSource, style: focusMaskStyle(currentBaseTheme), zIndex: 5 });
  const sovereigntySource = new VectorSource({
    features: SOVEREIGNTY_LABELS.map(item => new Feature({
      geometry: new Point(fromLonLat([item.lon, item.lat])),
      label: item.text,
      kind: item.kind,
    })),
  });
  const sovereigntyStyle = theme => feature => {
    const dark = theme === 'dark' || theme === 'satellite';
    const isSea = feature.get('kind') === 'sea';
    return new Style({
      text: new Text({
        text: feature.get('label'),
        font: isSea ? 'italic 600 13px "Be Vietnam Pro", system-ui, sans-serif' : '600 12px "Be Vietnam Pro", system-ui, sans-serif',
        textAlign: 'center',
        fill: new Fill({ color: dark ? (isSea ? '#bae6fd' : '#f8fafc') : (isSea ? '#0c4a6e' : '#0f172a') }),
        backgroundFill: new Fill({ color: dark ? 'rgba(15, 23, 42, 0.92)' : 'rgba(241, 245, 249, 0.96)' }),
        backgroundStroke: new Stroke({ color: dark ? 'rgba(148, 163, 184, 0.5)' : 'rgba(15, 118, 110, 0.45)', width: 1 }),
        padding: [5, 10, 5, 10],
        overflow: true,
      }),
    });
  };
  const sovereigntyLayer = new VectorLayer({
    source: sovereigntySource,
    style: sovereigntyStyle(currentBaseTheme),
    minResolution: SOVEREIGNTY_MIN_RESOLUTION,
    zIndex: 29,
    declutter: false,
  });
  let frame = null, corridor = null, displayUnit = 'salinity', selectedGate = null, intakeGate = null, disposed = false;
  let mapMode = 'day', stationsLayerEnabled = true;
  let dailyWind = null, lastSmoothedSegments = [];
  let riverDirectionVisible = true, windDirectionVisible = false;
  let initialSimulationFit = false, hoveredSegment = null, hoveredGate = null, inspectedCoordinate = null;
  const riverSource = new VectorSource({ attributions: 'River geometry &copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a> · ODbL' }), canalSource = new VectorSource(), simulationGateSource = new VectorSource(), isoSource = new VectorSource();
  const referenceRiverSource = new VectorSource({ attributions: riverSource.getAttributions() });
  const referenceRiverLayer = new VectorLayer({ source: referenceRiverSource, visible: false,
    style: new Style({ stroke: new Stroke({ color: '#94a3b8', width: 2.5, lineDash: [3, 7] }) }) });
  const ribbonStyles = new globalThis.Map();
  function ribbonStyle(feature, resolution, band) {
    if (feature.get('status') === 'WITHHELD') return band === 0 ? null : new Style({
      stroke: new Stroke({ color: '#64748b', width: 4, lineDash: [7, 5] }) });
    const ec = feature.get('ec_mS_m'), key = Number(ec).toFixed(3);
    const zoom = Math.log2(156543.03392804097 / resolution);
    const scale = Math.min(1.4, Math.max(.85, 2 ** ((zoom - 10) * .08)));
    const widths = [(10 + 2 * Math.max(0, Math.min(1, zoom - 9))) * scale, 4.5 * scale];
    if (!ribbonStyles.has(key)) ribbonStyles.set(key, widths.map(width => new Style({ stroke: new Stroke({ color: warningColors[ecWarningLevel(ec, frame?.thresholds)], width, lineCap: 'round', lineJoin: 'round' }) })));
    const style = ribbonStyles.get(key)[band];
    style.getStroke().setWidth(widths[band]);
    return style;
  }
  // Opacity is applied once per complete canvas, avoiding darker round segment joints.
  // No black casing, and the main river never goes into the dashed canal layer.
  const riverDiffusion = new VectorLayer({ source: riverSource, className: 'river-water-diffusion', opacity: .25, updateWhileAnimating: true, updateWhileInteracting: true, style: (f, resolution) => ribbonStyle(f, resolution, 0) });
  const riverLayer = new VectorLayer({ source: riverSource, className: 'river-water-core', opacity: .78, updateWhileAnimating: true, updateWhileInteracting: true, style: (f, resolution) => ribbonStyle(f, resolution, 1) });
  const canalLayer = new VectorLayer({ source: canalSource, style: feature => {
    const inland = feature.get('branch_side') === 'beyond_gate';
    if (inland) return null;
    const gate = frame?.gates?.find(item => item.gate_code === feature.get('gate_code'));
    const active = selectedGate === feature.get('gate_code');
    const color = gateWarningColor(gate);
    return new Style({ stroke: new Stroke({ color, width: active ? 5 : 2.5, lineCap: 'round', lineJoin: 'round' }) });
  } });
  const simulationGates = new VectorLayer({ source: simulationGateSource, style: f => {
    const gate = f.get('gate');
    const active = [selectedGate, hoveredGate].includes(gate.gate_code);
    const radius = active ? 7 : 4.5;
    return new Style({ image: new Circle({ radius, fill: new Fill({ color: gateWarningColor(gate) }), stroke: new Stroke({ color: '#ffffff', width: active ? 2 : 1.5 }) }), zIndex: active ? 24 : 20 });
  } });
  const isoStyles = new globalThis.Map();
  const isoLayer = new VectorLayer({ source: isoSource, declutter: true, style: feature => {
    const text = `Ranh ${feature.get('salinity_g_l')} g/L · km ${Number(feature.get('chainage_km')).toFixed(1)}`;
    if (!isoStyles.has(text)) isoStyles.set(text, [new Style({ image: new RegularShape({ points: 3, radius: 7, rotation: Math.PI / 2, fill: new Fill({ color: '#facc15' }), stroke: new Stroke({ color: '#fff', width: 2 }) }), zIndex: 22 }), glassLabel(text)]);
    return isoStyles.get(text);
  } });
  let selected = null, collection = { type: 'FeatureCollection', features: [] }, showUnconfirmed = false, forecastResult = null;
  const formatter = new GeoJSON(), cache = new globalThis.Map();
  const options = { dataProjection: 'EPSG:4326', featureProjection: 'EPSG:3857' };
  const boundaries = new VectorLayer({ source: boundarySource, style: new Style({ stroke: new Stroke({ color: 'rgba(15,118,110,0.55)', width: 1.5, lineDash: [5, 4] }) }), zIndex: 6 });
  const stations = new VectorLayer({ source, visible: false, declutter: true, style(f) {
    const comparison = ecComparison(), ec = f.get('latest_ec_mS_m');
    const exceeds = comparison && Number.isFinite(ec) ? ec >= comparison.threshold : null;
    const stationLabel = primaryStationLabels.get(f.get('site_code')) || f.get('site_name');
    const compactWater = displayUnit === 'salinity' && Number.isFinite(ec)
      ? `${fmtSalinity(ec * 0.0064)} g/L ước tính`
      : formatWater(ec);
    const sampleDate = f.get('last_observed_date') || 'chưa có ngày';
    // In day mode the monthly sample (often years older) must not read as the value of the chosen day.
    const dayMode = frame ? frame.mode === 'DAILY_STRICT' : mapMode === 'day';
    const key = `${f.get('site_code')}:${f.get('site_code') === selected}:${f.get('assumed_crs')}:${exceeds}:${ec}:${sampleDate}:${displayUnit}:${dayMode}`;
    if (!cache.has(key)) {
      const active = f.get('site_code') === selected;
      const color = dayMode ? '#94a3b8' : exceeds === true ? '#c44d39' : exceeds === false ? '#087f78' : f.get('assumed_crs') ? '#647985' : '#097c78';
      cache.set(key, [new Style({
        image: new Circle({ radius: active ? 9 : primaryStationLabels.has(f.get('site_code')) ? 6.5 : 5.5, fill: new Fill({ color }), stroke: new Stroke({ color: '#ffffff', width: 2.2, lineDash: f.get('assumed_crs') ? [3, 2] : undefined }) }), zIndex: active ? 24 : 21,
      }), ...(primaryStationLabels.has(f.get('site_code')) && !dayMode ? [glassLabel(`${stationLabel} · Mẫu ${sampleDate}: ${compactWater}`, active ? 28 : 26)] : [])]);
    }
    return cache.get(key);
  } });
  const fieldLayer = new VectorLayer({ source: fieldSource, style: new Style({
    image: new RegularShape({ points: 3, radius: 8, rotation: Math.PI,
      fill: new Fill({ color: '#9a4bb5' }), stroke: new Stroke({ color: '#fff', width: 2 }) }), zIndex: 27,
  }) });
  const gates = new VectorLayer({ source: gateSource, visible: false, style: new Style({ image: new Circle({ radius: 4.5, fill: new Fill({ color: warningColors.unknown }), stroke: new Stroke({ color: '#fff', width: 1.5 }) }) }) });
  const candidates = new VectorLayer({ source: candidateSource, style: new Style({ stroke: new Stroke({ color: '#7560a7', width: 2, lineDash: [6, 5] }) }) });
  const inspection = new VectorLayer({ source: inspectSource, style: new Style({
    image: new Circle({ radius: 7, fill: new Fill({ color: '#0e7490' }), stroke: new Stroke({ color: '#fff', width: 2 }) }),
    stroke: new Stroke({ color: '#e0f2fe', width: 2, lineDash: [6, 5] }), zIndex: 30,
  }) });
  const forecastLayer = new VectorLayer({ source: forecastSource, style(f) {
    return new Style({ image: new Circle({ radius: 13, fill: new Fill({ color: 'rgba(54,105,191,.16)' }), stroke: new Stroke({ color: '#3669bf', width: 3 }) }), text: new Text({ text: `Dự báo ${f.get('target_month')}: ${formatWater(f.get('predicted_ec_mS_m'), displayUnit)}`, offsetY: 27, font: '600 13px Be Vietnam Pro', fill: new Fill({ color: '#234d90' }), backgroundFill: new Fill({ color: '#fff' }), padding: [4, 6, 4, 6], stroke: new Stroke({ color: '#fff', width: 3 }) }), zIndex: 15 });
  } });
  function hasRenderableSize() { return !disposed && target.clientWidth > 0 && target.clientHeight > 0 && !target.closest('[hidden]'); }
  const map = new Map({ layers: [base, baseLabels, focusMaskLayer, boundaries, referenceRiverLayer, canalLayer, riverDiffusion, riverLayer, candidates, gates, simulationGates, stations, fieldLayer, forecastLayer, isoLayer, sovereigntyLayer, inspection], controls: controls({ rotate: false, attributionOptions: { collapsible: false } }).extend([new ScaleLine()]),
    view: new View({ center: fromLonLat([105.8, 10.45]), zoom: 8.7, minZoom: 5, maxZoom: 18, enableRotation: false }) });
  function ensureMapMounted() {
    if (!hasRenderableSize()) {
      if (map.getTarget()) map.setTarget(undefined);
      return false;
    }
    if (map.getTarget() !== target) map.setTarget(target);
    map.updateSize();
    return true;
  }
  ensureMapMounted();
  if (onTileError) base.getSource().on('tileloaderror', onTileError);
  const canvases = ['river', 'wind'].map(kind => {
    const canvas = document.createElement('canvas'); canvas.className = `map-particle-canvas map-particles-${kind}`; canvas.setAttribute('aria-hidden','true');
    Object.assign(canvas.style,{ position:'absolute', inset:'0', width:'100%', height:'100%', pointerEvents:'none', zIndex: kind === 'river' ? '3' : '2' }); target.append(canvas); return canvas;
  });
  let lastHaloRender = 0;
  const particles = createMapParticles({ riverCanvas: canvases[0], windCanvas: canvases[1], project: coordinate => map.getPixelFromCoordinate(fromLonLat(coordinate)), isVisible: () => !disposed && !document.hidden && !document.getElementById('observations')?.hidden,
    onFrame: time => {
      const needsHalo = isoSource.getFeatures().length > 0 || (simulationGates.getVisible() && Boolean(selectedGate || hoveredGate));
      if (needsHalo && hasRenderableSize() && time - lastHaloRender > 65) {
        lastHaloRender = time;
        map.render();
      }
    } });
  particles.start();
  particles.setVisible({ wind: windDirectionVisible });
  function updateDirectionStatus() {
    const status = document.getElementById('mapDirectionStatus');
    const riverRow = document.getElementById('mapRiverDirectionStatus');
    const windRow = document.getElementById('mapWindDirectionStatus');
    const windArrow = document.getElementById('mapWindDirectionArrow');
    const windText = document.getElementById('mapWindDirectionText');
    if (!status || !riverRow || !windRow || !windArrow || !windText) return;
    riverRow.hidden = !riverDirectionVisible || !frame?.river_segments?.some(p => Number.isFinite(p.properties?.ec_mS_m));
    const vector = (!frame?.observation_date && windDirectionVisible && frame) ? mapWindVector(frame.wind, frame.year_month) : null;
    windRow.hidden = !vector;
    windArrow.hidden = !vector;
    status.hidden = riverRow.hidden && windRow.hidden;
    if (!vector) return;
    const heading = (Math.atan2(vector.x, -vector.y) * 180 / Math.PI + 360) % 360;
    windArrow.style.transform = `rotate(${heading}deg)`;
    const directions = ['Bắc', 'Đông Bắc', 'Đông', 'Đông Nam', 'Nam', 'Tây Nam', 'Tây', 'Tây Bắc'];
    const toward = directions[Math.round(heading / 45) % 8];
    windText.textContent = vector.kind === 'SEASONAL_VECTOR_CLIMATOLOGY'
      ? `Gió ước tính theo mùa ${frame.year_month} đi về ${toward} · hướng điển hình từ ERA5 ${vector.referencePeriod}; không phải dự báo gió tháng này.`
      : `Gió vùng ${frame.year_month} đi về ${toward} · ${vector.speed.toFixed(1)} m/s · ERA5 tổng hợp tháng`;
  }
  map.on('movestart', () => particles.setMoving(true)); map.on('moveend', () => particles.setMoving(false));
  const dailyStations = createDailyStationsLayer(map, warningColors);
  const dailyStrict = createDailyStrictLayer(map, warningColors);
  const stationResearch = createStationResearch(map, target, {
    observations: [stations], day: [dailyStations.layer], interpolation: [dailyStrict.layer],
    gates: [gates, simulationGates],
  });
  const scene = target?.closest?.('.map-scene') || null;
  const gateReview = scene ? createGateReviewLayer(map, scene) : null;
  function syncParticles() {
    if (!frame) return;
    const effective = (!frame.wind && dailyWind) ? { ...frame, wind: dailyWind } : frame;
    particles.setFrame(effective, lastSmoothedSegments);
  }
  const meteoMap = scene ? createMeteoMapLayer(map, scene, {
    onData: payload => { dailyWind = dailyWindForParticles(payload); syncParticles(); },
  }) : null;
  const tideLayer = createTideLayer(workspaceAPI);
  map.addLayer(tideLayer.layer);
  // The EC colouring of gates is a monthly scenario; the default structure layer shows verification groups.
  if (gateReview) for (const layer of [gates, simulationGates]) layer.setVisible(false);
  let showAllStations = false;
  const readyStationIds = () => stationResearch.getStations().filter(isPresentationStation).map(s => s.station_id);
  function rebuildMapPicker(catalogStations = stationResearch.getStations()) {
    const picker = document.getElementById('mapStationPicker');
    if (!picker) return;
    const prev = picker.value || readingStation?.station_id || '';
    const blank = node('option', 'Chọn trạm trên bản đồ hoặc tại đây'); blank.value = '';
    picker.replaceChildren(blank);
    const { primary, secondary } = splitStationPickerGroups(catalogStations);
    const makeGroup = (label, list) => {
      const grp = node('optgroup'); grp.label = label;
      for (const station of list) {
        const dup = catalogStations.filter(o => o.name === station.name && o.branch === station.branch).length > 1;
        const opt = node('option', stationOptionLabel(station, dup));
        opt.value = station.station_id;
        grp.append(opt);
      }
      return grp;
    };
    if (primary.length) picker.append(makeGroup('Trạm đủ dữ liệu', primary));
    if (showAllStations && secondary.length) picker.append(makeGroup('Trạm ít dữ liệu & điểm bổ sung', secondary));
    if (prev && [...picker.options].some(o => o.value === prev)) picker.value = prev;
  }
  function applyStationScope(showAll) {
    showAllStations = Boolean(showAll);
    stationResearch.setShowAllStations?.(showAllStations);
    dailyStations.setAllowedStations(showAllStations ? null : readyStationIds(), readingStation?.station_id || null);
    rebuildMapPicker();
  }
  if (scene && target.ownerDocument?.querySelector) {
    createFeatureBar(target.ownerDocument, {
      setLayer(key, visible) {
        if (key === 'stations') {
          stationsLayerEnabled = Boolean(visible);
          dailyStations.layer.setVisible(stationsLayerEnabled);
          stationResearch.setStationsVisible?.(stationsLayerEnabled);
          if (mapMode === 'month') stations.setVisible(stationsLayerEnabled);
        }
        if (key === 'mrcStations') stations.setVisible(Boolean(visible));
        if (key === 'interpolation') { dailyStrict.layer.setVisible(visible); referenceRiverLayer.setVisible(visible && frame?.mode === 'DAILY_STRICT'); riverLayer.setVisible(visible); riverDiffusion.setVisible(visible); window.dispatchEvent(new CustomEvent('workspace:interpolation-visible', { detail: { visible } })); }
        if (key === 'gates') gateReview.layer.setVisible(visible);
        if (key === 'meteo') meteoMap?.setVisible(visible);
        if (key === 'tide') tideLayer.setVisible(visible);
        if (key === 'wind') { windDirectionVisible = Boolean(visible); particles.setVisible({ wind: windDirectionVisible }); meteoMap?.setWindVisible(windDirectionVisible); updateDirectionStatus(); }
        if (key === 'ecGates') for (const layer of [gates, simulationGates]) layer.setVisible(visible);
      },
      onGatesVisible() {},
      setStationScope: applyStationScope,
    });
  }
  function syncMrcLayerUi() {
    const visible = stations.getVisible();
    const mapCount = document.getElementById('mapCount');
    if (mapCount) mapCount.hidden = !visible;
    const mrcToggle = scene?.querySelector('[data-toggle="mrcStations"]');
    if (mrcToggle) mrcToggle.checked = visible;
    stationResearch.syncLayerCheckbox?.('observations', visible);
  }
  stations.on('change:visible', syncMrcLayerUi);
  syncMrcLayerUi();
  window.addEventListener('workspace:station-scope-changed', event => {
    const next = Boolean(event.detail?.showAll);
    if (next !== showAllStations) {
      showAllStations = next;
      dailyStations.setAllowedStations(showAllStations ? null : readyStationIds(), readingStation?.station_id || null);
      rebuildMapPicker();
    }
  });
  const readingCard = node('section', undefined, 'map-reading-card'); readingCard.id = 'mapStationReading';
  readingCard.hidden = true; readingCard.setAttribute('aria-label', 'Giá trị tại trạm đang chọn'); readingCard.setAttribute('aria-live', 'polite');
  scene?.append(readingCard);
  let readingStation = null;
  let readingRequestId = 0;
  const allCache = new Map();
  let pendingDock = null;
  let stationDock = {
    show(id, viewedDay, options) { pendingDock = { id, viewedDay, options }; },
  };
  function formatLatestPopupValue(item) {
    if (item.status !== 'AVAILABLE' || !Number.isFinite(item.value)) {
      return item.status === 'WITHHELD' ? 'Nội bộ (cần đăng nhập)' : 'Chưa có số liệu';
    }
    const v = item.unit === 'g/L' ? fmtSalinity(Number(item.value)) : item.unit === 'mS/m' ? fmtEc(Number(item.value)) : Number(item.value).toLocaleString('vi-VN', { maximumFractionDigits: 2 });
    return `${v} ${item.unit || ''}`.trim();
  }
  function readStation(station, move = false) {
    if (!station) return;
    const gp = scene?.querySelector('.gate-review-panel'); if (gp) gp.hidden = true;
    const fp = scene?.querySelector('.feature-panel'); if (fp) fp.hidden = true;
    meteoMap?.closeDetail();
    stationResearch.closeHistory?.();
    stationResearch.closePanel?.();
    const sd = document.getElementById('stationDetails'); if (sd) sd.open = false;
    readingStation = station;
    stationResearch.setSelected?.(station.station_id);
    if (!showAllStations) dailyStations.setAllowedStations(readyStationIds(), station.station_id);
    if (stationDock.isOpen?.() && stationDock.getActiveId?.() !== station.station_id) {
      stationDock.show(station.station_id, frame?.observation_date, { scroll: false });
    }
    const reqId = ++readingRequestId;
    readingCard.hidden = false;
    window.dispatchEvent(new CustomEvent('workspace:active-station-changed', { detail: { station_id: station.station_id } }));
    const r = stationReading(station, frame, displayUnit);
    const close = node('button', 'Đóng', 'map-reading-close'); close.type = 'button';
    close.setAttribute('aria-label', 'Đóng thẻ trạm');
    close.addEventListener('click', () => {
      readingStation = null;
      readingCard.hidden = true;
      stationResearch.setSelected?.(null);
      window.dispatchEvent(new CustomEvent('workspace:active-station-changed', { detail: { station_id: null } }));
    });
    const headRow = node('div', undefined, 'map-reading-head');
    headRow.append(node('h3', r.name), close);
    const history = node('button', 'Xem chi tiết & chuỗi liên tục ↓', 'map-history-button'); history.type = 'button';
    history.addEventListener('click', () => stationDock.show(station.station_id, frame?.observation_date, { scroll: true }));
    const openPage = node('a', 'Mở trang trạm ↗', 'map-station-link');
    openPage.href = stationPageUrl(station.station_id, frame?.observation_date);
    openPage.target = '_blank'; openPage.rel = 'noopener';
    const openExplorer = node('button', 'Mở trong Kho dữ liệu', 'map-station-link'); openExplorer.type = 'button';
    openExplorer.addEventListener('click', () => {
      window.dispatchEvent(new CustomEvent('workspace:open-data-explorer', { detail: { station_id: station.station_id } }));
    });
    const actionsRow = node('div', undefined, 'map-reading-actions');
    actionsRow.append(openPage);
    if (getCurrentRole() !== ROLE_PUBLIC) actionsRow.append(openExplorer);
    const valueLine = node('div', undefined, 'map-reading-line');
    const badge = r.label && frame?.observation_date ? node('span', r.label, 'map-reading-badge') : null;
    const valueStrong = node('strong', frame?.observation_date ? r.value : 'Đang tải số liệu Near Real-time…', 'map-reading-value');
    const timeLine = node('p', frame?.observation_date ? r.time : `Chế độ bối cảnh tháng ${frame?.year_month || ''} · hiển thị số đo gần nhất & thời tiết hiện tại`);
    valueLine.append(valueStrong, ...(badge ? [badge] : []));
    valueLine.title = r.tooltip;
    const metaParts = [];
    if (station.chainage_km != null) metaParts.push(`Vị trí tuyến: ${Number(station.chainage_km).toLocaleString('vi-VN', { maximumFractionDigits: 1 })} km từ cửa sông`);
    if (station.branch) metaParts.push(station.branch);
    const metaLine = metaParts.length ? node('p', metaParts.join(' · '), 'subtle') : null;
    const box = node('div', 'Đang đọc độ mặn, RF, triều & khí tượng…', 'map-reading-all');
    const level = Number.isFinite(r.row?.ec_mS_m) ? ecWarningLevel(r.row.ec_mS_m, frame?.thresholds) : 'unknown';
    valueStrong.dataset.level = level;
    const charts = createStationDrawer({
      api: workspaceAPI, stationId: station.station_id, anchor: frame?.observation_date || todayIso(),
      statistic: seriesStatisticForObservationType(frame?.observation_type) || 'at_07h',
      internal: getCurrentRole() !== ROLE_PUBLIC, unit: displayUnit,
      level: salinity => ecWarningLevel(salinity / 0.0064, frame?.thresholds),
    });
    const allValues = node('details', undefined, 'drawer-all'); allValues.append(node('summary', 'Tất cả số liệu'),
      ...(metaLine ? [metaLine] : []), ...(r.note ? [node('p', r.note)] : []), box, history);
    const place_line = [station.branch, station.chainage_km != null ? `${Number(station.chainage_km).toLocaleString('vi-VN', { maximumFractionDigits: 1 })} km từ cửa sông` : null].filter(Boolean).join(' · ');
    // With a chosen day the card below shows measured and forecast side by side; the monthly context keeps its single line.
    readingCard.replaceChildren(headRow, ...(place_line ? [node('p', place_line, 'subtle')] : []), ...(frame?.observation_date ? [] : [valueLine, timeLine]),
      charts, actionsRow, allValues,
      ...(r.row?.converted_from_g_l && displayUnit === 'ec' ? [node('small', 'EC ước tính từ độ mặn theo hệ số 0,0064 g/L trên 1 mS/m; không phải phép đo EC trực tiếp.')] : []));
    readingCard.scrollTop = 0;
    stationDock.show(station.station_id, frame?.observation_date, { scroll: false });
    const day = frame?.observation_date;
    const authTag = sessionStorage.getItem('webgis.access_token') ? 'in' : 'out';
    if (day && station.station_id) {
      const statistic = seriesStatisticForObservationType(frame?.observation_type);
      const key = `${station.station_id}|${day}|${statistic}|${authTag}`;
      const loaded = allCache.get(key) || workspaceAPI(`/station-research/stations/${encodeURIComponent(station.station_id)}/series?${new URLSearchParams({ vars: 'all', date_from: day, date_to: day, resolution: 'day', statistic })}`, { timeoutMs: 60_000 });
      allCache.set(key, loaded);
      loaded.then(result => {
        if (readingStation !== station || reqId !== readingRequestId) return;
        const groups = popupGroups(result, r.row?.value_withheld ? null : r.row?.ec_mS_m, { row: r.row, frame, unit: displayUnit, source: r.source });
        if (!groups.length) { box.textContent = 'Chưa có số liệu nào của trạm cho ngày này.'; return; }
        box.replaceChildren(...groups.flatMap(g => [node('h4', g.label), ...g.rows.map(row => {
          const line = node('div', undefined, 'map-reading-row'); line.append(node('span', row.label), node('strong', row.text));
          if (row.source) line.title = row.source;
          return line;
        })]));
      }).catch(error => { allCache.delete(key); if (readingStation === station && reqId === readingRequestId) box.textContent = `Chưa đọc được các đại lượng: ${error.message}`; });
    } else if (station.station_id) {
      const key = `${station.station_id}|latest|${authTag}`;
      const loaded = allCache.get(key) || workspaceAPI(`/station-research/stations/${encodeURIComponent(station.station_id)}/latest`, { timeoutMs: 60_000 });
      allCache.set(key, loaded);
      loaded.then(latest => {
        if (readingStation !== station || reqId !== readingRequestId) return;
        const header = formatMonthlyLatestHeader(latest, displayUnit);
        valueStrong.textContent = header.value;
        valueStrong.dataset.level = 'unknown';
        if (header.time) timeLine.textContent = header.time;
        valueLine.querySelector('.map-reading-badge')?.remove();
        if (header.badge) valueLine.append(node('span', header.badge, 'map-reading-badge'));
        const groups = latest.groups || [];
        if (!groups.length) { box.textContent = 'Chưa có số liệu tổng hợp.'; return; }
        box.replaceChildren(...groups.flatMap(g => [node('h4', g.label), ...g.items.map(item => {
          const line = node('div', undefined, 'map-reading-row');
          line.append(node('span', item.label), node('strong', formatLatestPopupValue(item)));
          if (item.source || item.time) line.title = `${item.time || ''} · ${item.source || ''}`.trim();
          return line;
        })]));
      }).catch(error => { allCache.delete(key); if (readingStation === station && reqId === readingRequestId) box.textContent = `Chưa đọc được số liệu tổng hợp: ${error.message}`; });
    }
    const picker = document.getElementById('mapStationPicker'); if (picker) picker.value = station.station_id;
    const place = station.location || station.display_location;
    if (move && place) map.getView().animate({ center: fromLonLat([place.lon, place.lat]), zoom: Math.max(11.5, map.getView().getZoom()), duration: 350 });
  }
  stationResearch.ready?.then(() => {
    const catalogStations = stationResearch.getStations();
    stationDock = createStationDock(document.getElementById('stationDock'), catalogStations);
    if (pendingDock) {
      stationDock.show(pendingDock.id, pendingDock.viewedDay, pendingDock.options);
      pendingDock = null;
    }
    dailyStations.setStationNames(catalogStations.map(s => [s.station_id, s.name]));
    applyStationScope(false);
    const counter = document.getElementById('mapCatalogCount'); if (counter) { counter.classList.remove('map-counter'); document.getElementById('featureDrawer')?.append(counter); }
    window.dispatchEvent(new CustomEvent('workspace:catalog-stations-ready', { detail: { stations: catalogStations } }));
  });
  window.addEventListener('workspace:read-station', event => {
    const open = () => {
      const resolved = resolveCatalogStation(event.detail?.station_id, stationResearch.getStations());
      if (resolved) readStation(resolved, true);
    };
    if (stationResearch.getStations().length) open();
    else stationResearch.ready?.then(open);
  });
  window.addEventListener('workspace:map-quantity', event => {
    if (!['ec', 'salinity'].includes(event.detail.key)) readingCard.hidden = true;
  });
  const rasterSource = new VectorSource();
  const rasterLayer = new VectorLayer({ source: rasterSource, zIndex: 26, style: new Style({ image: new RegularShape({
    points: 4, angle: 0, radius: 8, fill: new Fill({ color: '#7c3aed' }), stroke: new Stroke({ color: '#fff', width: 2 }),
  }) }) });
  map.addLayer(rasterLayer);
  const dailyPopup = node('div', undefined, 'daily-station-popup');
  const dailyOverlay = new Overlay({ element: dailyPopup, positioning: 'bottom-center', offset: [0, -12], autoPan: true });
  map.addOverlay(dailyOverlay);
  map.on('singleclick', event => {
    dailyOverlay.setPosition(undefined);
    if (gateReview?.handleClick(event)) return;
    // Unified station check across ALL layers (daily, catalog, base MRC, non-offshore meteo) in BOTH Daily & Monthly modes
    const daily = map.forEachFeatureAtPixel(event.pixel, f => f.get('dailyObservation'), { layerFilter: l => l === dailyStations.layer, hitTolerance: 8 });
    const research = stationResearch.stationAt?.(event);
    const base = map.forEachFeatureAtPixel(event.pixel, f => f, { layerFilter: l => l === stations && stations.getVisible(), hitTolerance: 8 });
    const meteoHit = meteoMap?.stationAt?.(event);
    const meteoStationCode = meteoHit && meteoHit.station_code !== 'CUA_TIEU_OFFSHORE' ? meteoHit.station_code : null;
    const rawId = daily?.station || research?.station_id || base?.get('site_code') || meteoStationCode;
    if (rawId) {
      const catalogList = stationResearch.getStations();
      const resolved = resolveCatalogStation(rawId, catalogList);
      if (resolved) {
        selectSimulationGate(null, false);
        readStation(resolved);
        return;
      }
      if (!String(rawId).startsWith('RIA2_') && !catalogList.length) {
        selectSimulationGate(null, false);
        readStation({
          station_id: STATION_ALIASES[rawId] || rawId,
          name: base?.get('site_name') || daily?.name || meteoHit?.station_name || rawId,
          branch: null,
        });
        return;
      }
      if (base?.get('site_code')) {
        selectSimulationGate(null, false);
        readingStation = null;
        readingCard.hidden = true;
        onSelect(base.get('site_code'));
        return;
      }
    }
    if (meteoMap?.handleClick(event)) { readingStation = null; readingCard.hidden = true; return; }
    if (stationResearch.handleClick(event)) return;
    const point = map.forEachFeatureAtPixel(event.pixel, feature => feature,
      { layerFilter: layer => [dailyStations.layer, rasterLayer].includes(layer), hitTolerance: 8 });
    if (point) {
      selectSimulationGate(null, false);
      const raster = point.get('rasterPoint');
      const row = raster || point.get('dailyObservation');
      const close = node('button', 'Đóng');
      close.type = 'button';
      close.addEventListener('click', () => { dailyOverlay.setPosition(undefined); target.focus({ preventScroll: true }); });
      dailyPopup.replaceChildren(node('strong', row.station.replaceAll('_', ' ')), close,
        ...(raster ? [node('div', `${raster.salinity_psu.toLocaleString('vi-VN', { maximumFractionDigits: 2 })} PSU · ${formatWater(row.ec_mS_m)} quy đổi`),
          node('small', 'Độ mặn mô hình hóa · Zenodo 20003854')]
          : dailyObservationLines(row, frame, displayUnit).map((text, index) => node(index ? 'small' : 'div', text))));
      dailyOverlay.setPosition(point.getGeometry().getCoordinates());
      close.focus({ preventScroll: true });
      return;
    }
    const waterwayPicker = document.getElementById('simulationWaterwayPicker'); if (waterwayPicker) waterwayPicker.value = '';
    const found = map.forEachFeatureAtPixel(event.pixel, f => f, { layerFilter: l => l === simulationGates, hitTolerance: 10 });
    if (found) { selectSimulationGate(found.get('gate').gate_code, false); return; }
    const branch = map.forEachFeatureAtPixel(event.pixel, f => f, { layerFilter: l => l === canalLayer, hitTolerance: 8 });
    if (branch?.get('gate_code')) { selectSimulationGate(branch.get('gate_code'), false); return; }
    const station = map.forEachFeatureAtPixel(event.pixel, f => f, { layerFilter: l => l === stations && stations.getVisible(), hitTolerance: 7 });
    if (station) { selectSimulationGate(null, false); onSelect(station.get('site_code')); return; }
    selectSimulationGate(null, false);
    inspectedCoordinate = toLonLat(event.coordinate);
    window.dispatchEvent(new CustomEvent('workspace:field-point-selected', { detail: { coordinate: inspectedCoordinate } }));
    renderPointCard();
    document.getElementById('simulationGateCard')?.focus({ preventScroll: true });
  });
  const toolbar = target.parentElement.querySelector('.map-toolbar');
  const observer = new ResizeObserver(() => {
    if (toolbar) target.parentElement.style.setProperty('--map-header-height', `${toolbar.getBoundingClientRect().height}px`);
    if (ensureMapMounted()) particles.resize();
  });
  observer.observe(target);
  if (toolbar) observer.observe(toolbar);
  const riverTooltip = document.createElement('div'); riverTooltip.id = 'simulationRiverTooltip'; riverTooltip.className = 'simulation-river-tooltip'; riverTooltip.hidden = true; riverTooltip.setAttribute('role', 'status'); target.parentElement.append(riverTooltip);
  function updateRiverTooltip() {
    riverTooltip.hidden = !hoveredSegment;
    if (hoveredSegment) riverTooltip.textContent = `Sông Tiền · mô phỏng ${frame?.year_month || ''} · km ${hoveredSegment.get('chainage_start_km')}–${hoveredSegment.get('chainage_end_km')} · ${formatWater(hoveredSegment.get('ec_mS_m'), displayUnit, hoveredSegment.get('salinity_g_l'))}`;
  }
  function inspectRiver(event) {
    const gate = event.dragging ? null : map.forEachFeatureAtPixel(event.pixel, feature => feature, { layerFilter: layer => layer === simulationGates, hitTolerance: 5 });
    const nextHoveredGate = gate?.get('gate').gate_code || null;
    if (hoveredGate !== nextHoveredGate) { hoveredGate = nextHoveredGate; simulationGates.changed(); }
    hoveredSegment = map.forEachFeatureAtPixel(event.pixel, feature => feature, { layerFilter: layer => layer === riverLayer, hitTolerance: 8 }) || null; updateRiverTooltip();
    const strictPiece = frame?.mode === 'DAILY_STRICT' ? map.forEachFeatureAtPixel(event.pixel, feature => feature, { layerFilter: layer => layer === dailyStrict.layer, hitTolerance: 8 }) : null;
    if (strictPiece) {
      riverTooltip.hidden = false;
      const p = strictPiece.getProperties();
      const names = [p.left_anchor, p.right_anchor].filter(Boolean).map(a => a.name || a.station.replaceAll('_', ' '));
      riverTooltip.textContent = `${quantityLabel(displayUnit)} · ${frameMoment(frame)} · ${p.system_label || p.grit_name || 'Đoạn sông'} · ${p.ec_mS_m == null ? p.status === 'WITHHELD' ? 'Giá trị hạn chế công bố; chỉ hiển thị hình học' : 'Chưa có giá trị nội suy hợp lệ' : `${formatWater(p.ec_mS_m, displayUnit)} · nội suy ước lượng`}${names.length ? ` · giữa ${names.join(' và ')}` : ''}`;
    }
    const branch = map.forEachFeatureAtPixel(event.pixel, feature => feature, { layerFilter: layer => layer === canalLayer, hitTolerance: 8 });
    if (branch) {
      const gate = frame?.gates?.find(item => item.gate_code === branch.get('gate_code'));
      const inland = branch.get('branch_side') === 'beyond_gate';
      riverTooltip.hidden = false;
      riverTooltip.textContent = `${branch.get('name') || 'Kênh có cống'} · ${inland ? 'Sau cống: chưa có EC trong kênh' : gate ? `Từ sông tới cống: ${gateEstimateText(gate, displayUnit)}${gate.simulated_outside_ec_mS_m == null ? '' : ` · ${gate.advisory_label_vi || gate.advisory_label || 'Mức cảnh báo theo ngưỡng EC'}`}` : 'Chưa có EC mô phỏng cho tháng này'}`;
    }
    if (gate) {
      const item = gate.get('gate');
      riverTooltip.hidden = false;
      riverTooltip.textContent = `${item.gate_name || item.gate_code} · EC ngoài cống ${frame?.observation_date || frame?.year_month || ''}: ${gateEstimateText(item, displayUnit)}${item.simulated_outside_ec_mS_m == null ? '' : ` · ${item.advisory_label_vi || item.advisory_label || 'Mức cảnh báo EC chưa xác định'}`}`;
    }
    const station = map.forEachFeatureAtPixel(event.pixel, feature => feature, { layerFilter: layer => layer === stations && stations.getVisible(), hitTolerance: 14 });
    if (station) {
      if (frame?.observation_date) {
        const id = station.get('site_code');
        const descriptor = stationResearch.getStations().find(s => s.station_id === id || s.source_codes?.includes(id)) || {station_id:id, name:station.get('site_name')};
        const reading = stationReading(descriptor, frame, displayUnit);
        riverTooltip.hidden = false; riverTooltip.textContent = `${reading.name} · ${reading.value} · ${reading.time}`;
        return;
      }
      const name = `${station.get('site_code')} ${station.get('site_name')}`.normalize('NFD').replace(/[\u0300-\u036f]/g,'').replace(/[^a-z]/gi,'').toLowerCase();
      const value = name.includes('tanchau') ? frame?.inputs?.tan_chau_ec_mS_m : name.includes('mythuan') ? frame?.inputs?.my_thuan_ec_mS_m : name.includes('mytho') ? frame?.inputs?.my_tho_ec_mS_m : null;
      riverTooltip.hidden = false; riverTooltip.textContent = `${station.get('site_name')} · Mẫu nguồn ${station.get('last_observed_date') || 'chưa rõ ngày'}: ${formatWater(station.get('latest_ec_mS_m'), displayUnit)}${value == null ? '' : ` · Đầu vào mô phỏng ${frame.year_month}: ${formatWater(value,displayUnit)}`}`;
    }
    const field = map.forEachFeatureAtPixel(event.pixel, feature => feature, { layerFilter: layer => layer === fieldLayer, hitTolerance: 9 });
    if (field) {
      riverTooltip.hidden = false;
      riverTooltip.textContent = `Số đo thực địa đã duyệt · ${field.get('observed_at')} · ${formatWater(field.get('ec_mS_m'), displayUnit)} · không phải dữ liệu MRC`;
    }
  }
  let hoverRaf = 0, pendingHoverEvent = null;
  const scheduleInspectRiver = event => {
    pendingHoverEvent = event;
    if (hoverRaf) return;
    hoverRaf = requestAnimationFrame(() => {
      hoverRaf = 0;
      if (pendingHoverEvent && !disposed) inspectRiver(pendingHoverEvent);
    });
  };
  map.on('pointermove', scheduleInspectRiver); map.on('singleclick', inspectRiver);
  const clearGateHover = () => { if (hoveredGate) { hoveredGate = null; simulationGates.changed(); } };
  target.addEventListener('pointerleave', clearGateHover);
  map.getView().on('change:resolution', () => simulationGates.changed());
  function fitMap() {
    if (!ensureMapMounted()) return;
    const dailySource=frame?.mode==='DAILY_STRICT' ? dailyStrict.layer.getSource() : null;
    const extent = dailySource?.getFeatures().length ? dailySource.getExtent() : riverSource.getFeatures().length ? riverSource.getExtent() : boundarySource.getFeatures().length ? boundarySource.getExtent() : source.getExtent();
    const size = map.getSize() || [1000, 900], mobile = size[0] < 700;
    const dockHeight = document.getElementById('simulationTimeline')?.getBoundingClientRect().height || 255;
    // wide side padding: the three main stations carry labels about 260 px wide that are centred on the station, so edge stations must stay inside the map
    const side = mobile ? 40 : Math.min(150, size[0] * 0.12);
    const desired = [50, side, dockHeight + 35, side];
    // Keep a usable viewport even when an embedding panel is shorter than its overlays.
    const scale = Math.min(1, Math.max(0, size[1] - 150) / (desired[0] + desired[2]));
    const padding = [desired[0] * scale, desired[1], desired[2] * scale, desired[3]];
    if (extent.every(Number.isFinite)) map.getView().fit(extent, { padding, maxZoom: 10, duration: 200 });
  }
  function renderPointCard() {
    const card = document.getElementById('simulationGateCard');
    if (!card || !inspectedCoordinate) return;
    card.setAttribute('aria-label', 'Tra cứu nguồn nước sông lân cận điểm chọn');
    inspectSource.clear(); card.replaceChildren(); card.hidden = false;
    const add = (tag, text, className) => { const element = document.createElement(tag); element.textContent = text; if (className) element.className = className; card.append(element); return element; };
    const close = add('button', '✕', 'simulation-gate-close');
    close.type = 'button'; close.setAttribute('aria-label', 'Đóng phiếu tra cứu nguồn nước');
    close.addEventListener('click', () => { inspectedCoordinate = null; inspectSource.clear(); card.hidden = true; target.focus({ preventScroll: true }); });
    add('span', 'TRA CỨU NGUỒN NƯỚC LÂN CẬN', 'tag');
    add('h3', `Điểm chọn ${inspectedCoordinate[1].toFixed(4)}°B, ${inspectedCoordinate[0].toFixed(4)}°Đ`, 'simulation-gate-heading');
    const context = inspectWaterPoint(inspectedCoordinate, frame, pointInspectionStations(frame, collection, showUnconfirmed));
    if (!context) {
      add('p', 'Chưa có khung mô phỏng phù hợp. Hãy chọn tháng hoặc thử tải lại trên dòng thời gian.', 'inspect-context-note');
      return;
    }
    const { river, gate, station } = context, properties = river.segment.properties || {};
    const connectors = [river.coordinate, gate?.coordinate].filter(Boolean).map(coordinate => ({ type: 'Feature', properties: {}, geometry: { type: 'LineString', coordinates: [inspectedCoordinate, coordinate] } }));
    connectors.push({ type: 'Feature', properties: {}, geometry: { type: 'Point', coordinates: inspectedCoordinate } });
    inspectSource.addFeatures(formatter.readFeatures({ type: 'FeatureCollection', features: connectors }, options));
    const water = add('div', '', 'inspect-water-highlight');
    const strict = frame.mode === 'DAILY_STRICT';
    const label = document.createElement('small'); label.textContent = `${strict ? frame.delivery_kind === 'FUTURE_FORECAST' ? 'DỰ BÁO TƯƠNG LAI · ĐOẠN TUYẾN LÂN CẬN' : 'THỰC ĐO / BỔ KHUYẾT · ĐOẠN TUYẾN LÂN CẬN' : 'BỐI CẢNH THÁNG · ĐOẠN SÔNG LÂN CẬN'} · ${frame.observation_date || context.yearMonth}`;
    const value = document.createElement('strong'); value.textContent = properties.ec_mS_m == null ? 'Không có giá trị' : formatWater(properties.ec_mS_m, displayUnit, properties.salinity_g_l);
    water.append(label, value);
    if (strict) {
      const anchors = [properties.left_anchor, properties.right_anchor]
        .filter(Boolean)
        .map(anchor => anchor.name || String(anchor.station || '').replaceAll('_', ' '));
      add('p', `Cách tuyến ${river.distanceKm.toFixed(2)} km${properties.system_label || properties.grit_name ? ` · ${properties.system_label || properties.grit_name}` : ''}${Number.isFinite(properties.chainage_km) ? ` · km ${Number(properties.chainage_km).toFixed(2)}` : ''}${anchors.length ? ` · giữa ${anchors.join(' và ')}` : ''}`);
      const techDetails = document.createElement('details');
      techDetails.className = 'inspect-tech-details';
      const techSummary = document.createElement('summary');
      techSummary.textContent = 'Chi tiết kỹ thuật đoạn sông';
      const techBody = document.createElement('p');
      techBody.textContent = strictSegmentLabel(properties, displayUnit);
      techBody.className = 'inspect-context-note';
      techDetails.append(techSummary, techBody);
      card.append(techDetails);
    } else add('p', `Cách trục Sông Tiền ${river.distanceKm.toFixed(2)} km · Đoạn km ${properties.chainage_start_km ?? '—'}–${properties.chainage_end_km ?? '—'}`);
    if (gate) add('p', `Cống gần nhất: ${gate.item.gate_name || gate.item.name || gate.item.gate_code} · ${gate.distanceKm.toFixed(2)} km`);
    if (station) {
      const site = station.item.properties || {};
      const stationTitle = (site.daily_row && resolveCatalogStation(site.site_code, stationResearch.getStations())?.name) || site.site_name || site.site_code;
      add('p', `Trạm gần nhất: ${stationTitle} · ${station.distanceKm.toFixed(2)} km${site.assumed_crs ? ' · tọa độ tham khảo, CRS chưa xác nhận' : ''}`);
      if (site.daily_row) {
        const valueText = site.value_withheld ? 'giá trị hạn chế công bố' : formatWater(site.latest_ec_mS_m, displayUnit);
        const basisText = ['MODEL', 'INTERPOLATED_FORECAST'].includes(site.value_basis) ? ' · mô hình / dự báo' : '';
        add('p', `Số liệu trạm (${site.last_observed_date || 'ngày đang xem'}): ${valueText}${basisText}.`, 'inspect-context-note');
      } else {
        add('p', `Quan trắc trạm ${site.last_observed_date || 'chưa rõ ngày'}: ${formatWater(site.latest_ec_mS_m, displayUnit)}. Đây là kỳ đo riêng của trạm.`, 'inspect-context-note');
      }
    } else if (!strict) add('p', 'Chưa có trạm có tọa độ trong lớp đang hiển thị.');
    add('p', 'Giá trị nội suy trên tuyến sông (khoảng cách đường chim bay), chưa phải số đo tại điểm chọn hay sau cống.', 'inspect-context-note');
    const fitNote = estuaryFitNote(frame);
    if (fitNote) add('p', fitNote, 'inspect-context-note');
    if (river.distanceKm > 12) add('p', 'Điểm chọn cách trục sông trên 12 km. Nước nội đồng còn phụ thuộc kênh nhánh và vận hành cống; cần đo trực tiếp tại vị trí sử dụng.', 'inspect-distance-warning');
    add('h4', displayUnit === 'salinity' ? 'Đối chiếu ngưỡng theo cây trồng' : 'Đối chiếu ngưỡng EC theo cây trồng');
    const formatThreshold = ec => displayUnit === 'salinity'
      ? `${(Number(ec) * 0.0064).toLocaleString('vi-VN', { maximumFractionDigits: 2 })} g/L`
      : `${Number(ec).toLocaleString('vi-VN', { maximumFractionDigits: 0 })} mS/m`;
    const crops = add('div', '', 'inspect-crop-list');
    for (const item of cropAdvisories(properties.ec_mS_m)) {
      const row = document.createElement('div'); row.className = `inspect-crop-item crop-${item.status}`;
      const heading = document.createElement('strong'); heading.textContent = item.label;
      const limit = document.createElement('small'); limit.textContent = `Tham khảo ${formatThreshold(item.openBelowEc)} – ${formatThreshold(item.closeAboveEc)}`;
      const result = document.createElement('span'); result.textContent = item.text;
      row.append(heading, limit, result); crops.append(row);
    }
    add('p', 'Các ngưỡng chỉ để tham khảo; cần đo kiểm tại chỗ trước khi lấy nước.', 'inspect-context-note');
    if (gate) {
      const actions = add('div', '', 'simulation-card-actions');
      const button = document.createElement('button'); button.type = 'button'; button.textContent = `Xem cống gần nhất: ${gate.item.gate_name || gate.item.name || gate.item.gate_code} →`;
      button.addEventListener('click', () => selectSimulationGate(gate.item.gate_code, true)); actions.append(button);
    }
  }
  function renderGateCard() {
    if (inspectedCoordinate) { renderPointCard(); return; }
    const card = document.getElementById('simulationGateCard');
    if (!card) return;
    card.setAttribute('aria-label', 'Thông tin nhánh có cống');
    card.replaceChildren();
    const gate = frame?.gates?.find(item => item.gate_code === selectedGate);
    card.hidden = !gate;
    if (card.hidden) return;
    const add = (tag, text, className) => { const node = document.createElement(tag); node.textContent = text; if (className) node.className = className; card.append(node); return node; };
    if (!gate) return;
    const close = add('button', '✕', 'simulation-gate-close'); close.type = 'button'; close.setAttribute('aria-label', 'Đóng thông tin nhánh'); close.addEventListener('click', () => {
      const code = selectedGate; selectSimulationGate(null, false);
      const picker = document.getElementById('simulationGatePicker');
      const profileButton = [...document.querySelectorAll('button[data-gate-code]')].find(item => item.dataset.gateCode === code && item.getClientRects().length);
      const returnTarget = picker?.getClientRects().length ? picker : profileButton || document.getElementById('simulationWaterwayPicker') || target;
      returnTarget?.focus();
    });
    add('h3', gate.gate_name || gate.name || gate.gate_code, 'simulation-gate-heading');
    const linkedWaterways = (corridor?.corridor?.features || []).filter(feature => gate.canal_ids?.includes(feature.properties?.id)).map(feature => feature.properties.name).filter(Boolean);
    add('p', `${gate.gate_code} · ${gate.waterway_name || gate.waterway || gate.river_name || linkedWaterways.join(', ') || 'Chưa xác minh tên thủy vực'}`);
    if (Number.isFinite(gate.chainage_km)) add('p', `Vị trí chiếu lên trục sơ đồ tháng: km ${Number(gate.chainage_km).toFixed(1)} · cách trục ${Number(gate.distance_to_axis_km).toFixed(2)} km (chỉ là hình chiếu, không phải bằng chứng liên kết thủy lực)`);
    if (Number.isFinite(gate.route_chainage_km)) add('p', `Tuyến ${gate.route_id} · km ${Number(gate.route_chainage_km).toFixed(2)} từ cửa biển`);
    add('p', `Từ sông tới cống · ${frame.observation_date || `tháng ${frame.year_month}`}: ${gateEstimateText(gate, displayUnit)}`);
    add('p', `Liên kết cống – sông: ${gate.gate_link_status || 'chưa có hồ sơ'} · phía đo: ${gate.gate_measured_side || 'chưa rõ'}${gate.reconciliation?.status === 'PENDING' ? ` · đối soát mã cống: chờ duyệt${gate.reconciliation.proposed_counterpart ? ` (đề xuất ${gate.reconciliation.proposed_counterpart})` : ''}` : ''}`);
    if (gate.canal_ids?.length) add('p', gate.simulated_outside_ec_mS_m == null ? 'Nhánh kênh không tô màu vì cống chưa có ước tính EC phía sông.' : 'Tuyến màu chỉ kéo từ sông tới cống và dùng EC ước tính ngoài cống. Đoạn sau cống không tô màu vì chưa có EC nội kênh.');
    const advisory = add('p', gate.advisory_label_vi || gate.advisory_label || gate.advisory_code || gate.simulated_gate_state, 'simulation-advisory'); advisory.style.color = advisoryColor(gate);
    add('p', 'Giá trị EC ngoài cống chỉ có khi liên kết cống – sông đã được duyệt; chưa có số đo trong kênh sau cống. Mức cảnh báo dựa trên EC, không suy ra trạng thái đóng hoặc mở thực tế và không phát lệnh vận hành.');
    const fitNote = estuaryFitNote(frame);
    if (fitNote) add('p', fitNote, 'inspect-context-note');
  }
  function selectSimulationGate(code, focus = true, interaction) {
    const waterwayPicker = document.getElementById('simulationWaterwayPicker'); if (waterwayPicker) waterwayPicker.value = '';
    inspectedCoordinate = null; inspectSource.clear();
    const gate = frame?.gates?.find(item => item.gate_code === code);
    if (selectedGate !== code) { intakeGate = null; particles.setIntakeGate(null); }
    selectedGate = gate?.gate_code || null; simulationGates.changed(); canalLayer.changed(); renderGateCard();
    const picker = document.getElementById('simulationGatePicker'); if (picker) picker.value = selectedGate || '';
    window.dispatchEvent(new CustomEvent('workspace:simulation-gate-selected',{detail:{gate_code:selectedGate}}));
    if (gate && focus && ensureMapMounted()) { map.getView().animate({center:fromLonLat(gate.coordinates || gate.geometry.coordinates), zoom:Math.max(10,map.getView().getZoom()), duration:450}); if (interaction !== 'hover') document.getElementById('simulationGateCard')?.focus(); }
  }
  function setSimulationCorridor(value) {
    corridor = value; canalSource.clear();
    referenceRiverSource.clear();
    referenceRiverSource.addFeatures(formatter.readFeatures({ type: 'FeatureCollection', features:
      (value?.corridor?.features || []).filter(f => f.properties?.type === 'MAIN_RIVER') }, options));
    const branches = (value?.corridor?.features || value?.features || []).filter(feature => feature.properties?.type !== 'MAIN_RIVER');
    const smooth = feature => ({ ...feature, geometry: { ...feature.geometry, coordinates: smoothCoordinates(feature.geometry.coordinates, riverInterpolation) } });
    const features = branches.filter(feature => feature.geometry?.type === 'LineString').map(smooth);
    const displayed = splitGatedWaterways(branches).map(smooth);
    canalSource.addFeatures(formatter.readFeatures({ type: 'FeatureCollection', features: displayed }, options));
    particles.setCanals(features);
    const picker = document.getElementById('simulationWaterwayPicker');
    if (picker) {
      picker.replaceChildren();
      const prompt = document.createElement('option'); prompt.value = ''; prompt.textContent = 'Chọn kênh / nhánh'; picker.append(prompt);
      const selectable = features.filter(feature => feature.properties?.gate_code &&
        Number.isInteger(feature.properties.gate_path_index) &&
        feature.properties.gate_path_index > 0 &&
        feature.properties.gate_path_index < feature.geometry.coordinates.length - 1);
      selectable.forEach((feature, index) => {
        const option = document.createElement('option');
        option.value = String(index);
        const rawName = feature.properties?.name || feature.properties?.id || `Kênh ${index + 1}`;
        option.textContent = rawName.replace(/^Kênh mô phỏng\s*[-–—]\s*/i, 'Kênh ');
        picker.append(option);
      });
      picker.disabled = picker.options.length < 2;
      picker.onchange = () => {
        const selectedIndex = picker.value, selected = selectable[Number(selectedIndex)];
        if (!picker.value || !selected?.geometry?.coordinates?.length) return;
        selectSimulationGate(selected.properties?.gate_code, false);
        picker.value = selectedIndex;
        const coordinate = selected.geometry.coordinates[Math.floor(selected.geometry.coordinates.length / 2)].slice(0, 2);
        if (ensureMapMounted()) map.getView().animate({ center: fromLonLat(coordinate), zoom: Math.max(10, map.getView().getZoom()), duration: 450 });
        document.getElementById('simulationGateCard')?.focus({ preventScroll: true });
      };
    }
  }
  function setSimulationFrame(value) {
    dailyOverlay.setPosition(undefined);
    dailyStations.setFrame(value);
    dailyStrict.setFrame(value);
    stationResearch.setFrame(value);
    meteoMap?.setDay(value?.observation_date || (value?.year_month ? `${value.year_month}-15` : null));
    stations.changed();
    const frameLegend = document.getElementById('simulationFrameLegend');
    if (frameLegend) frameLegend.replaceChildren(...[...strictLegendItems(value), ...monthlyContextNotes(value)].map(text => node('li', text)));
    frame = value; intakeGate = null; hoveredSegment = null; hoveredGate = null; updateRiverTooltip(); riverSource.clear(); simulationGateSource.clear(); isoSource.clear(); isoStyles.clear(); canalLayer.changed();
    referenceRiverLayer.setVisible(frame?.mode === 'DAILY_STRICT' && dailyStrict.layer.getVisible());
    if (readingStation) readStation(readingStation);
    updateDirectionStatus();
    const smoothed = smoothRiverSegments(frame?.river_segments || [], riverInterpolation);
    // Subdivide only display geometry: particles retain the original 35 continuous paths.
    const ribbon = riverRibbon(smoothed.segments, 8, [frame?.thresholds?.open_below_ec_ms_m, frame?.thresholds?.close_at_or_above_ec_ms_m]);
    ribbonStyles.clear();
    riverSource.addFeatures(formatter.readFeatures({ type: 'FeatureCollection', features: ribbon }, options));
    lastSmoothedSegments = smoothed.segments.filter(p => Number.isFinite(p.properties?.ec_mS_m));
    syncParticles();
    for (const gate of frame?.gates || []) {
      if (!gate.canal_ids?.length) continue;
      const coordinates = gate.coordinates || gate.geometry?.coordinates;
      if (coordinates) simulationGateSource.addFeature(new Feature({ geometry: new Point(fromLonLat(coordinates)), gate }));
    }
    // The EC warning palette is driven by the selected thresholds. The former
    // 1/4 g/L isohaline markers are intentionally absent from this EC map.
    const picker = document.getElementById('simulationGatePicker');
    if (picker) {
      picker.disabled = !frame;
      picker.replaceChildren(); const prompt = document.createElement('option'); prompt.value = ''; prompt.textContent = 'Chọn cống để xem mô phỏng'; picker.append(prompt);
      for (const gate of frame?.gates || []) { const option = document.createElement('option'); option.value = gate.gate_code; option.textContent = `${gate.gate_name || gate.name || gate.gate_code} · ${gate.gate_code}`; picker.append(option); }
      picker.value = selectedGate || '';
      picker.onchange = () => selectSimulationGate(picker.value,true);
    }
    renderGateCard(); stations.changed();
    const waterwayPicker = document.getElementById('simulationWaterwayPicker');
    if (waterwayPicker) waterwayPicker.disabled = !frame?.gates?.length;
    if (frame && !initialSimulationFit && ensureMapMounted()) { fitMap(); initialSimulationFit = true; }
  }
  function setDisplayUnit(value) { displayUnit = value === 'salinity' ? 'salinity' : 'ec'; dailyStations.setUnit(displayUnit); if (readingStation) readStation(readingStation); cache.clear(); stations.changed(); isoLayer.changed(); forecastLayer.changed(); renderGateCard(); updateRiverTooltip(); }
  function resumeVisibleMap() { if (!document.hidden && ensureMapMounted()) { map.render(); particles.resize(); particles.start(); } }
  document.addEventListener('visibilitychange', resumeVisibleMap);
  const listeners = [
    ['workspace:simulation-corridor', event => setSimulationCorridor(event.detail)],
    ['workspace:display-simulation-frame', event => setSimulationFrame(event.detail)],
    ['workspace:simulation-unit', event => setDisplayUnit(event.detail?.unit)],
    ['workspace:select-simulation-gate', event => selectSimulationGate(event.detail?.gate_code,event.detail?.focus !== false,event.detail?.interaction)],
    ['workspace:focus-coordinate', event => {
      const coordinate = event.detail?.coordinate;
      if (!validCoordinate(coordinate) || !ensureMapMounted()) return;
      const zoom = Number.isFinite(event.detail.zoom) ? Math.min(18, Math.max(5, event.detail.zoom)) : 10.8;
      map.getView().animate({ center: fromLonLat(coordinate), zoom, duration: 450 });
    }],
    ['workspace:approved-field-measurements', event => {
      fieldSource.clear();
      fieldSource.addFeatures(formatter.readFeatures(fieldMeasurementFeatureCollection(event.detail), options));
    }],
    ['workspace:simulation-mode', event => {
      const nextMode = event.detail?.mode === 'month' ? 'month' : 'day';
      if (nextMode === mapMode) return;
      mapMode = nextMode;
      stations.setVisible(defaultMrcLayerVisible(mapMode, stationsLayerEnabled));
      cache.clear();
      stations.changed();
    }],
    ['workspace:viewchange', event => { if (event.detail?.view === 'observations') resumeVisibleMap(); else { particles.stop(); map.setTarget(undefined); } }],
  ];
  listeners.forEach(([name, handler]) => window.addEventListener(name, handler));
  // Particle engine schedules lightweight halo redraws; all streamlines use dedicated canvases.
  riverLayer.on('postrender', event => {
    if (!frame || disposed || document.hidden || document.getElementById('observations')?.hidden || globalThis.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return;
    const context = getVectorContext(event), time = event.frameState.time / 1000;
    const activeGates = simulationGates.getVisible() ? simulationGateSource.getFeatures().filter(feature => [selectedGate, hoveredGate].includes(feature.get('gate').gate_code)) : [];
    for (const feature of [...activeGates, ...isoSource.getFeatures()]) {
      const color = feature.get('gate') ? gateWarningColor(feature.get('gate')) : '#fbbf24';
      context.setStyle(new Style({ image: new Circle({ radius: 10 + (time % 1.8) * 4, stroke: new Stroke({ color: `${color}${Math.round((1 - (time % 1.8) / 1.8) * 160).toString(16).padStart(2, '0')}`, width: 1.5 }) }) })); context.drawGeometry(feature.getGeometry());
    }
  });
  function updateForecast() {
    forecastSource.clear();
    if (!validPrediction(forecastResult)) return false;
    const feature = collection.features.find(item => item.properties.site_code === forecastResult.site_code);
    if (!feature?.geometry) return false;
    forecastSource.addFeatures(formatter.readFeatures({ type: 'FeatureCollection', features: [{ type: 'Feature', geometry: feature.geometry, properties: { target_month: forecastResult.target_month, predicted_ec_mS_m: forecastResult.predicted_ec_mS_m } }] }, options));
    return true;
  }
  const update = () => { source.clear(); cache.clear(); source.addFeatures(formatter.readFeatures(mapFeatures(collection, showUnconfirmed), options)); updateForecast(); if (inspectedCoordinate) renderPointCard(); return source.getFeatures().length; };
  return {
    setSimulationCorridor,
    readStationById(id, move = false) {
      if (!id) return false;
      const resolved = resolveCatalogStation(id, stationResearch.getStations());
      if (!resolved) return false;
      readStation(resolved, move);
      return true;
    },
    closeReadingCard() { readingStation = null; readingCard.hidden = true; stationResearch.setSelected?.(null); },
    focusSite(code) {
      const feature = collection.features?.find(f => f.properties.site_code === code);
      const coords = feature?.geometry?.coordinates;
      if (Array.isArray(coords) && validCoordinate(coords) && ensureMapMounted()) {
        map.getView().animate({ center: fromLonLat(coords), zoom: Math.max(11, map.getView().getZoom()), duration: 350 });
      }
    },
    setSimulationFrame,
    setDisplayUnit,
    setRasterPoints(items) {
      rasterSource.clear();
      rasterSource.addFeatures(items.filter(row => validCoordinate(row.coordinate)).map(row =>
        new Feature({ geometry: new Point(fromLonLat(row.coordinate)), rasterPoint: row })));
    },
    setRiverParticles(value) { riverDirectionVisible = Boolean(value); particles.setVisible({river:riverDirectionVisible}); updateDirectionStatus(); },
    setWindVisible(value) { windDirectionVisible = Boolean(value); particles.setVisible({wind:windDirectionVisible}); updateDirectionStatus(); },
    setMotionEnabled(value) { particles.setMotionEnabled(value); },
    setBaseTheme(theme) {
      currentBaseTheme = theme || 'light';
      const next = tileSource(currentBaseTheme);
      if (onTileError) next.on('tileloaderror', onTileError);
      base.setSource(next);
      const ref = labelSource(currentBaseTheme);
      if (ref) {
        if (onTileError) ref.on('tileloaderror', onTileError);
        baseLabels.setSource(ref);
      }
      baseLabels.setVisible(baseVisible && Boolean(ref));
      focusMaskLayer.setStyle(focusMaskStyle(currentBaseTheme));
      sovereigntyLayer.setStyle(sovereigntyStyle(currentBaseTheme));
      dailyStations.setTheme?.(currentBaseTheme);
      particles.setTheme(currentBaseTheme);
    },
    refresh() { if (!ensureMapMounted()) return; particles.resize(); particles.start(); if (frame && !initialSimulationFit) { fitMap(); initialSimulationFit = true; } map.render(); },
    setStations(value) { collection = value; return update(); },
    setUnconfirmed(value) { showUnconfirmed = value; return update(); },
    setBoundaries(value) {
      boundarySource.clear();
      focusMaskSource.clear();
      const features = formatter.readFeatures(value, options);
      boundarySource.addFeatures(features);
      const outerRings = [];
      for (const f of features) {
        const g = f.getGeometry();
        if (!g) continue;
        if (g.getType() === 'Polygon') outerRings.push(g.getCoordinates()[0]);
        else if (g.getType() === 'MultiPolygon') outerRings.push(...g.getCoordinates().map(p => p[0]));
      }
      const maskRings = buildFocusMaskRings(outerRings);
      if (maskRings.length) focusMaskSource.addFeature(new Feature(new Polygon(maskRings)));
    },
    setBoundaryVisible(value) { boundaries.setVisible(value); focusMaskLayer.setVisible(value); },
    setGateVisible(value) { gates.setVisible(value); candidates.setVisible(value); simulationGates.setVisible(value); if (!value) { clearGateHover(); selectSimulationGate(null,false); } },
    setMappedGateVisible(value) { simulationGates.setVisible(value); if (!value) { clearGateHover(); selectSimulationGate(null, false); } },
    refreshComparison() { cache.clear(); stations.changed(); },
    setForecast(value) { forecastResult = validPrediction(value) ? value : null; return updateForecast(); },
    setCandidates(gate, items = []) {
      candidateSource.clear();
      const geometry = gate?.geometry || gate;
      if (geometry?.type !== 'Point') return;
      const features = items.filter(item => item.geometry?.type === 'Point').map(item => ({ type: 'Feature', properties: { site_code: item.site_code }, geometry: { type: 'LineString', coordinates: [geometry.coordinates, item.geometry.coordinates] } }));
      candidateSource.addFeatures(formatter.readFeatures({ type: 'FeatureCollection', features }, options));
    },
    setGates(items) { gateSource.clear(); gateSource.addFeatures(formatter.readFeatures(databaseGateFeatureCollection(items), options)); },
    setApprovedFieldMeasurements(items) {
      fieldSource.clear();
      fieldSource.addFeatures(formatter.readFeatures(fieldMeasurementFeatureCollection(items), options));
    },
    select(code) { selected = code; stations.changed(); },
    fit: fitMap,
    setBase(value) {
      baseVisible = Boolean(value);
      base.setVisible(baseVisible);
      baseLabels.setVisible(baseVisible && Boolean(labelSource(currentBaseTheme)));
    },
    destroy() { disposed = true; if (hoverRaf) cancelAnimationFrame(hoverRaf); meteoMap?.destroy(); particles.destroy(); canvases.forEach(canvas => canvas.remove()); target.removeEventListener('pointerleave', clearGateHover); document.removeEventListener('visibilitychange', resumeVisibleMap); riverTooltip.remove(); for (const id of ['simulationGatePicker', 'simulationWaterwayPicker']) { const picker = document.getElementById(id); if (picker) picker.onchange = null; } listeners.forEach(([name, handler]) => window.removeEventListener(name, handler)); observer.disconnect(); map.setTarget(undefined); },
  };
}

export function databaseGateFeatureCollection(items) {
  return {
    type: 'FeatureCollection',
    // Placeholder coordinates (e.g. DTG013-015 sharing one point) stay off the map; records are kept elsewhere.
    features: items.filter(item => item.geometry && item.map_coordinate_status !== 'PLACEHOLDER').map(({ geometry, ...properties }) => ({
      type: 'Feature', geometry, properties,
    })),
  };
}

export function fieldMeasurementFeatureCollection(items) {
  return { type: 'FeatureCollection', features: (items || []).filter(item =>
    item.status === 'APPROVED' && Number.isFinite(item.longitude) && Number.isFinite(item.latitude))
    .map(item => ({ type: 'Feature', geometry: { type: 'Point', coordinates: [item.longitude, item.latitude] },
      properties: { measurement_id: item.measurement_id, ec_mS_m: item.ec_mS_m,
        observed_at: item.observed_at } })) };
}
