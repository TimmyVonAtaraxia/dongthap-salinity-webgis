import { node, num } from '../../shared/ui.js';
import { convertMsPerMToSalinity } from './ec-unit-conversion.js';
import { listMyFieldMeasurements } from './field-measurement-api.js';

const STATUS_LABELS = {
  PENDING: 'Chờ duyệt',
  APPROVED: 'Đã duyệt',
  REJECTED: 'Từ chối',
};
const POSITION_LABELS = {
  RIVER: 'Trên sông',
  FIELD: 'Nội đồng',
};
const EC_BASIS_LABELS = {
  EC25: 'Chuẩn hóa 25°C',
  RAW: 'Đo trực tiếp',
  UNKNOWN: 'Chưa rõ',
};
const FLAG_LABELS = {
  REVIEW_HIGH: 'Giá trị cao, cần xem kỹ',
  CALIBRATION_UNVERIFIED: 'Chưa xác minh hiệu chuẩn',
  NO_EC25: 'Chưa quy đổi 25°C',
};

export function createMyFieldMeasurementsList(host) {
  const details = node('details');
  details.append(node('summary', 'Phiếu của tôi'));
  const status = node('p', 'Đang tải phiếu của tôi…', 'subtle');
  const rows = node('div');
  const more = node('button', 'Tải thêm phiếu', 'secondary'); more.type = 'button'; more.hidden = true;
  details.append(status, rows, more); host.append(details);
  let cursor = null, loaded = 0, serial = 0;
  async function load(append = false) {
    const ticket = ++serial;
    if (!append) { cursor = null; loaded = 0; rows.replaceChildren(); }
    more.disabled = true;
    try {
      const data = await listMyFieldMeasurements(cursor);
      if (ticket !== serial) return;
      if (!Array.isArray(data.items) || !Number.isSafeInteger(data.total)) throw new Error('Trang phiếu của tôi không hợp lệ.');
      for (const item of data.items || []) {
        const flags = Array.isArray(item.flags) && item.flags.length
          ? ` · lưu ý: ${item.flags.map(f => FLAG_LABELS[f] || f).join(', ')}`
          : '';
        const note = item.review_note ? ` · ghi chú duyệt: ${item.review_note}` : '';
        const basis = EC_BASIS_LABELS[item.ec_basis] || item.ec_basis || '—';
        const position = POSITION_LABELS[item.position_kind] || item.position_kind || '—';
        const statusLabel = STATUS_LABELS[item.status] || item.status || '—';
        const sal = Number.isFinite(item.ec_mS_m) ? `${num(convertMsPerMToSalinity(item.ec_mS_m))} g/L · ` : '';
        rows.append(node('p', `${statusLabel} · ${sal}EC ${num(item.ec_mS_m)} mS/m (${item.unit_original || '—'}, ${basis}) · ${position}${item.structure_name ? ` · ${item.structure_name}` : ''} · thiết bị ${item.device || '—'} · đo ${item.observed_at}${flags}${note}`));
      }
      loaded += data.items.length;
      cursor = data.next_cursor;
      more.hidden = !data.has_more;
      status.textContent = `Đang hiển thị ${loaded}/${data.total} phiếu đã gửi.`;
    } catch (error) { if (ticket === serial) status.textContent = error.message; }
    finally { if (ticket === serial) more.disabled = false; }
  }
  more.addEventListener('click', () => load(true));
  details.addEventListener('toggle', () => { if (details.open) load(); });
  return load;
}
