// Shared location parsing, Google Maps links, and compact OpenLayers mini-map (street / satellite).
import OLMap from 'ol/Map.js';
import View from 'ol/View.js';
import Feature from 'ol/Feature.js';
import Point from 'ol/geom/Point.js';
import TileLayer from 'ol/layer/Tile.js';
import VectorLayer from 'ol/layer/Vector.js';
import VectorSource from 'ol/source/Vector.js';
import OSM from 'ol/source/OSM.js';
import XYZ from 'ol/source/XYZ.js';
import { Circle as CircleStyle, Fill, Stroke, Style } from 'ol/style.js';
import { fromLonLat, toLonLat } from 'ol/proj.js';

const DEFAULT_CENTER = [106.36, 10.36]; // Tiền Giang center (lon, lat)
const PIN_STYLE = new Style({
  image: new CircleStyle({
    radius: 7,
    fill: new Fill({ color: '#dc2626' }),
    stroke: new Stroke({ color: '#ffffff', width: 2.5 }),
  }),
});

function validLatLon(lat, lon) {
  return Number.isFinite(lat) && Number.isFinite(lon)
    && lat >= -90 && lat <= 90
    && lon >= -180 && lon <= 180;
}

/**
 * Parse coordinates from a Google Maps URL (@lat,lon, ?q=lat,lon, ll=, query=, !3dlat!4dlon)
 * or plain "lat, lon" text. Returns { lat, lon } or null.
 */
export function parseMapLocation(raw) {
  if (raw == null) return null;
  const text = String(raw).trim();
  if (!text) return null;

  const patterns = [
    /!3d(-?\d+(?:\.\d+)?)!4d(-?\d+(?:\.\d+)?)/i,
    /[?&](?:q|ll|query)=(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)/i,
    /@(-?\d+(?:\.\d+)?)\s*,\s*(-?\d+(?:\.\d+)?)/,
    /^\s*(-?\d+(?:\.\d+)?)\s*[,;\s]\s*(-?\d+(?:\.\d+)?)\s*$/,
  ];

  for (const pattern of patterns) {
    const match = text.match(pattern);
    if (!match) continue;
    const lat = Number.parseFloat(match[1]);
    const lon = Number.parseFloat(match[2]);
    if (validLatLon(lat, lon)) return { lat, lon };
  }
  return null;
}

/** Build an external Google Maps URL centered on (lat, lon) or Tiền Giang when missing. */
export function googleMapsUrl(lat, lon) {
  const nLat = Number(lat);
  const nLon = Number(lon);
  if (validLatLon(nLat, nLon) && lat !== '' && lat !== null && lon !== '' && lon !== null) {
    return `https://www.google.com/maps/search/?api=1&query=${nLat.toFixed(6)},${nLon.toFixed(6)}`;
  }
  return 'https://www.google.com/maps/@10.360000,106.360000,11z';
}

/**
 * Create a compact OpenLayers mini-map inside `container` with street/satellite toggle and optional click-to-pick.
 * Safe no-op in headless/Node test environments without ResizeObserver or DOM geometry.
 */
export function createLocationMap(container, { lat = null, lon = null, zoom = 11, interactive = false, onPick = null } = {}) {
  const noop = { setPoint() {}, clearPoint() {}, updateSize() {}, destroy() {} };
  if (!container || typeof globalThis.window === 'undefined' || typeof container.getBoundingClientRect !== 'function' || typeof globalThis.ResizeObserver === 'undefined') {
    return noop;
  }
  const doc = container.ownerDocument || globalThis.document;
  if (!doc?.createElement) return noop;

  const bar = doc.createElement('div');
  bar.className = 'loc-map-bar';
  const streetBtn = doc.createElement('button');
  streetBtn.type = 'button';
  streetBtn.textContent = 'Bản đồ';
  streetBtn.setAttribute('aria-pressed', 'true');
  const satBtn = doc.createElement('button');
  satBtn.type = 'button';
  satBtn.textContent = 'Vệ tinh';
  satBtn.setAttribute('aria-pressed', 'false');
  bar.append(streetBtn, satBtn);

  const canvas = doc.createElement('div');
  canvas.className = 'loc-map-canvas';
  container.replaceChildren(bar, canvas);

  const osmLayer = new TileLayer({ source: new OSM(), visible: true });
  const satLayer = new TileLayer({
    source: new XYZ({
      url: 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
      maxZoom: 19,
      attributions: 'Tiles &copy; Esri',
    }),
    visible: false,
  });
  const markerSource = new VectorSource();
  const markerLayer = new VectorLayer({ source: markerSource, style: PIN_STYLE });

  const hasInitial = lat !== null && lon !== null && lat !== '' && lon !== '' && validLatLon(Number(lat), Number(lon));
  const initialCenter = hasInitial ? [Number(lon), Number(lat)] : DEFAULT_CENTER;

  const map = new OLMap({
    target: canvas,
    layers: [osmLayer, satLayer, markerLayer],
    view: new View({
      center: fromLonLat(initialCenter),
      zoom: hasInitial ? zoom : Math.min(zoom, 10),
    }),
  });

  function place(nextLat, nextLon, { recenter = true, nextZoom = null } = {}) {
    if (nextLat === null || nextLon === null || nextLat === '' || nextLon === '') return;
    const pLat = Number(nextLat);
    const pLon = Number(nextLon);
    if (!validLatLon(pLat, pLon)) return;
    const coord = fromLonLat([pLon, pLat]);
    markerSource.clear();
    markerSource.addFeature(new Feature(new Point(coord)));
    if (recenter) {
      map.getView().setCenter(coord);
      if (Number.isFinite(nextZoom)) map.getView().setZoom(nextZoom);
    }
  }

  if (hasInitial) place(lat, lon, { recenter: false });

  streetBtn.addEventListener('click', () => {
    osmLayer.setVisible(true);
    satLayer.setVisible(false);
    streetBtn.setAttribute('aria-pressed', 'true');
    satBtn.setAttribute('aria-pressed', 'false');
  });
  satBtn.addEventListener('click', () => {
    osmLayer.setVisible(false);
    satLayer.setVisible(true);
    streetBtn.setAttribute('aria-pressed', 'false');
    satBtn.setAttribute('aria-pressed', 'true');
  });

  if (interactive) {
    map.on('singleclick', event => {
      const [pickLon, pickLat] = toLonLat(event.coordinate);
      place(pickLat, pickLon, { recenter: false });
      onPick?.({ lat: pickLat, lon: pickLon });
    });
  }

  return {
    setPoint(nextLat, nextLon, options) {
      place(nextLat, nextLon, options);
    },
    clearPoint() { markerSource.clear(); },
    updateSize() {
      map.updateSize();
    },
    destroy() {
      map.setTarget(undefined);
      container.replaceChildren();
    },
  };
}
