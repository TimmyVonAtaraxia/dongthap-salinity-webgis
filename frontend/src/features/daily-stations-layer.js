import Feature from 'ol/Feature.js';
import Point from 'ol/geom/Point.js';
import VectorLayer from 'ol/layer/Vector.js';
import VectorSource from 'ol/source/Vector.js';
import { fromLonLat } from 'ol/proj.js';
import { Style, Circle, Fill, Stroke } from 'ol/style.js';
import { workspaceAPI } from '../shared/workspace-api.js';
import { createRequestGate } from '../api.js';
import { ecWarningLevel } from './gated-waterways.js';
import { formatWater } from '../shared/simulation-display.js';

const EXCLUSION_TEXT = {
  NO_LOCATION_RECORD: 'không có trong tệp vị trí trạm',
  OUT_OF_LOCATION_SCOPE: 'vị trí đã duyệt không áp dụng cho nguồn/kiểu này',
  NOT_ELIGIBLE_FOR_POLICY: 'tọa độ chưa đạt chính sách neo đang chọn',
  AMBIGUOUS_LOCATION: 'có nhiều vị trí hợp lệ, chưa chọn được',
  INCONSISTENT_LOCATION_FOR_TYPE: 'hai đỉnh triều trỏ tới hai vị trí khác nhau',
  LOCATION_FILE_UNAVAILABLE: 'chưa có tệp vị trí trạm đã duyệt',
  SNAP_DISTANCE_EXCEEDED: 'cách mạng sông GRIT quá ngưỡng bám',
  NOT_ON_ANY_ROUTE: 'không nằm trên tuyến nào (khác phân lưu)',
  COINCIDENT_ANCHOR_POSITION: 'trùng vị trí với neo khác trên tuyến',
};

export function dailyObservationLines(row, frame, unit = 'ec') {
  const lines = [formatWater(row.ec_mS_m, unit),
    `${frame?.observation_date || row.observation_date || ''}${row.observation_time_local ? ` · ${row.observation_time_local}` : ''}${row.observation_type ? ` · ${row.observation_type}` : ''}${row.multi_value_day ? ' · nhiều giá trị trong ngày (lấy max)' : ''}`,
    `Nguồn ${(row.source_ids || [row.source_id]).filter(Boolean).join(', ')}${row.converted_from_g_l ? ' · quy đổi từ g/L' : ''}`];
  if (row.is_anchor === true) {
    const routes = Object.entries(row.routes || {}).map(([routeId, km]) => `${routeId} km ${Number(km).toFixed(2)}`).join(' · ');
    lines.push(`Neo ${row.policy_tier || ''} · tọa độ ${row.coordinate_quality || 'chưa rõ'} · ${row.location_id || ''}${routes ? ` · ${routes}` : ''}`);
  } else if (row.is_anchor === false) {
    lines.push(`Không làm neo: ${EXCLUSION_TEXT[row.anchor_exclusion_reason] || row.anchor_exclusion_reason || 'chưa rõ lý do'}`);
  }
  return lines;
}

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
      // A station that is not an anchor keeps its observed colour as a ring only.
      const excluded = row.is_anchor === false;
      const key = `${color}:${excluded}`;
      if (!styles.has(key)) styles.set(key, new Style({ image: new Circle({ radius: excluded ? 6 : 7,
        fill: new Fill({ color: excluded ? 'rgba(255,255,255,.85)' : color }),
        stroke: new Stroke({ color: excluded ? color : '#fff', width: excluded ? 3 : 2, lineDash: excluded ? [3, 2] : undefined }),
      }) }));
      const feature = new Feature({ geometry: new Point(fromLonLat(row.coordinate)), dailyObservation: row });
      feature.setStyle(styles.get(key));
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
