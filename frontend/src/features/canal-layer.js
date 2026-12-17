// Estimated salinity along the canals and the 250 m cells beside them (plan 16/12, việc 11).
import VectorLayer from 'ol/layer/Vector.js';
import ImageLayer from 'ol/layer/Image.js';
import VectorSource from 'ol/source/Vector.js';
import Static from 'ol/source/ImageStatic.js';
import Feature from 'ol/Feature.js';
import LineString from 'ol/geom/LineString.js';
import Overlay from 'ol/Overlay.js';
import { Stroke, Style } from 'ol/style.js';
import { fromLonLat, toLonLat, transformExtent } from 'ol/proj.js';
import { node } from '../shared/ui.js';
import { canalSentence, cellColors, salinityLevel } from '../shared/canal-text.js';

export function createCanalLayer(map, colors, { api }) {
  const source = new VectorSource(), styles = new Map(), cellSegments = new Map();
  const styleFor = (level, width) => {
    const key = `${level}|${width}`;
    if (!styles.has(key)) styles.set(key, new Style({ stroke: new Stroke({ color: level === 'unknown' ? '#94a3b8' : colors[level], width, lineCap: 'round' }) }));
    return styles.get(key);
  };
  const lines = new VectorLayer({ source, zIndex: 8, opacity: .55, updateWhileAnimating: false,
    style: (feature, resolution) => {
      const level = feature.get('level');
      if (level === 'unknown' && resolution > 40) return null;   // grey ditches only when zoomed in
      return styleFor(level, resolution > 80 ? 1 : resolution > 25 ? 2 : 3.5);
    } });
  const cells = new ImageLayer({ zIndex: 4, opacity: .35 });
  map.addLayer(cells);
  map.addLayer(lines);

  const box = node('div', undefined, 'canal-popup'), close = node('button', '×', 'canal-popup-close'), text = node('p');
  close.type = 'button'; close.setAttribute('aria-label', 'Đóng');
  box.setAttribute('role', 'status');
  box.append(close, text);
  const popup = new Overlay({ element: box, positioning: 'bottom-center', offset: [0, -10], autoPan: false });
  map.addOverlay(popup);
  close.addEventListener('click', () => popup.setPosition(undefined));

  let network = null, network_data = null, shown = null, thresholds = null, day = null, ticket = 0;
  let userVisible = true, frameActive = false, cellOpacity = 0.35;
  async function loadNetwork() {
    network ||= api('/station-research/map/canal-network', { timeoutMs: 60_000 }).then(data => {
      data.features = data.segments.map((coordinates, segment) => {
        const feature = new Feature(new LineString(coordinates.map(point => fromLonLat(point))));
        feature.set('segment', segment, true); feature.set('level', 'unknown', true);
        return feature;
      });
      source.addFeatures(data.features);
      for (const [row, column, segment] of data.cells) cellSegments.set(`${row}:${column}`, segment);
      network_data = data;
      return data;
    }).catch(error => { network = null; throw error; });
    return network;
  }
  function paint(data) {
    if (!shown || !thresholds) return;
    for (const feature of data.features) {
      const value = shown.values_g_l[feature.get('segment')];
      feature.set('level', Number.isFinite(value) ? salinityLevel(value, thresholds) : 'unknown', true);
    }
    source.changed();
    const { grid } = data, canvas = document.createElement('canvas');
    canvas.width = grid.columns; canvas.height = grid.rows;
    const context = canvas.getContext('2d');
    for (const cell of cellColors(grid, data.cells, shown.values_g_l, thresholds)) {
      context.fillStyle = colors[cell.level];
      context.fillRect(cell.x, cell.y, 1, 1);
    }
    const extent = [grid.lon0, grid.lat0, grid.lon0 + grid.columns * grid.cell_km / grid.kx, grid.lat0 + grid.rows * grid.cell_km / grid.ky];
    cells.setSource(new Static({ url: canvas.toDataURL(), projection: 'EPSG:4326', imageExtent: extent, interpolate: false }));
    cells.setExtent(transformExtent(extent, 'EPSG:4326', 'EPSG:3857'));
  }
  function applyVisibility() {
    const on = frameActive && userVisible;
    lines.setVisible(on);
    cells.setVisible(on);
    if (!on) popup.setPosition(undefined);
  }
  function setVisible(visible) {
    frameActive = Boolean(visible);
    applyVisibility();
  }
  function setUserVisible(visible) {
    userVisible = Boolean(visible);
    applyVisibility();
  }
  function setOpacity(alpha) {
    const clamped = Math.max(0, Math.min(1, Number(alpha) || 0));
    cellOpacity = clamped;
    cells.setOpacity(clamped);
    lines.setOpacity(clamped === 0 ? 0 : Math.min(1, 0.25 + clamped * 0.85));
  }
  async function setFrame(frame) {
    const wanted = frame?.observation_date || null;
    thresholds = frame?.thresholds || thresholds;
    setVisible(Boolean(wanted));
    if (!wanted) { day = null; return; }
    const mine = ++ticket;
    try {
      const data = await loadNetwork();
      if (wanted !== day) {
        shown = await api(`/station-research/map/canals?date=${encodeURIComponent(wanted)}`, { timeoutMs: 90_000 });
        if (mine !== ticket) return;
        day = wanted;
        popup.setPosition(undefined);
      }
      paint(data);
    } catch {
      if (mine === ticket) setVisible(false);   // the river and stations stay usable without this layer
    }
  }
  /** Segment at the clicked line, or the one the clicked 250 m cell takes its value from. */
  function segmentAt(event) {
    const feature = map.forEachFeatureAtPixel(event.pixel, f => f, { layerFilter: l => l === lines, hitTolerance: 6 });
    if (feature) return feature.get('segment');
    const [lon, lat] = toLonLat(event.coordinate), { grid } = network_data;
    const column = Math.floor((lon - grid.lon0) * grid.kx / grid.cell_km), row = Math.floor((lat - grid.lat0) * grid.ky / grid.cell_km);
    return cellSegments.get(`${row}:${column}`);
  }
  /** Returns true when the click was answered here, so no second card opens with another number. */
  function handleClick(event) {
    popup.setPosition(undefined);
    if (!lines.getVisible() || !shown || !network_data) return false;
    const segment = segmentAt(event);
    if (segment === undefined) return false;
    text.textContent = canalSentence({ value: shown.values_g_l[segment], km: shown.station_km[segment], basis: shown.basis, thresholds });
    popup.setPosition(event.coordinate);
    return true;
  }
  return {
    setFrame,
    handleClick,
    hide: () => popup.setPosition(undefined),
    setUserVisible,
    getUserVisible: () => userVisible,
    setOpacity,
    getOpacity: () => cellOpacity,
  };
}
