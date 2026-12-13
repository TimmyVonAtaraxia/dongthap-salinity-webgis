// Three river-mouth points from the FES atlas. Staff see the hourly level and direction, guests the daily high.
import VectorLayer from 'ol/layer/Vector.js';
import VectorSource from 'ol/source/Vector.js';
import Feature from 'ol/Feature.js';
import Point from 'ol/geom/Point.js';
import { Circle, Fill, Stroke, Style, Text } from 'ol/style.js';
import { fromLonLat } from 'ol/proj.js';
import { fmtTideMetres } from '../shared/format.js';

export function tideLabel(point, hourly) {
  const metres = m => fmtTideMetres(Number.isFinite(m) ? m * 100 : m);
  if (!hourly) return `${point.name} · cao ${metres(point.max_m)} m`;
  const arrow = point.rising == null ? '' : point.rising ? '↑ ' : '↓ ';
  return `${point.name} ${arrow}${metres(point.value_m)} m`;
}

export function createTideLayer(api) {
  const source = new VectorSource();
  const layer = new VectorLayer({ source, visible: false, zIndex: 30, style: f => new Style({
    image: new Circle({ radius: 6, fill: new Fill({ color: '#1d4ed8' }), stroke: new Stroke({ color: '#fff', width: 2 }) }),
    text: new Text({ text: f.get('label'), offsetY: -16, font: '600 13px system-ui, sans-serif', fill: new Fill({ color: '#0f172a' }), stroke: new Stroke({ color: '#fff', width: 3 }) }),
  }) });
  async function load() {
    try {
      const data = await api('/station-research/tide-mouths', { timeoutMs: 60_000 });
      source.clear();
      source.addFeatures(data.points.map(p => new Feature({ geometry: new Point(fromLonLat([p.lon, p.lat])), label: tideLabel(p, data.hourly) })));
    } catch (error) {
      source.clear();
      console.warn('tide layer', error.message);
    }
  }
  return { layer, setVisible(visible) { layer.setVisible(visible); if (visible) load(); } };
}
