// Shared interpretation of the displayed frame: the card, legend and profile use the same date and units.
export const quantityLabel = (unit, frame = null) => unit === 'salinity' ? (frame?.observation_date ? 'Độ mặn' : 'Độ mặn quy đổi') : 'EC';
export const quantityUnit = unit => unit === 'salinity' ? 'g/L' : 'mS/m';
const number = v => v.toLocaleString('vi-VN', { maximumFractionDigits: 3 });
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
  else if (Number.isFinite(row?.ec_mS_m)) { status = 'AVAILABLE'; value = `${number(unit === 'salinity' ? row.ec_mS_m * .0064 : row.ec_mS_m)} ${u}`; }
  else { status = 'MISSING'; value = ['delivery', 'model'].includes(frame?.value_basis) ? `Chưa có kết quả mô hình ${q} cho trạm này ngày đang chọn` : `Trạm chưa có số đo ${q}${frame?.observation_type === 'at_07h' ? ' lúc 07h' : ''} ngày này`; }
  let kind = row?.value_basis === 'MODEL' ? frame?.delivery_kind === 'FUTURE_FORECAST' ? 'Dự báo tương lai · nghiên cứu' : 'Ước tính bổ khuyết · không phải số đo'
    : row?.converted_from_g_l && unit !== 'salinity' ? 'EC quy đổi từ độ mặn quan trắc (ước tính)' : row ? 'Số đo quan trắc' : 'Chưa có giá trị cho thời điểm đã chọn';
  if (row?.value_basis === 'MODEL' && frame?.forecast?.status === 'POSTHOC_RECONSTRUCTION') kind = 'Tái dựng quá khứ · mô hình đã học dữ liệu về sau';
  if (row?.own_history_missing) kind += ' · thiếu số đo riêng trong 7 ngày trước ngày tham chiếu';
  if (row?.value_basis === 'MODEL' && unit !== 'salinity') kind += ' · EC quy đổi từ độ mặn mô hình';
  if (row?.value_basis === 'INTERPOLATED_FORECAST') kind='Ước lượng từ dự báo hai trạm · thử nghiệm · không phải số đo';
  const friendlySource = name => name === 'tiengiang_dry_bulletins_20261129' ? 'Bản tin độ mặn Tiền Giang' : name;
  const source = row?.source_labels?.map(friendlySource).join('; ') || row?.source_ids?.map(friendlySource).join(', ') || (row?.value_basis === 'MODEL' ? 'Mô hình nghiên cứu đã lưu' : station.source_codes?.join(', ')) || 'Chưa có nguồn cho thời điểm này';
  const note=frame?.unavailable_station_reasons?.[station.station_id] || (station.location?.location_kind==='PROXY_GATE_LOCATION' ? `Đây là trạm đo${/^Cầu /i.test(station.name || '') ? ' mang tên cầu' : ''}; tọa độ đại diện đặt tại cống lân cận, chưa phải vị trí đo đã xác minh. Dùng nút Tìm cống / công trình để xem hồ sơ cống.` : !station.location && station.display_location ? 'Vị trí chỉ để hiển thị (chợ, tâm xã hoặc văn phòng), không phải điểm đo; không dùng tính khoảng cách, lý trình hay nội suy.' : station.location?.overlay ? 'Tọa độ gần đúng (APPROXIMATE) do chủ dự án duyệt 10/12/2026, lấy từ ghim bản đồ hoặc ảnh vệ tinh; điểm này chưa là mốc nội suy.' : '');
  // one short badge next to the value; the long wording stays available as a tooltip and on the station page
  let label = '';
  if (row?.value_basis === 'MODEL') label = frame?.forecast?.status === 'POSTHOC_RECONSTRUCTION' || frame?.delivery_kind === 'HISTORICAL_RECONSTRUCTION' ? 'Tái dựng'
    : frame?.delivery_kind === 'FUTURE_FORECAST' ? `Dự báo D+${frame?.model?.horizon ?? '?'}` : 'Ước tính';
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
  ['HYDRO_TIDE', 'tide_max', 'Triều thiên văn cao nhất ngày (cm)', 'cm'],
  ['HYDRO_TIDE', 'tide_range', 'Biên độ triều thiên văn ngày (cm)', 'cm'],
  ['HYDRO_TIDE', 'tide_hourly', 'Triều thiên văn theo giờ (cm) · nội bộ', 'cm'],
  ['HYDRO_TIDE', 'q_kratie', 'Lưu lượng Kratie (m³/s) · nội bộ', 'm³/s'],
  ['HYDRO_TIDE', 'wl_tanchau', 'Mực nước Tân Châu (m) · nội bộ', 'm'],
  ['HYDRO_TIDE', 'q_tanchau', 'Lưu lượng Tân Châu (m³/s)', 'm³/s'],
  ['HYDRO_TIDE', 'q_mythuan', 'Lưu lượng Mỹ Thuận (m³/s)', 'm³/s'],
  ['HYDRO_TIDE', 'wl_mythuan', 'Mực nước Mỹ Thuận (ngày) (m) · nội bộ', 'm'],
  ['HYDRO_TIDE', 'sea_level_vungtau', 'Mực nước biển Vũng Tàu (cm) · nội bộ', 'cm'],
  ['METEO', 'meteo_temp', 'Nhiệt độ TB ngày (Open-Meteo theo tọa độ) (°C)', '°C'],
  ['METEO', 'meteo_rh', 'Độ ẩm TB ngày (Open-Meteo theo tọa độ) (%)', '%'],
  ['METEO', 'meteo_precip', 'Lượng mưa ngày (Open-Meteo theo tọa độ) (mm)', 'mm'],
  ['METEO', 'meteo_wind_speed', 'Tốc độ gió TB (Open-Meteo theo tọa độ) (m/s)', 'm/s'],
  ['METEO', 'meteo_wind_dir', 'Hướng gió (Open-Meteo theo tọa độ) (°)', '°'],
  ['METEO', 'meteo_onshore_wind', 'Gió hướng vào bờ (Open-Meteo theo tọa độ) (m/s)', 'm/s'],
  ['METEO', 'meteo_et0', 'Bốc hơi tham chiếu ET0 (Open-Meteo) (mm)', 'mm'],
  ['METEO', 'onshore', 'Gió hướng vào bờ (ERA5 cửa sông) (m/s)', 'm/s'],
  ['METEO', 'along', 'Gió dọc bờ (m/s)', 'm/s'],
  ['METEO', 'msl', 'Khí áp mực biển (hPa)', 'hPa'],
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
      modelPrefix = `Dự báo mô hình${Number.isFinite(context.frame?.model?.horizon) ? ` D+${context.frame.model.horizon}` : ''}`;
    } else if (context.frame?.forecast?.status === 'POSTHOC_RECONSTRUCTION' || context.frame?.delivery_kind === 'HISTORICAL_RECONSTRUCTION') {
      modelPrefix = 'Tái dựng mô hình';
    }
    const familyTag = context.frame?.model?.family ? ` (${context.frame.model.family})` : '';
    const modelSource = context.source || null;
    const ecRow = { id: 'map_model_ec', label: `${modelPrefix}${familyTag} — EC quy đổi (0,0064 g/L = 1 mS/m)`, text: `${number(frameEc)} mS/m`, source: modelSource };
    const salRow = { id: 'map_model_salinity', label: `${modelPrefix}${familyTag} — Độ mặn`, text: `${number(frameEc * 0.0064)} g/L`, source: modelSource };
    groups.push({ key: 'SALINITY', label: GROUP_LABEL.SALINITY, rows: context?.unit === 'salinity' ? [salRow, ecRow] : [ecRow, salRow] });
  }
  for (const [key, id, label, fallbackUnit] of POPUP_ROWS) {
    if (isModel && id === 'rf_salinity' && Number.isFinite(frameEc) && context?.frame?.value_basis === 'delivery' && context?.frame?.model?.family === 'RF') continue;
    let group = groups.find(g => g.key === key);
    if (!group) { group = { key, label: GROUP_LABEL[key], rows: [] }; groups.push(group); }
    const variable = byId.get(id), point = variable?.points?.[0];
    const unit = fallbackUnit;      // fixed: the series' native unit string can carry provenance notes
    const text = variable?.withheld ? 'Nội bộ (cần đăng nhập)'
      : point?.status === 'OK' && Number.isFinite(point.value) ? `${number(point.value)} ${unit}`.trim()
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
    group.rows.push({ id, label: rowLabel, text: own ? `${number(id === 'ec' ? frameEc : frameEc * .0064)} ${fallbackUnit}` : text, source: point?.status === 'OK' ? point.source || variable.source : null });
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
      return { value: `${number(ecVal)} mS/m`, badge: 'Ước tính', time: `EC quy đổi từ độ mặn thực đo gần nhất: ${nrt.latest_observed_salinity_date}${age}` };
    }
    return { value: `${number(nrt.latest_observed_salinity_g_l)} g/L`, badge: 'Thực đo', time: `Đo thực tế gần nhất: ${nrt.latest_observed_salinity_date}${age}` };
  }
  if (Number.isFinite(nrt.rf_today_g_l)) {
    if (unit === 'ec') {
      return { value: `RF hôm nay: ${number(nrt.rf_today_g_l / 0.0064)} mS/m`, badge: 'Dự báo', time: 'EC quy đổi từ dự báo RF hôm nay (không phải số đo thực tế)' };
    }
    return { value: `RF hôm nay: ${number(nrt.rf_today_g_l)} g/L`, badge: 'Dự báo', time: 'Dự báo RF hôm nay (không phải số đo thực tế)' };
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
