import Feature from 'ol/Feature.js';
import Point from 'ol/geom/Point.js';
import VectorLayer from 'ol/layer/Vector.js';
import VectorSource from 'ol/source/Vector.js';
import { fromLonLat } from 'ol/proj.js';
import { Style, Circle, Fill, Stroke } from 'ol/style.js';
import { workspaceAPI } from '../shared/workspace-api.js';
import { createRequestGate } from '../api.js';
import { ecWarningLevel } from './gated-waterways.js';

export function createDailyStationsLayer(map, colors = { safe: '#10b981', caution: '#f59e0b', risk: '#ef4444' }) {
  const source = new VectorSource();
  const layer = new VectorLayer({ source, zIndex: 28 });
  map.addLayer(layer);
  const styles = new Map();
  const requests = createRequestGate();
  function setFrame(frame) {
    requests.next();
    source.clear();
    if (!frame?.observation_date) return;
    for (const row of frame.daily_station_observations) {
      const ec = row.ec_mS_m;
      if (!row.coordinate?.every(Number.isFinite) || row.coordinate.length !== 2 || !Number.isFinite(ec)) continue;
      const color = colors[ecWarningLevel(ec, frame.thresholds)];
      if (!styles.has(color)) styles.set(color, new Style({ image: new Circle({ radius: 7,
        fill: new Fill({ color }), stroke: new Stroke({ color: '#fff', width: 2 }),
      }) }));
      const feature = new Feature({ geometry: new Point(fromLonLat(row.coordinate)), dailyObservation: row });
      feature.setStyle(styles.get(color));
      source.addFeature(feature);
    }
  }
  async function setDate(date) {
    setFrame(null);
    if (!date) return;
    const req = requests.next();
    try {
      const frame = await workspaceAPI(`/simulation/daily-frame?${new URLSearchParams({ date })}`, req);
      if (req.isCurrent() && frame.observation_date === date) setFrame(frame);
    } catch (error) {
      if (req.isCurrent()) throw error;
    }
  }
  return { layer, setDate, setFrame };
}
