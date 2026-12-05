// Shared interpretation of the displayed frame: the card, legend and profile use the same date and units.
export const quantityLabel = unit => unit === 'salinity' ? 'Độ mặn quy đổi' : 'EC';
export const quantityUnit = unit => unit === 'salinity' ? 'g/L' : 'mS/m';
const number = v => v.toLocaleString('vi-VN', { maximumFractionDigits: 3 });
export function frameMoment(frame) {
  const day = frame?.observation_date || frame?.year_month || 'chưa chọn ngày';
  const type = { at_07h:'lúc 07h (GMT+7)', period_max:'cực đại theo kỳ (không gán giờ đo)',
    daily_max_2peaks:'max hai đỉnh triều', tidal_peak_am:'đỉnh triều sáng', tidal_peak_pm:'đỉnh triều chiều', max_to_morning:'cao nhất tính tới sáng' }[frame?.observation_type];
  return `${day}${type ? ` · ${type}` : ''}`;
}
export function stationReading(station, frame, unit = 'ec') {
  const row = frame?.daily_station_observations?.find(r => r.station === station.station_id);
  const q = quantityLabel(unit), u = quantityUnit(unit);
  const time = frameMoment(frame);
  let status, value;
  if (row?.value_withheld) { status = 'WITHHELD'; value = `Giá trị ${q} hạn chế công bố`; }
  else if (Number.isFinite(row?.ec_mS_m)) { status = 'AVAILABLE'; value = `${number(unit === 'salinity' ? row.ec_mS_m * .0064 : row.ec_mS_m)} ${u}`; }
  else { status = 'MISSING'; value = frame?.value_basis === 'delivery' ? `Chưa có kết quả mô hình ${q} cho trạm này ngày đang chọn` : `Trạm chưa có số đo ${q}${frame?.observation_type === 'at_07h' ? ' lúc 07h' : ''} ngày này`; }
  let kind = row?.value_basis === 'MODEL' ? frame?.delivery_kind === 'FUTURE_FORECAST' ? 'Dự báo tương lai · nghiên cứu' : 'Ước tính bổ khuyết · không phải số đo'
    : row?.converted_from_g_l && unit !== 'salinity' ? 'EC quy đổi từ độ mặn quan trắc (ước tính)' : row ? 'Số đo quan trắc' : 'Chưa có giá trị cho thời điểm đã chọn';
  if (row?.value_basis === 'MODEL' && frame?.forecast?.status === 'POSTHOC_RECONSTRUCTION') kind = 'Tái dựng quá khứ · mô hình đã học dữ liệu về sau';
  if (row?.own_history_missing) kind += ' · thiếu số đo riêng trong 7 ngày trước ngày tham chiếu';
  if (row?.value_basis === 'MODEL' && unit !== 'salinity') kind += ' · EC quy đổi từ độ mặn mô hình';
  if (row?.value_basis === 'INTERPOLATED_FORECAST') kind='Ước lượng từ dự báo hai trạm · thử nghiệm · không phải số đo';
  const friendlySource = name => name === 'tiengiang_dry_bulletins_20261129' ? 'Bản tin độ mặn Tiền Giang' : name;
  const source = row?.source_labels?.map(friendlySource).join('; ') || row?.source_ids?.map(friendlySource).join(', ') || (row?.value_basis === 'MODEL' ? 'Mô hình nghiên cứu đã lưu' : station.source_codes?.join(', ')) || 'Chưa có nguồn cho thời điểm này';
  const note=frame?.unavailable_station_reasons?.[station.station_id] || (station.location?.location_kind==='PROXY_GATE_LOCATION' ? `Đây là trạm đo${/^Cầu /i.test(station.name || '') ? ' mang tên cầu' : ''}; tọa độ đại diện đặt tại cống lân cận, chưa phải vị trí đo đã xác minh. Dùng nút Tìm cống / công trình để xem hồ sơ cống.` : '');
  return { status, name: station.name || station.station_id, value, time, kind, source, row, note };
}
export function interpolationReading(frame, unit = 'ec', enabled = true) {
  const q = quantityLabel(unit), u = quantityUnit(unit), pieces = frame?.strict_segments || [];
  if (frame && !frame.observation_date) return { label: `Bối cảnh tháng ${frame.year_month} · ${q} (${u})`,
    detail: !enabled ? 'Nội suy đang tắt.' : frame.values_withheld ? 'Nét xám đứt: hình học sông; giá trị hạn chế công bố, không phải đường EC công khai.' : 'Nội suy bối cảnh tháng giữa các trạm; không phải số đo của một ngày.', valid: 0, withheld: 0 };
  const valid = pieces.filter(f => f.properties?.status === 'INTERPOLATED' && Number.isFinite(f.properties.ec_mS_m));
  const withheld = pieces.filter(f => f.properties?.status === 'WITHHELD');
  const names = [...new Set([...valid, ...withheld].map(f => f.properties.system_label || f.properties.system).filter(Boolean))];
  const bases = new Set(valid.flatMap(f => [f.properties.left_anchor?.value_basis, f.properties.right_anchor?.value_basis]));
  const points = bases.has('MODEL') ? bases.has('OBSERVED') ? 'điểm quan trắc và điểm mô hình (ước tính)' : 'điểm dự báo / ước tính mô hình' : 'điểm quan trắc cùng ngày, cùng kiểu';
  const label = `Nội suy ${q} (${u}) · ${frameMoment(frame)}`;
  let detail = !enabled ? 'Nội suy đang tắt. Bật Nội suy để xem đoạn sông đủ điều kiện.'
    : !frame ? 'Đang tải dữ liệu của ngày đã chọn…'
    : valid.length ? `${names.join('; ')} · từ ${points}. Đường màu: giá trị ước lượng giữa các trạm; không phải số đo dọc sông.${withheld.length ? ' Nét tím đứt: hình học đoạn bị hạn chế công bố, không có giá trị EC công khai.' : ''}`
    : withheld.length ? `${names.join('; ')} · Giá trị ${q} hạn chế công bố. Nét tím đứt chỉ đánh dấu đoạn sông, không phải đường giá trị nội suy công khai.`
    : `Chưa đủ trạm ${q} hợp lệ trên cùng tuyến cho ngày và kiểu đã chọn.`;
  if (enabled && frame?.coverage_notes?.length) detail += ` ${frame.coverage_notes.join(' ')}`;
  return { label, detail, valid: valid.length, withheld: withheld.length };
}
