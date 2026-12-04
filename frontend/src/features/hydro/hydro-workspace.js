import { createHydroExplorer } from './hydro-explorer.js';
import { createRiverbedPanel } from './riverbed-panel.js';
import { createCoastalPanel } from './coastal-panel.js';
import { createPropagationPanel } from './propagation-panel.js';
import { createAvailabilityPanel } from './availability-panel.js';
import { createSalinityLinkPanel } from './salinity-link-panel.js';

export const PANELS = [
  { id: 'link', label: 'Liên kết độ mặn', create: slot => createSalinityLinkPanel(slot),
    description: 'Chọn một ngày và một tuyến: EC/độ mặn theo ngày, điểm neo, miền nội suy, cao trình đáy 2018, triều và lưu lượng nếu có. Lớp không có dữ liệu được báo rõ.' },
  { id: 'riverbed', label: 'Cao trình đáy sông', create: slot => createRiverbedPanel(slot),
    description: 'Thống kê cao trình đáy khảo sát năm 2018 dọc tuyến Cửa Tiểu và Cửa Đại. Không phải mặt cắt ngang.' },
  { id: 'coastal', label: 'Mực nước ven biển', create: slot => createCoastalPanel(slot),
    description: 'Điểm GTSM ngoài khơi 2016, 2018, 2021–2024: mực nước tổng, nước dâng, chỉ triều suy ra, đối chiếu FES2022b và quan trắc Hull Vũng Tàu. Mô hình tái phân tích, không phải dự báo.' },
  { id: 'tide', label: 'Truyền triều', create: slot => createPropagationPanel(slot),
    description: 'Chế độ nghiên cứu hồi cứu 2016 và 2018: so sánh mực nước ven biển và nội địa, thành phần điều hòa, độ lệch pha, vai trò lưu lượng Tân Châu. Không phải mô hình dự báo vận hành.' },
];

export function createHydroWorkspace(host) {
  return createHydroExplorer(host, PANELS);
}

/** Data availability lives in the data-management space; it is mounted into its own host. */
export function createAvailabilityWorkspace(host) {
  host.replaceChildren();
  const panel = createAvailabilityPanel(host);
  panel.load();
  return panel;
}
