// Text for the bulletin box of a structure: field-side readings, not river salinity. Pure, no DOM.
const ACTION = { TAKING_WATER: 'lấy nước', DRAINING: 'xả nước', FREE_FLOW: 'vận hành tự do', CLOSED: 'đóng' };
const STATUS = { TAKING_WATER: 'đang lấy', DRAINING: 'đang xả', FREE_FLOW: 'tự do', CLOSED: 'đóng' };
const SIDE = { EAST: 'phía Đông', WEST: 'phía Tây' };

const day = value => (value ? value.split('-').reverse().join('/') : '–');
const num = (value, digits = 2) => (value == null ? '–' : value.toFixed(digits).replace('.', ','));

export function bulletinSummary(data) {
  const points = (data.points || []).map(p => `${p.point_name} · ${SIDE[p.section] || ''} · ${p.readings} ngày · ${day(p.first)} – ${day(p.last)}`).join('; ');
  const rows = (data.readings || []).map(r => [
    day(r.observed_date),
    r.water_level_m != null ? `${num(r.water_level_m)} m` : (STATUS[r.gate_status] || '–'),
    num(r.salinity_gate_g_l),
    num(r.salinity_200m_g_l),
    r.rain_mm != null ? `${String(r.rain_mm).replace('.', ',')} mm` : '–',
  ]);
  const operations = (data.operations || []).map(o => `${day(o.operation_date)}: ${ACTION[o.action] || o.action}${o.planned ? '' : ' (khác kế hoạch)'}`);
  return {
    points,
    rows,
    operations,
    empty: rows.length || operations.length ? '' : 'Bản tin thủy lợi Tiền Giang chưa có điểm đo hoặc ghi vận hành mang tên công trình này.',
    warning: data.ambiguous ? 'Có nhiều hồ sơ công trình trùng tên; điểm đo có thể thuộc hồ sơ khác cùng tên.' : '',
  };
}
