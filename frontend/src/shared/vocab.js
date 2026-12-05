/** Business wording for the interface. Technical codes stay available in "Chi tiết kỹ thuật"; here they only get a readable label.
 *  Labels never rename a quantity or unit in a way that changes its meaning (EC is not called measured salinity). */

// Display names for daily-bulletin stations (dictionary for display only; the code is kept in the details).
const STATION_NAMES = {
  BEN_DO_XUAN_DONG: 'Bến đò Xuân Đông', CAU_CHO_GAO: 'Cầu Chợ Gạo', CAU_TRUONG_CHINH_TRI: 'Cầu Trường Chính Trị', CAU_XOAI_HOT: 'Cầu Xoài Hột',
  CONG_SO_1_ST: 'Cống số 1 (ST)', CONG_SO_3_ST: 'Cống số 3 (ST)', CUA_RACH_BAO_DINH: 'Cửa rạch Bảo Định', DONG_TAM: 'Đồng Tâm', HOA_DINH: 'Hòa Định',
  LONG_HAI: 'Long Hải', MY_DIEN: 'Mỹ Điền', RACH_BANG: 'Rạch Bàng', RACH_MUONG: 'Rạch Mương', RACH_VACH: 'Rạch Vạch', TAN_MY_CHANH: 'Tân Mỹ Chánh',
  UB_XUAN_DONG_CU: 'UB Xuân Đông (cũ)', VAM_GIONG: 'Vàm Giồng', VAM_KENH: 'Vàm Kênh', VAM_NGUYEN_TAN_THANH: 'Vàm Nguyễn Tân Thành', XUAN_HOA: 'Xuân Hòa',
  MY_THO: 'Mỹ Tho', MY_THUAN: 'Mỹ Thuận', TAN_CHAU: 'Tân Châu',
};

export function stationName(code) {
  if (!code) return '';
  if (STATION_NAMES[code]) return STATION_NAMES[code];
  return String(code).toLowerCase().split('_').map(w => w.charAt(0).toUpperCase() + w.slice(1)).join(' ');
}

const TERMS = {
  chainage: 'Khoảng cách dọc sông từ cửa biển', bin: 'Đoạn khảo sát',
  PRIVATE: 'Dữ liệu nội bộ', FIXED_TIME_REPORTED: 'Số liệu tại giờ đo cố định',
  RESEARCH: 'Gồm neo tọa độ gần đúng (nghiên cứu)', STRICT: 'Chỉ neo đã xác minh',
  daily_max_2peaks: 'Lớn nhất của hai đỉnh triều trong ngày', tidal_peak_am: 'Đỉnh triều sáng', tidal_peak_pm: 'Đỉnh triều chiều', at_07h: 'Số liệu lúc 7 giờ',
  LEGACY: 'quy tắc nhãn ngày cũ', CORRECTED: 'nhãn ngày đã sửa',
  INTERPOLATED: 'Có giá trị nội suy', OUTSIDE_ANCHOR_DOMAIN: 'Ngoài miền neo', INSUFFICIENT_ANCHORS: 'Thiếu neo',
  LINEAR: 'tuyến tính', PROVISIONAL_DEFAULT_AFTER_B1: 'mặc định tạm thời',
  NO_DATA: 'Không có dữ liệu', LOW_DENSITY: 'Mật độ thấp', BRANCH_AMBIGUITY_RISK: 'Nguy cơ gắn nhầm nhánh', NARROW_SWATH: 'Dải khảo sát hẹp',
  CROSS_CHANNEL_WINDOW_CANDIDATE: 'Có đoạn phủ ngang liên tục (ứng viên, chưa kiểm chứng)', LINK_DISTANCE_LARGE: 'Liên kết xa đường sông',
  VERIFIED: 'Đã xác minh', APPROXIMATE: 'Gần đúng', PENDING: 'Chờ duyệt', UNKNOWN: 'Chưa rõ', REJECTED: 'Bị loại',
  SPRING_TOP20: 'Triều cường', NEAP_BOTTOM20: 'Triều kém',
};

export function term(key, fallback) {
  return TERMS[key] ?? fallback ?? String(key ?? '');
}

/** Technical code in parentheses after the business label, for the details level. */
export function termWithCode(key) {
  return TERMS[key] ? `${TERMS[key]} (${key})` : String(key ?? '');
}
