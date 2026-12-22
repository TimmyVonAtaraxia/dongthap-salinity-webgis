import { node } from '../../shared/ui.js';
import { ROLE_FIELD_STAFF, ROLE_INSPECTOR } from '../../auth/auth-roles.js';
import { loadApprovedFieldMeasurementsForMap } from './approved-field-measurements-layer.js';
import { createFieldMeasurementSubmissionForm } from './field-measurement-submission-form.js';
import { createMyFieldMeasurementsList } from './my-field-measurements-list.js';
import { createFieldMeasurementReviewQueue } from './field-measurement-review-queue.js';

export function mountFieldMeasurementPanelForRole(host, role = 'PUBLIC', { reloadApproved } = {}) {
  if (!host) return { loadApproved: async () => {}, destroy() {} };
  const panel = node('section', undefined, 'panel field-measurements');
  const title = role === ROLE_FIELD_STAFF
    ? 'Gửi phiếu đo độ mặn'
    : role === ROLE_INSPECTOR
      ? 'Duyệt phiếu đo độ mặn'
      : 'Phiếu đo độ mặn';
  const subtitle = role === ROLE_FIELD_STAFF
    ? 'Nhập kết quả đo độ mặn (g/L) hoặc độ dẫn điện (EC) và chọn vị trí đo để gửi cán bộ kiểm tra duyệt.'
    : role === ROLE_INSPECTOR
      ? 'Xem thông tin chi tiết, vị trí tọa độ và duyệt phiếu đo độ mặn do cán bộ đo gửi lên.'
      : 'Danh sách các phiếu đo độ mặn đã được duyệt.';
  panel.append(node('h3', title), node('p', subtitle, 'subtle'));
  let destroyForm = () => {};
  let loadApproved;
  if (typeof reloadApproved === 'function') {
    loadApproved = reloadApproved;
  } else {
    loadApproved = loadApprovedFieldMeasurementsForMap(panel);
  }
  if (role === ROLE_FIELD_STAFF) {
    const mine = createMyFieldMeasurementsList(panel);
    destroyForm = createFieldMeasurementSubmissionForm(panel, mine);
  }
  if (role === ROLE_INSPECTOR) createFieldMeasurementReviewQueue(panel, loadApproved);
  host.replaceChildren(panel);
  return {
    loadApproved,
    destroy() {
      if (typeof reloadApproved !== 'function') loadApproved.cancel?.();
      destroyForm();
      host.replaceChildren();
    },
  };
}
