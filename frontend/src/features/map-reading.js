import { fmtSalinity, fmtEc, fmtTideMetres } from '../shared/format.js';
import { dayLabel } from '../shared/day-label.js';
// Shared interpretation of the displayed frame: the card, legend and profile use the same date and units.
export const quantityLabel = (unit, frame = null) => unit === 'salinity' ? (frame?.observation_date ? 'Độ mặn' : 'Độ mặn quy đổi') : 'EC';
export const quantityUnit = unit => unit === 'salinity' ? 'g/L' : 'mS/m';
const number = v => v.toLocaleString('vi-VN', { maximumFractionDigits: 2 });
const byUnit = (value, unit) => unit === 'g/L' ? fmtSalinity(value) : unit === 'mS/m' ? fmtEc(value) : number(value);
export function frameMoment(frame) {
  const day = frame?.observation_date || frame?.year_month || 'chưa chọn ngày';
  const type = { at_07h:'lúc 07h (GMT+7)', period_max:'cực đại theo kỳ (không gán giờ đo)',
    daily_max_2peaks:'max hai đỉnh triều', tidal_peak_am:'đỉnh triều sáng', tidal_peak_pm:'đỉnh triều chiều', max_to_morning:'cao nhất tính tới sáng' }[frame?.observation_type];
  return `${day}${type ? ` · ${type}` : ''}`;
}
export function seriesStatisticForObservationType(observationType) {
  return {
    at_07h: 'at_07h',
    daily_max_2peaks: 'daily_max',
    tidal_peak_am: 'daily_max',
    tidal_peak_pm: 'daily_max',
    max_to_morning: 'bulletin_max',
    period_max: 'period_max',
  }[observationType] || 'at_07h';
}
export function stationReading(station, frame, unit = 'ec') {
  const row = frame?.daily_station_observations?.find(r => r.station === station.station_id);
  const q = quantityLabel(unit, frame), u = quantityUnit(unit);
  const time = frameMoment(frame);
  let status, value;
  if (row?.value_withheld) { status = 'WITHHELD'; value = `Giá trị ${q} hạn chế công bố`; }
  else if (Number.isFinite(row?.ec_mS_m)) { status = 'AVAILABLE'; value = `${byUnit(unit === 'salinity' ? row.ec_mS_m * .0064 : row.ec_mS_m, u)} ${u}`; }
  else { status = 'MISSING'; value = ['delivery', 'model'].includes(frame?.value_basis) ? `Chưa có kết quả mô hình ${q} cho trạm này ngày đang chọn` : `Trạm chưa có số đo ${q}${frame?.observation_type === 'at_07h' ? ' lúc 07h' : ''} ngày này`; }
  let kind = row?.value_basis === 'MODEL' ? frame?.delivery_kind === 'FUTURE_FORECAST' ? 'Dự báo tương lai · nghiên cứu' : 'Ước tính bổ khuyết · không phải số đo'
    : row?.converted_from_g_l && unit !== 'salinity' ? 'EC quy đổi từ độ mặn quan trắc (ước tính)' : row ? 'Số đo quan trắc' : 'Chưa có giá trị cho thời điểm đã chọn';
  if (row?.value_basis === 'MODEL' && frame?.forecast?.status === 'POSTHOC_RECONSTRUCTION') kind = 'Tái dựng quá khứ · mô hình đã học dữ liệu về sau';
  const persistence = row?.value_basis === 'MODEL' && row?.value_source === 'PERSISTENCE';
  if (persistence) kind = 'Giữ số đo cuối (persistence) · mô hình chưa vượt persistence ở trạm và tầm này';
  if (row?.own_history_missing) kind += ' · thiếu số đo riêng trong 7 ngày trước ngày tham chiếu';
  if (row?.value_basis === 'MODEL' && unit !== 'salinity') kind += ' · EC quy đổi từ độ mặn mô hình';
  if (row?.value_basis === 'INTERPOLATED_FORECAST') kind='Ước lượng từ dự báo hai trạm · thử nghiệm · không phải số đo';
  const friendlySource = name => name === 'tiengiang_dry_bulletins_20261129' ? 'Bản tin độ mặn Tiền Giang' : name;
  const source = row?.source_labels?.map(friendlySource).join('; ') || row?.source_ids?.map(friendlySource).join(', ') || (row?.value_basis === 'MODEL' ? 'Mô hình nghiên cứu đã lưu' : station.source_codes?.join(', ')) || 'Chưa có nguồn cho thời điểm này';
  const note=frame?.unavailable_station_reasons?.[station.station_id] || (station.location?.location_kind==='PROXY_GATE_LOCATION' ? `Đây là trạm đo${/^Cầu /i.test(station.name || '') ? ' mang tên cầu' : ''}; tọa độ đại diện đặt tại cống lân cận, chưa phải vị trí đo đã xác minh. Dùng nút Tìm cống / công trình để xem hồ sơ cống.` : !station.location && station.display_location ? 'Vị trí chỉ để hiển thị (chợ, tâm xã hoặc văn phòng), không phải điểm đo; không dùng tính khoảng cách, lý trình hay nội suy.' : station.location?.overlay ? 'Tọa độ gần đúng (APPROXIMATE) do chủ dự án duyệt 10/12/2026, lấy từ ghim bản đồ hoặc ảnh vệ tinh; điểm này chưa là mốc nội suy.' : '');
  // one short badge next to the value; the long wording stays available as a tooltip and on the station page
  let label = '';
  if (persistence) label = 'Số đo cuối';
  else if (row?.value_basis === 'MODEL') label = frame?.forecast?.status === 'POSTHOC_RECONSTRUCTION' || frame?.delivery_kind === 'HISTORICAL_RECONSTRUCTION' ? 'Tái dựng'
    : frame?.delivery_kind === 'FUTURE_FORECAST' ? `Dự báo ${dayLabel(frame?.observation_date)}` : 'Ước tính';
  else if (row?.value_basis === 'INTERPOLATED_FORECAST' || row?.converted_from_g_l) label = 'Ước tính';
  else if (row && status === 'AVAILABLE') label = 'Thực đo';
  const tooltip = `${kind}. Nguồn: ${source}`;
  return { status, name: station.name || station.station_id, value, time, kind, source, row, note, label, tooltip };
}
const GROUP_LABEL = { SALINITY: 'Độ mặn · EC', HYDRO_TIDE: 'Thủy văn · triều', METEO: 'Khí tượng' };
// Rows of the station popup from a one-day /series answer. A day without a number is stated, never shown as 0.
// Fixed list and order of the popup; a quantity the answer lacks still shows its row with "—".
const POPUP_ROWS = [
  ['SALINITY', 'salinity', 'Độ mặn thực đo (g/L)', 'g/L'],
  ['SALINITY', 'rf_salinity', 'Dự báo RF DIRECT_DAILY_V2 (g/L)', 'g/L'],
  ['SALINITY', 'ec', 'EC quy đổi từ độ mặn (0,0064 g/L = 1 mS/m)', 'mS/m'],
  ['HYDRO_TIDE', 'tide_max', 'Đỉnh triều ngày', 'cm'],
  ['HYDRO_TIDE', 'tide_range', 'Biên độ triều ngày', 'cm'],
  ['HYDRO_TIDE', 'tide_hourly', 'Triều thiên văn theo giờ (m) · nội bộ', 'cm'],
  ['HYDRO_TIDE', 'q_kratie', 'Lưu lượng Kratie (m³/s) · nội bộ', 'm³/s'],
  ['HYDRO_TIDE', 'wl_tanchau', 'Mực nước Tân Châu (m) · nội bộ', 'm'],
  ['HYDRO_TIDE', 'q_tanchau', 'Lưu lượng Tân Châu (m³/s)', 'm³/s'],
  ['HYDRO_TIDE', 'q_mythuan', 'Lưu lượng Mỹ Thuận (m³/s)', 'm³/s'],
  ['HYDRO_TIDE', 'wl_mythuan', 'Mực nước Mỹ Thuận (ngày) (m) · nội bộ', 'm'],
  ['HYDRO_TIDE', 'sea_level_vungtau', 'Mực nước biển Vũng Tàu (m) · nội bộ', 'cm'],
  ['METEO', 'meteo_temp', 'Nhiệt độ TB ngày', '°C'],
  ['METEO', 'meteo_rh', 'Độ ẩm TB ngày', '%'],
  ['METEO', 'meteo_precip', 'Lượng mưa ngày', 'mm'],
  ['METEO', 'meteo_wind_speed', 'Tốc độ gió TB', 'm/s'],
  ['METEO', 'meteo_wind_dir', 'Hướng gió', '°'],
  ['METEO', 'meteo_onshore_wind', 'Gió hướng vào bờ', 'm/s'],
  ['METEO', 'meteo_et0', 'Bốc hơi ET0', 'mm'],
  ['METEO', 'onshore', 'Gió hướng vào bờ (ERA5 cửa sông) (m/s)', 'm/s'],
  ['METEO', 'along', 'Gió dọc bờ (m/s)', 'm/s'],
  ['METEO', 'msl', 'Khí áp mực biển', 'hPa'],
  ['METEO', 'rain', 'Mưa ngày (ô Mỹ Tho) (mm)', 'mm'],
  ['METEO', 'temp_mytho', 'Nhiệt độ trung bình ngày MyTho (Open-Meteo) (°C)', '°C'],
  ['METEO', 'rain_tanchau', 'Mưa ngày TanChau (Open-Meteo) (mm)', 'mm'],
  ['METEO', 'temp_tanchau', 'Nhiệt độ trung bình ngày TanChau (Open-Meteo) (°C)', '°C']
];
const STAT_SUFFIX = {
  at_07h: 'lúc 07h',
  daily_max_2peaks: 'max hai đỉnh triều',
  tidal_peak_am: 'cực đại hai đỉnh ngày',
  tidal_peak_pm: 'cực đại hai đỉnh ngày',
  max_to_morning: 'cao nhất tính tới sáng',
  period_max: 'cực đại theo kỳ',
};
// frameEc: the map's own value for the day (mS/m), used only when the series has no salinity/EC row (observed mode) or to render the active model rows distinctly.
export function popupGroups(result, frameEc = null, context = null) {
  const byId = new Map((result?.variables || []).map(v => [v.id, v]));
  const groups = [];
  const isModel = ['MODEL', 'INTERPOLATED_FORECAST'].includes(context?.row?.value_basis);
  const statSuffix = STAT_SUFFIX[context?.frame?.observation_type] || '';
  if (isModel && Number.isFinite(frameEc)) {
    let modelPrefix = 'Ước tính mô hình';
    if (context.row.value_basis === 'INTERPOLATED_FORECAST') modelPrefix = 'Ước lượng nội suy từ dự báo';
    else if (context.frame?.delivery_kind === 'FUTURE_FORECAST') {
      modelPrefix = `Dự báo mô hình${context.frame?.observation_date ? ` ${dayLabel(context.frame.observation_date)}` : ''}`;
    } else if (context.frame?.forecast?.status === 'POSTHOC_RECONSTRUCTION' || context.frame?.delivery_kind === 'HISTORICAL_RECONSTRUCTION') {
      modelPrefix = 'Tái dựng mô hình';
    }
    const familyTag = context.frame?.model?.family ? ` (${context.frame.model.family})` : '';
    const modelSource = context.source || null;
    const ecRow = { id: 'map_model_ec', label: `${modelPrefix}${familyTag} — EC quy đổi (0,0064 g/L = 1 mS/m)`, text: `${fmtEc(frameEc)} mS/m`, source: modelSource };
    const salRow = { id: 'map_model_salinity', label: `${modelPrefix}${familyTag} — Độ mặn`, text: `${fmtSalinity(frameEc * 0.0064)} g/L`, source: modelSource };
    groups.push({ key: 'SALINITY', label: GROUP_LABEL.SALINITY, rows: context?.unit === 'salinity' ? [salRow, ecRow] : [ecRow, salRow] });
  }
  for (const [key, id, label, fallbackUnit] of POPUP_ROWS) {
    if (isModel && id === 'rf_salinity' && Number.isFinite(frameEc) && context?.frame?.value_basis === 'delivery' && context?.frame?.model?.family === 'RF') continue;
    let group = groups.find(g => g.key === key);
    if (!group) { group = { key, label: GROUP_LABEL[key], rows: [] }; groups.push(group); }
    const variable = byId.get(id), point = variable?.points?.[0];
    const tidal = fallbackUnit === 'cm';   // stored in cm, shown in metres
    const unit = tidal ? 'm' : fallbackUnit;      // fixed: the series' native unit string can carry provenance notes
    const text = variable?.withheld ? 'Nội bộ (cần đăng nhập)'
      : point?.status === 'OK' && Number.isFinite(point.value) ? `${tidal ? fmtTideMetres(point.value) : byUnit(point.value, unit)} ${unit}`.trim()
      : point?.status === 'WITHHELD' ? 'Nguồn hạn chế công bố' : '—';
    const own = !isModel && Number.isFinite(frameEc) && text === '—' && (id === 'salinity' || id === 'ec');
    const shown = own ? 'x' : text;
    if (shown === '—') continue;      // a quantity without a value is not listed
    let rowLabel = label;
    if (isModel) {
      if (id === 'salinity') rowLabel = statSuffix ? `Độ mặn thực đo đối chiếu (${statSuffix})` : 'Độ mặn thực đo (đối chiếu)';
      else if (id === 'ec') rowLabel = 'EC quy đổi từ thực đo (đối chiếu)';
    } else if (id === 'salinity' && statSuffix) {
      rowLabel = `Độ mặn thực đo (${statSuffix})`;
    }
    group.rows.push({ id, label: rowLabel, text: own ? `${byUnit(id === 'ec' ? frameEc : frameEc * .0064, fallbackUnit)} ${fallbackUnit}` : text, source: point?.status === 'OK' ? point.source || variable.source : null });
  }
  return groups.filter(g => g.rows.length);
}
export function formatMonthlyLatestHeader(latest, unit = 'ec') {
  const nrt = latest?.near_realtime_summary || {};
  const ecItem = latest?.groups?.find(g => g.key === 'SALINITY')?.items?.find(i => i.id === 'ec' && i.status === 'AVAILABLE' && Number.isFinite(i.value));
  const age = nrt.latest_observed_age_days != null ? ` (cách ${nrt.latest_observed_age_days} ngày)` : '';
  if (Number.isFinite(nrt.latest_observed_salinity_g_l)) {
    if (unit === 'ec') {
      const ecVal = ecItem ? ecItem.value : nrt.latest_observed_salinity_g_l / 0.0064;
      return { value: `${fmtEc(ecVal)} mS/m`, badge: 'Ước tính', time: `EC quy đổi từ độ mặn thực đo gần nhất: ${nrt.latest_observed_salinity_date}${age}` };
    }
    return { value: `${fmtSalinity(nrt.latest_observed_salinity_g_l)} g/L`, badge: 'Thực đo', time: `Đo thực tế gần nhất: ${nrt.latest_observed_salinity_date}${age}` };
  }
  if (Number.isFinite(nrt.rf_today_g_l)) {
    if (unit === 'ec') {
      return { value: `RF hôm nay: ${fmtEc(nrt.rf_today_g_l / 0.0064)} mS/m`, badge: 'Dự báo', time: 'EC quy đổi từ dự báo RF hôm nay (không phải số đo thực tế)' };
    }
    return { value: `RF hôm nay: ${fmtSalinity(nrt.rf_today_g_l)} g/L`, badge: 'Dự báo', time: 'Dự báo RF hôm nay (không phải số đo thực tế)' };
  }
  return { value: unit === 'ec' ? 'Chưa có giá trị EC công khai' : 'Chưa có độ mặn công khai', badge: '', time: null };
}
export const STATION_ALIASES = {
  MRC_VN_019803: 'TANCHAU', TAN_CHAU: 'TANCHAU',
  MRC_VN_019804: 'MYTHUAN', MY_THUAN: 'MYTHUAN',
  MRC_VN_019805: 'MYTHO', MY_THO: 'MYTHO',
};
export function resolveCatalogStation(rawId, catalogStations = []) {
  if (!rawId || String(rawId).startsWith('RIA2_')) return null;
  const canonical = STATION_ALIASES[rawId] || rawId;
  const found = (catalogStations || []).find(
    s => s.station_id === canonical || s.station_id === rawId || s.source_codes?.includes(rawId) || s.source_codes?.includes(canonical),
  );
  return found || null;
}
export function stationPageUrl(stationId, day) {
  const params = new URLSearchParams({ id: stationId });
  if (day) params.set('date', day);
  return `station.html?${params}`;
}
export function interpolationReading(frame, unit = 'ec', enabled = true) {
  const q = quantityLabel(unit, frame), u = quantityUnit(unit), pieces = frame?.strict_segments || [];
  if (frame && !frame.observation_date) return { label: `Bối cảnh tháng ${frame.year_month} · ${q} (${u})`,
    detail: !enabled ? 'Nội suy đang tắt.' : frame.values_withheld ? 'Nét xám đứt: hình học sông; giá trị hạn chế công bố, không phải đường EC công khai.' : 'Nội suy bối cảnh tháng giữa các trạm; không phải số đo của một ngày.', valid: 0, withheld: 0 };
  let basisTag = '';
  if (frame?.value_basis === 'delivery') {
    if (frame?.delivery_kind === 'FUTURE_FORECAST') basisTag = 'Dự báo mô hình';
    else if (frame?.forecast?.status === 'POSTHOC_RECONSTRUCTION' || frame?.delivery_kind === 'HISTORICAL_RECONSTRUCTION') basisTag = 'Tái dựng mô hình';
    else basisTag = 'Mô hình AI';
  } else if (frame?.value_basis === 'model') basisTag = 'Mô hình hồi cứu';
  else if (frame?.value_basis === 'combined') basisTag = 'Đối chiếu số đo & mô hình';
  else if (frame?.value_basis === 'observed') basisTag = 'Số đo thực tế';
  const valid = pieces.filter(f => f.properties?.status === 'INTERPOLATED' && Number.isFinite(f.properties.ec_mS_m));
  const withheld = pieces.filter(f => f.properties?.status === 'WITHHELD');
  const names = [...new Set([...valid, ...withheld].map(f => f.properties.system_label || f.properties.system).filter(Boolean))];
  const bases = new Set(valid.flatMap(f => [f.properties.left_anchor?.value_basis, f.properties.right_anchor?.value_basis]));
  const points = bases.has('MODEL')
    ? (bases.has('OBSERVED') ? 'điểm quan trắc và điểm mô hình (ước tính)'
      : (frame?.forecast?.status === 'POSTHOC_RECONSTRUCTION' || frame?.delivery_kind === 'HISTORICAL_RECONSTRUCTION') ? 'điểm tái dựng mô hình (không phải số đo)'
      : 'điểm dự báo / ước tính mô hình')
    : 'điểm quan trắc cùng ngày, cùng kiểu';
  const label = `Nội suy ${q} (${u})${basisTag ? ` · ${basisTag}` : ''} · ${frameMoment(frame)}`;
  let detail = !enabled ? 'Nội suy đang tắt. Bật Nội suy để xem đoạn sông đủ điều kiện.'
    : !frame ? 'Đang tải dữ liệu của ngày đã chọn…'
    : valid.length ? `${names.join('; ')} · từ ${points}. Đường màu: giá trị ước lượng giữa các trạm; không phải số đo dọc sông.${withheld.length ? ' Nét tím đứt: hình học đoạn bị hạn chế công bố, không có giá trị EC công khai.' : ''}`
    : withheld.length ? `${names.join('; ')} · Giá trị ${q} hạn chế công bố. Nét tím đứt chỉ đánh dấu đoạn sông, không phải đường giá trị nội suy công khai.`
    : `Chưa đủ trạm ${q} hợp lệ trên cùng tuyến cho ngày, kiểu${basisTag ? ` và chế độ ${basisTag}` : ''} đã chọn.`;
  if (enabled && frame?.coverage_notes?.length) detail += ` ${frame.coverage_notes.join(' ')}`;
  return { label, detail, valid: valid.length, withheld: withheld.length };
}
export function isPresentationStation(station) {
  if (!station) return false;
  if (typeof station.presentation_ready === 'boolean') return station.presentation_ready;
  return !station.supplement && (Boolean(station.has_rf) || Boolean(station.has_intraday_2h) || (station.days || 0) >= 100);
}
export function shouldShowStationOnMap(station, { showAll = false, selectedId = null } = {}) {
  if (!station) return false;
  if (showAll) return true;
  if (selectedId && station.station_id === selectedId) return true;
  return isPresentationStation(station);
}
export function stationOptionLabel(station, duplicateName = false) {
  if (!station) return '';
  const tags = [station.has_rf ? 'RF' : null, station.has_intraday_2h ? 'Sóng 2h' : null].filter(Boolean);
  const branchPart = station.branch ? ` · ${station.branch}` : '';
  const idPart = duplicateName ? ` (${station.station_id})` : '';
  const tagPart = tags.length ? ` · ${tags.join(' + ')}` : '';
  return `${station.name || station.station_id}${branchPart}${idPart}${tagPart}`;
}
export function splitStationPickerGroups(stations = []) {
  const byName = (a, b) => String(a.name || a.station_id || '').localeCompare(String(b.name || b.station_id || ''), 'vi');
  const hasFlag = (stations || []).some(s => typeof s?.presentation_ready === 'boolean');
  const primary = [];
  const secondary = [];
  for (const s of stations || []) {
    const isPrimary = hasFlag
      ? s.presentation_ready === true
      : !s.supplement && (s.capabilities?.F || s.capabilities?.E || (s.days || 0) >= 30);
    if (isPrimary) primary.push(s);
    else secondary.push(s);
  }
  primary.sort(byName);
  secondary.sort(byName);
  return { primary, secondary };
}
export function sortStationsByCoverage(stations = []) {
  return [...(stations || [])].sort((a, b) => {
    const locA = a?.location ? 0 : 1, locB = b?.location ? 0 : 1;
    if (locA !== locB) return locA - locB;
    const readyA = isPresentationStation(a) ? 0 : 1, readyB = isPresentationStation(b) ? 0 : 1;
    if (readyA !== readyB) return readyA - readyB;
    const daysDiff = (b?.days || 0) - (a?.days || 0);
    if (daysDiff !== 0) return daysDiff;
    const kmA = Number.isFinite(a?.chainage_km) ? a.chainage_km : 999;
    const kmB = Number.isFinite(b?.chainage_km) ? b.chainage_km : 999;
    if (kmA !== kmB) return kmA - kmB;
    return String(a?.name || a?.station_id || '').localeCompare(String(b?.name || b?.station_id || ''), 'vi');
  });
}
export function shouldHideSupplementInForecast(station, frame, selectedId = null, showSupplements = false) {
  if (!station?.supplement || showSupplements) return false;
  if (selectedId && selectedId === station.station_id) return false;
  if (!frame?.observation_date || !['delivery', 'model'].includes(frame?.value_basis)) return false;
  return !frame?.daily_station_observations?.some(r => r.station === station.station_id);
}
const WORLD_EXTENT_RING = [
  [-20037508.34, -20037508.34],
  [20037508.34, -20037508.34],
  [20037508.34, 20037508.34],
  [-20037508.34, 20037508.34],
  [-20037508.34, -20037508.34],
];
function signedRingArea(ring) {
  let area = 0;
  for (let i = 0; i < ring.length - 1; i += 1) {
    area += ring[i][0] * ring[i + 1][1] - ring[i + 1][0] * ring[i][1];
  }
  return area / 2;
}
export function buildFocusMaskRings(boundaryPolygons = []) {
  const holes = [];
  for (const ring of boundaryPolygons || []) {
    if (!Array.isArray(ring) || ring.length < 4) continue;
    holes.push(signedRingArea(ring) > 0 ? ring.slice().reverse() : ring);
  }
  return holes.length ? [WORLD_EXTENT_RING, ...holes] : [];
}

// Web Mercator resolution threshold corresponding to zoom <= 7.5 (156543.03392804097 / 2**7.5 ≈ 864.79).
export const SOVEREIGNTY_MIN_RESOLUTION = 864;
export const SOVEREIGNTY_LABELS = [
  { id: 'hoang_sa', lon: 112.0, lat: 16.5, text: 'Quần đảo Hoàng Sa (Việt Nam)\n(TP. Đà Nẵng)', kind: 'archipelago' },
  { id: 'truong_sa', lon: 114.2, lat: 9.8, text: 'Quần đảo Trường Sa (Việt Nam)\n(Tỉnh Khánh Hòa)', kind: 'archipelago' },
  { id: 'bien_dong', lon: 113.0, lat: 13.5, text: 'Biển Đông', kind: 'sea' },
];
