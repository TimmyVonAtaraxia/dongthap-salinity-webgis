import { TIME_ZONE } from '../../api.js';
import { node, num } from '../../shared/ui.js';
import { googleMapsUrl } from '../../shared/location-picker.js';
import { convertMsPerMToSalinity } from './ec-unit-conversion.js';
import { listPendingFieldMeasurements, reviewFieldMeasurement } from './field-measurement-api.js';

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

function mapFlagLabel(flag) {
  return FLAG_LABELS[flag] || flag;
}

function formatTime(iso) {
  if (!iso) return '—';
  const parsed = Date.parse(iso);
  if (!Number.isFinite(parsed)) return String(iso);
  return `${new Date(parsed).toLocaleString('vi-VN', { timeZone: TIME_ZONE })} (UTC+7)`;
}

function formatCoordinates(item) {
  if (!Number.isFinite(item?.latitude) || !Number.isFinite(item?.longitude)) return 'Chưa có tọa độ hợp lệ';
  return `${item.latitude.toFixed(6)}°B, ${item.longitude.toFixed(6)}°Đ`;
}

export function reviewDetailEntries(item) {
  const flags = Array.isArray(item?.flags) ? item.flags.filter(Boolean).map(mapFlagLabel) : [];
  const basisLabel = EC_BASIS_LABELS[item?.ec_basis] || '';
  const sal = Number.isFinite(item?.ec_mS_m) ? convertMsPerMToSalinity(item.ec_mS_m) : null;
  return [
    ['Người gửi', item?.submitted_by || '—'],
    ['Thời điểm đo', formatTime(item?.observed_at)],
    ['Thời điểm gửi', formatTime(item?.submitted_at)],
    ['Độ mặn quy đổi', sal !== null ? `${num(sal)} g/L` : '—'],
    ['EC chuẩn hóa', Number.isFinite(item?.ec_mS_m) ? `${num(item.ec_mS_m)} mS/m${basisLabel && item?.ec_basis !== 'UNKNOWN' ? ` (${basisLabel})` : ''}` : '—'],
    ['Đơn vị nhập', item?.unit_original || '—'],
    ['Công trình', item?.structure_name ? `${item.structure_name} (${item.structure_id})` : 'Không gắn với công trình'],
    ['Loại vị trí', POSITION_LABELS[item?.position_kind] || item?.position_kind || '—'],
    ['Tọa độ (WGS84)', formatCoordinates(item)],
    ['Mã thiết bị', item?.device || '—'],
    ['Ngày hiệu chuẩn', item?.calibrated_at || 'Chưa khai báo'],
    ['Nhiệt độ nước', Number.isFinite(item?.water_temp_degC) ? `${num(item.water_temp_degC)} °C` : 'Chưa khai báo'],
    ['Lưu ý chất lượng', flags.length ? flags.join(', ') : 'Không có lưu ý'],
  ];
}

export function createFieldMeasurementReviewQueue(
  host,
  onReviewed = () => {},
  {
    listPending = listPendingFieldMeasurements,
    submitReview = reviewFieldMeasurement,
    eventTarget = globalThis.window,
  } = {},
) {
  const panel = node('details');
  panel.open = true;
  panel.append(node('summary', 'Hàng chờ duyệt · cán bộ kiểm tra'));
  const controls = node('div', undefined, 'download-links');
  const refresh = node('button', 'Làm mới hàng chờ', 'secondary');
  refresh.type = 'button';
  controls.append(refresh);
  const status = node('p', 'Đang đọc hàng chờ…', 'subtle');
  status.setAttribute('role', 'status');
  const queue = node('div', undefined, 'review-queue-list');
  const more = node('button', 'Tải thêm phiếu', 'secondary');
  more.type = 'button';
  more.hidden = true;
  panel.append(controls, status, queue, more);
  host.append(panel);

  let cursor = null, loaded = 0, serial = 0;

  async function load(append = false) {
    const ticket = ++serial;
    if (!append) {
      cursor = null;
      loaded = 0;
      queue.replaceChildren();
    }
    refresh.disabled = true;
    more.disabled = true;
    status.textContent = append ? 'Đang tải thêm phiếu chờ duyệt…' : 'Đang đọc hàng chờ duyệt…';
    try {
      const data = await listPending(cursor);
      if (ticket !== serial) return;
      if (!Array.isArray(data.items) || !Number.isSafeInteger(data.total)) {
        throw new Error('Trang hàng chờ không hợp lệ.');
      }
      for (const item of data.items || []) {
        const row = node('article', undefined, 'source-card review-card');
        const salHead = Number.isFinite(item.ec_mS_m) ? `${num(convertMsPerMToSalinity(item.ec_mS_m))} g/L · EC ${num(item.ec_mS_m)} mS/m` : '—';
        const heading = node(
          'p',
          `${salHead} · ${POSITION_LABELS[item.position_kind] || item.position_kind || '—'} · Người gửi: ${item.submitted_by || '—'}`,
          'review-card-heading',
        );
        row.append(heading);
        if (Array.isArray(item.flags) && item.flags.length) {
          row.append(node('p', `Cảnh báo cần xem kỹ: ${item.flags.map(mapFlagLabel).join(', ')}`, 'review-flag-warning'));
        }
        const dl = node('dl', undefined, 'review-detail-grid');
        for (const [label, value] of reviewDetailEntries(item)) {
          const entry = node('div');
          entry.append(node('dt', label), node('dd', String(value)));
          dl.append(entry);
        }
        row.append(dl);

        const actionsRow = node('div', undefined, 'review-card-actions');
        if (Number.isFinite(item.longitude) && Number.isFinite(item.latitude)) {
          const mapBtn = node('button', 'Xem tọa độ trên bản đồ', 'secondary');
          mapBtn.type = 'button';
          mapBtn.addEventListener('click', () => {
            if (globalThis.location) globalThis.location.hash = 'observations';
            eventTarget?.dispatchEvent?.(new CustomEvent('workspace:focus-coordinate', {
              detail: { coordinate: [item.longitude, item.latitude], zoom: 13 },
            }));
          });
          const gmap = node('a', 'Mở trên Google Maps ↗', 'loc-gmap-link');
          gmap.href = googleMapsUrl(item.latitude, item.longitude);
          gmap.target = '_blank';
          gmap.rel = 'noopener';
          actionsRow.append(mapBtn, gmap);
        }

        const note = node('input');
        note.type = 'text';
        note.placeholder = 'Ghi chú duyệt / lý do từ chối';
        note.setAttribute('aria-label', `Ghi chú duyệt cho phiếu ${item.measurement_id}`);
        actionsRow.append(note);

        const decisionButtons = [];
        for (const decision of ['APPROVED', 'REJECTED']) {
          const button = node('button', decision === 'APPROVED' ? 'Duyệt' : 'Từ chối', decision === 'APPROVED' ? undefined : 'secondary');
          button.type = 'button';
          decisionButtons.push(button);
          button.addEventListener('click', async () => {
            for (const btn of decisionButtons) btn.disabled = true;
            note.disabled = true;
            try {
              await submitReview(item.measurement_id, decision, note.value);
              await load(false);
              onReviewed();
            } catch (error) {
              status.textContent = error.message;
              for (const btn of decisionButtons) btn.disabled = false;
              note.disabled = false;
            }
          });
          actionsRow.append(button);
        }
        row.append(actionsRow);
        queue.append(row);
      }
      loaded += data.items.length;
      cursor = data.next_cursor;
      more.hidden = !data.has_more;
      status.textContent = data.total === 0
        ? 'Không có phiếu thực địa nào đang chờ duyệt.'
        : `Đang hiển thị ${loaded}/${data.total} phiếu chờ duyệt. Kiểm tra đầy đủ giá trị EC, đơn vị gốc, tọa độ, thiết bị, ngày hiệu chuẩn và cờ cảnh báo trước khi duyệt.`;
    } catch (error) {
      if (ticket === serial) status.textContent = error.message;
    } finally {
      if (ticket === serial) {
        refresh.disabled = false;
        more.disabled = false;
      }
    }
  }

  refresh.addEventListener('click', () => load(false));
  more.addEventListener('click', () => load(true));
  load(false);
  return load;
}
