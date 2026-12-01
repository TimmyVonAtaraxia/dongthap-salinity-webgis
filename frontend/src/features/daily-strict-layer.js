import VectorLayer from 'ol/layer/Vector.js';
import VectorSource from 'ol/source/Vector.js';
import GeoJSON from 'ol/format/GeoJSON.js';
import { Stroke, Style } from 'ol/style.js';
import { ecWarningLevel } from './gated-waterways.js';
import { formatWater } from '../shared/simulation-display.js';

// Strict daily observation layer (WP D): one observation type, one route, values only between
// two anchors of the same day. Null pieces are drawn as dashed "no data" lines, never coloured.
export const OBSERVATION_TYPE_OPTIONS = [
  { value: 'daily_max_2peaks', label: 'Max hai đỉnh triều' },
  { value: 'tidal_peak_am', label: 'Đỉnh triều sáng' },
  { value: 'tidal_peak_pm', label: 'Đỉnh triều chiều' },
  { value: 'at_07h', label: 'Lúc 07h' },
];
export const POLICY_OPTIONS = [
  { value: 'STRICT', label: 'STRICT · tọa độ đã xác minh' },
  { value: 'RESEARCH', label: 'RESEARCH · gồm tọa độ gần đúng đã duyệt' },
];
const STATUS_TEXT = {
  OUTSIDE_ANCHOR_DOMAIN: 'ngoài miền nội suy (ngoài hai neo đầu và cuối của tuyến trong ngày)',
  INSUFFICIENT_ANCHORS: 'chưa đủ hai neo cùng ngày, cùng kiểu trên tuyến · không tô màu',
  ROUTE_CONFLICT: 'hai tuyến cho giá trị khác nhau trên đoạn chung · không tô màu',
  INSUFFICIENT_SPATIAL_SUPPORT: 'thiếu hỗ trợ không gian: hai neo kề nhau cách quá giới hạn · không tạo giá trị EC',
  PARALLEL_CHANNEL_NOT_CONNECTED: 'nhánh song song: neo kề nằm trên nhánh khác của cù lao · không nội suy qua hai nhánh',
};
const numberVi = (value, digits = 2) => Number(value).toLocaleString('vi-VN', { maximumFractionDigits: digits });
const stationName = value => String(value || '').replaceAll('_', ' ');
const typeLabel = value => OBSERVATION_TYPE_OPTIONS.find(option => option.value === value)?.label || value || 'chưa rõ kiểu';
const escapeHtml = value => String(value).replace(/[&<>"']/g, char => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[char]));

export function dailyControlsMarkup() {
  const options = list => list.map(option => `<option value="${escapeHtml(option.value)}">${escapeHtml(option.label)}</option>`).join('');
  return `<label id="simulationObservationTypeControl" hidden>Kiểu quan trắc <select id="simulationObservationType">${options(OBSERVATION_TYPE_OPTIONS)}</select></label>`
    + `<label id="simulationAnchorPolicyControl" hidden>Chính sách neo <select id="simulationAnchorPolicy">${options(POLICY_OPTIONS)}</select></label>`;
}

function anchorText(anchor) {
  const branch = anchor.route_membership === 'BRAID_PARALLEL' ? ', nhánh song song' : '';
  return `${stationName(anchor.station)} (km ${numberVi(anchor.chainage_km)}${branch}, ${formatWater(anchor.ec_mS_m)})`;
}

export function strictSegmentLabel(props = {}, unit = 'ec') {
  const route = Object.entries(props.route_chainage_km || {})
    .map(([routeId, [start, end]]) => `${routeId} km ${numberVi(Math.min(start, end))}–${numberVi(Math.max(start, end))}`).join(' · ');
  const head = `${props.grit_name || 'Đoạn GRIT'} · ${route}`;
  if (props.status === 'PARALLEL_CHANNEL_NOT_CONNECTED' && props.left_anchor && props.right_anchor) {
    return `${head} · ${STATUS_TEXT.PARALLEL_CHANNEL_NOT_CONNECTED} · cặp neo ${anchorText(props.left_anchor)} và ${anchorText(props.right_anchor)}`;
  }
  if (props.status === 'INSUFFICIENT_SPATIAL_SUPPORT' && props.left_anchor && props.right_anchor) {
    return `${head} · ${STATUS_TEXT.INSUFFICIENT_SPATIAL_SUPPORT} · giữa ${anchorText(props.left_anchor)} và ${anchorText(props.right_anchor)}, cách nhau ${numberVi(props.anchor_spacing_km)} km (giới hạn ${numberVi(props.max_anchor_spacing_km)} km) · ${props.interpolation_method || ''}`;
  }
  if (props.status !== 'INTERPOLATED' || props.ec_mS_m == null) return `${head} · ${STATUS_TEXT[props.status] || 'chưa có giá trị'}`;
  return `${head} · ${formatWater(props.ec_mS_m, unit)} · nội suy ${props.interpolation_method === 'LOGLINEAR' ? 'log-tuyến tính' : 'tuyến tính'} (${props.interpolation_method}) giữa ${anchorText(props.left_anchor)} và ${anchorText(props.right_anchor)}, cách nhau ${numberVi(props.anchor_spacing_km)} km · ${typeLabel(props.observation_type)} · ${props.anchor_policy}`;
}

export function gateEstimateText(gate, unit = 'ec') {
  if (gate?.simulated_outside_ec_mS_m == null) return `Chưa có ước tính · ${gate?.ec_status_reason_vi || gate?.ec_status_reason || 'chưa có lý do'}`;
  const basis = gate.left_anchor && gate.right_anchor
    ? ` · nội suy giữa ${anchorText(gate.left_anchor)} và ${anchorText(gate.right_anchor)}, cách nhau ${numberVi(gate.anchor_spacing_km)} km`
    : gate.ec_status === 'MONTHLY_CONTEXT_ESTIMATE' ? ' · bối cảnh tháng trên trục sơ đồ' : '';
  return `${formatWater(gate.simulated_outside_ec_mS_m, unit)}${basis}`;
}

const LABEL_RULE_TEXT = {
  LEGACY: 'LEGACY (max mọi giá trị đỉnh sáng và chiều trong ngày)',
  CORRECTED: 'CORRECTED (max giá trị công bố lần đầu của các sự kiện đỉnh, chỉ ngày đủ hai đỉnh)',
};

// Every daily frame states where its values come from (CSV demo source or the acceptance database).
export function dataSourceText(frame) {
  const source = frame?.data_source;
  const rule = `quy tắc nhãn ngày ${LABEL_RULE_TEXT[frame?.label_rule] || frame?.label_rule || 'chưa nêu'}`;
  if (!source?.kind) return `Nguồn dữ liệu: chưa nêu nguồn · ${rule}.`;
  if (source.kind === 'POSTGRES_ACCEPTANCE') {
    const versions = [...(source.observations?.dataset_versions || []), ...(source.labels?.dataset_versions || [])]
      .map(version => version.dataset_code).filter(Boolean);
    return `Nguồn dữ liệu: PostgreSQL nghiệm thu ${source.database?.name || ''}${source.database?.port ? ` (cổng ${source.database.port})` : ''}`
      + `${versions.length ? ` · phiên bản dữ liệu ${versions.join(', ')}` : ''} · ${rule}.`;
  }
  return `Nguồn dữ liệu: CSV ${source.labels?.path || source.observations?.path || ''} · ${rule}.`;
}

export function strictLegendItems(frame) {
  if (frame?.mode !== 'DAILY_STRICT') return [];
  const anchors = (frame.routes || []).flatMap(route => route.anchors || []);
  const sources = [...new Set(anchors.flatMap(anchor => anchor.source_ids || []))];
  const qualities = [...new Set(anchors.map(anchor => `${anchor.coordinate_quality} (${anchor.policy_tier})`))];
  const limit = frame.max_anchor_spacing_km;
  const spacingText = km => `${numberVi(km)} km${limit != null && km > limit ? ' (vượt giới hạn, không tô màu)' : ''}`;
  const routes = (frame.routes || []).map(route => `${route.label || route.route_id}: ${route.n_anchors} neo${route.anchor_spacing_km?.length ? `, khoảng cách ${route.anchor_spacing_km.map(spacingText).join(' · ')}` : ''}${route.n_anchors < 2 ? ' · không tô màu' : ''}`);
  return [
    `Ngày ${frame.observation_date} · kiểu: ${typeLabel(frame.observation_type)} · không trộn kiểu, không dùng neo tháng hay biên cửa sông.`,
    dataSourceText(frame),
    `Nguồn: ${sources.length ? sources.join(', ') : 'không có neo'}${anchors.some(anchor => anchor.converted_from_g_l) ? ' · giá trị quy đổi từ g/L (÷ 0,0064)' : ''}.`,
    `Phương pháp: ${frame.interpolation_method}${frame.interpolation_method_status === 'AWAITING_BENCHMARK' ? ' · lựa chọn cuối chờ benchmark B1' : ''}${frame.interpolation_method_status === 'PROVISIONAL_DEFAULT_AFTER_B1' ? ' · mặc định tạm thời của nguyên mẫu' : ''}. ${frame.interpolation_method_label || ''}`.trim(),
    ...(limit != null ? [`Khoảng cách tối đa giữa hai neo kề nhau: ${numberVi(limit)} km. ${frame.max_anchor_spacing_label || 'Giới hạn kỹ thuật tạm thời, chưa hiệu chuẩn.'}`.trim()] : []),
    ...routes,
    `Chất lượng tọa độ neo: ${qualities.length ? qualities.join(', ') : 'không có neo'} · Chính sách ${frame.policy_label || frame.anchor_policy}.`,
    ...(frame.layer_fully_verified || String(frame.policy_label || '').includes('không phải lớp đã xác minh đầy đủ') ? [] : ['Lớp RESEARCH không phải lớp đã xác minh đầy đủ và không thay số đo hiện trường.']),
    'Nét đứt xám: ngoài miền nội suy, chưa đủ hai neo hoặc hai neo cách quá giới hạn · không có giá trị.',
  ];
}

export function monthlyContextNotes(frame) {
  return frame?.mode === 'MONTHLY_CONTEXT' ? (frame.context_labels || []).map(label => label.text) : [];
}

export function createDailyStrictLayer(map, colors = { safe: '#10b981', caution: '#f59e0b', risk: '#ef4444', unknown: '#94a3b8' }) {
  const source = new VectorSource();
  let thresholds = null;
  const styles = new Map();
  const style = feature => {
    const ec = feature.get('ec_mS_m');
    const empty = ec == null || feature.get('status') !== 'INTERPOLATED';
    const key = empty ? 'empty' : ecWarningLevel(ec, thresholds);
    if (!styles.has(key)) styles.set(key, new Style({ stroke: new Stroke(empty
      ? { color: colors.unknown, width: 2, lineDash: [6, 6], lineCap: 'butt' }
      : { color: colors[key] || colors.unknown, width: 6, lineCap: 'round', lineJoin: 'round' }), zIndex: empty ? 1 : 2 }));
    return styles.get(key);
  };
  const layer = new VectorLayer({ source, zIndex: 18, style });
  map.addLayer(layer);
  const formatter = new GeoJSON();
  function setFrame(frame) {
    source.clear();
    styles.clear();
    if (frame?.mode !== 'DAILY_STRICT' || !Array.isArray(frame.strict_segments)) return;
    thresholds = frame.thresholds;
    source.addFeatures(formatter.readFeatures({ type: 'FeatureCollection', features: frame.strict_segments },
      { dataProjection: 'EPSG:4326', featureProjection: 'EPSG:3857' }));
  }
  return { layer, setFrame };
}
