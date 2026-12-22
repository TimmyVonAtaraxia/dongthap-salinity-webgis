import Feature from 'ol/Feature.js';
import Point from 'ol/geom/Point.js';
import VectorLayer from 'ol/layer/Vector.js';
import VectorSource from 'ol/source/Vector.js';
import { fromLonLat } from 'ol/proj.js';
import { Style, Circle, Fill, Stroke, Text } from 'ol/style.js';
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
  NO_COORDINATE: 'chưa có tọa độ',
  DISPLAY_ONLY_POSITION: 'vị trí chỉ để hiển thị, không phải điểm đo',
  COORDINATE_NOT_IN_SNAPSHOT: 'tọa độ gần đúng mới duyệt, chưa đưa vào mạng sông nội suy',
  COMMUNE_REFERENCE_ONLY: 'chỉ có tọa độ cấp xã',
  FAR_FROM_RIVER_NETWORK: 'cách mạng sông trên 2 km',
  RIVER_BRANCH_UNKNOWN: 'chưa xác định nhánh sông',
  NO_COMPATIBLE_SERIES: 'không có chuỗi cùng loại',
  NOT_IN_BENCHMARK_SUBSET: 'ngoài tập 6 neo đã benchmark',
};

export function dailyObservationLines(row, frame, unit = 'ec') {
  const nature = frame?.delivery_kind === 'FUTURE_FORECAST'
    ? 'dự báo tương lai trực tiếp, không phải số đo'
    : 'tái dựng hồi cứu, không phải số đo';
  const lines = [...(row.value_basis === 'MODEL' ? [`Giá trị mô hình ${frame?.model?.family || ''} ${frame?.model?.config || ''} · ${nature}`] : []), row.value_withheld ? 'Giá trị không công khai (cần đăng nhập nội bộ)' : formatWater(row.ec_mS_m, unit),
    `${frame?.observation_date || row.observation_date || ''}${row.observation_time_local ? ` · ${row.observation_time_local}` : ''}${row.observation_type ? ` · ${row.observation_type}` : ''}${row.multi_value_day ? ' · nhiều giá trị trong ngày (lấy max)' : ''}`,
    `Nguồn ${(row.source_ids || [row.source_id]).filter(Boolean).join(', ')}${row.converted_from_g_l ? ' · quy đổi từ g/L' : ''}`];
  if (row.is_anchor === true) {
    const routes = Object.entries(row.routes || {}).map(([routeId, km]) => `${routeId} km ${Number(km).toFixed(2)}`).join(' · ');
    lines.push(`Neo ${row.policy_tier || ''}${row.chainage_km != null ? ` · km ${Number(row.chainage_km).toFixed(2)}` : ''} · tọa độ ${row.coordinate_quality || 'chưa rõ'} · ${row.location_id || ''}${routes ? ` · ${routes}` : ''}`);
  } else if (row.is_anchor === false) {
    lines.push(`Không làm neo: ${EXCLUSION_TEXT[row.anchor_exclusion_reason] || row.anchor_exclusion_reason || 'chưa rõ lý do'}`);
  }
  return lines;
}

export function formatStationLabel(row, unit = 'salinity', stationNames = null) {
  const name = stationNames?.get(row.station) || row.name || String(row.station || '').replaceAll('_', ' ');
  if (row.value_withheld || !Number.isFinite(row.ec_mS_m)) return name;
  // Spread from neighbouring stations (no recent reading here): never print it as if it were a measurement.
  if (row.value_source === 'SPATIAL') return `${name} · ước tính, chưa có số đo mới`;
  const value = unit === 'salinity'
    ? `${(row.ec_mS_m * 0.0064).toLocaleString('vi-VN', { maximumFractionDigits: 2 })} g/L`
    : `${Number(row.ec_mS_m).toLocaleString('vi-VN', { maximumFractionDigits: 1 })} mS/m`;
  return `${name} · ${value}`;
}

export function createDailyStationsLayer(map, colors = { safe: '#10b981', caution: '#f59e0b', risk: '#ef4444' }) {
  const source = new VectorSource();
  const layer = new VectorLayer({ source, zIndex: 28, declutter: true });
  map.addLayer(layer);
  const styles = new Map();
  const requests = createRequestGate();
  let currentUnit = 'salinity';
  let currentTheme = 'light';
  let currentFrame = null;
  const stationNames = new Map();
  let allowedStations = null;
  let selectedStation = null;

  function render() {
    source.clear();
    if (!currentFrame?.observation_date) return;
    for (const row of currentFrame.daily_station_observations) {
      if (allowedStations && !allowedStations.has(row.station) && row.station !== selectedStation) continue;
      const ec = row.ec_mS_m;
      if (!row.coordinate?.every(Number.isFinite) || row.coordinate.length !== 2 || (!Number.isFinite(ec) && !row.value_withheld)) continue;
      // a value withheld for rights keeps its position, drawn grey
      const color = row.value_withheld ? '#64748b' : colors[ecWarningLevel(ec, currentFrame.thresholds)];
      // A station that is not an anchor keeps its observed colour as a ring only.
      const excluded = row.is_anchor === false;
      // All available values carry warning colour; the outline distinguishes derived/unlinked points.
      const model = ['MODEL','INTERPOLATED_FORECAST'].includes(row.value_basis);
      const label = formatStationLabel(row, currentUnit, stationNames);
      const dark = currentTheme === 'dark';
      const key = `${color}:${excluded}:${model}:${label}:${dark}`;
      if (!styles.has(key)) styles.set(key, new Style({
        image: new Circle({ radius: excluded ? 6.5 : 7.5,
          fill: new Fill({ color }),
          stroke: new Stroke({ color: '#ffffff', width: 2.5, lineDash: excluded ? [3, 2] : undefined }),
        }),
        text: new Text({
          text: label,
          font: '600 12px "Be Vietnam Pro", "Inter", system-ui, sans-serif',
          offsetY: -15,
          fill: new Fill({ color: dark ? '#f8fafc' : '#0f172a' }),
          stroke: new Stroke({ color: dark ? 'rgba(15,23,42,0.92)' : 'rgba(255,255,255,0.96)', width: 4 }),
          overflow: false,
        }),
      }));
      const feature = new Feature({ geometry: new Point(fromLonLat(row.coordinate)), dailyObservation: row });
      feature.setStyle(styles.get(key));
      source.addFeature(feature);
    }
  }
  function setFrame(frame) {
    requests.next();
    currentFrame = frame || null;
    render();
  }
  function setUnit(unit) {
    currentUnit = unit === 'ec' ? 'ec' : 'salinity';
    if (currentFrame) render();
  }
  function setTheme(theme) {
    currentTheme = theme || 'light';
    styles.clear();
    if (currentFrame) render();
  }
  function setStationNames(entries) {
    stationNames.clear();
    for (const [id, name] of entries || []) {
      if (id && name) stationNames.set(id, name);
    }
    if (currentFrame) render();
  }
  function setAllowedStations(ids, selected = null) {
    allowedStations = ids ? new Set(ids) : null;
    selectedStation = selected || null;
    if (currentFrame) render();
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
  return { layer, setDate, setFrame, setUnit, setTheme, setStationNames, setAllowedStations };
}
