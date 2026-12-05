import { createRequestGate, TIME_ZONE } from '../../api.js';
import { node, num } from '../../shared/ui.js';
import { filterMappableApprovedItems } from './approved-field-measurements-layer.js';
import { listApprovedFieldMeasurements } from './field-measurement-api.js';

const POSITION_LABELS = {
  RIVER: 'Trên sông (RIVER)',
  FIELD: 'Nội đồng (FIELD)',
};

export function toPublicApprovedFieldMeasurement(item) {
  if (!item || typeof item !== 'object' || item.status !== 'APPROVED') return null;
  const flags = Array.isArray(item.flags)
    ? item.flags.filter(flag => typeof flag === 'string' && flag.trim()).map(flag => flag.trim())
    : [];
  return {
    measurement_id: item.measurement_id == null ? null : String(item.measurement_id),
    observed_at: typeof item.observed_at === 'string' ? item.observed_at : null,
    ec_mS_m: typeof item.ec_mS_m === 'number' && Number.isFinite(item.ec_mS_m) ? item.ec_mS_m : null,
    unit_original: typeof item.unit_original === 'string' ? item.unit_original : null,
    ec_basis: typeof item.ec_basis === 'string' ? item.ec_basis : null,
    position_kind: typeof item.position_kind === 'string' ? item.position_kind : null,
    flags,
    longitude: typeof item.longitude === 'number' && Number.isFinite(item.longitude) ? item.longitude : null,
    latitude: typeof item.latitude === 'number' && Number.isFinite(item.latitude) ? item.latitude : null,
    status: 'APPROVED',
  };
}

function formatObservedAt(iso) {
  if (!iso) return '—';
  const parsed = Date.parse(iso);
  if (!Number.isFinite(parsed)) return iso;
  return `${new Date(parsed).toLocaleString('vi-VN', { timeZone: TIME_ZONE })} (UTC+7)`;
}

function formatPositionKind(kind) {
  if (!kind) return '—';
  return POSITION_LABELS[kind] || kind;
}

function formatFlags(flags) {
  return flags?.length ? flags.join(', ') : 'Không có cờ';
}

export function createPublicApprovedFieldMeasurements(
  host,
  {
    loadPage = (cursor, options) => listApprovedFieldMeasurements(cursor, options),
    pageSize = 50,
    eventTarget = globalThis.window,
    autoLoad = true,
  } = {},
) {
  if (!host) return { reload: async () => {}, loadMore: async () => {}, getItems: () => [], destroy() {} };
  const requests = createRequestGate();
  let items = [], seenIds = new Set(), seenCursors = new Set(), cursor = null, hasMore = false, total = 0, busy = false, disposed = false;

  const container = node('div', undefined, 'public-approved-field-measurements');
  const disclaimer = node(
    'p',
    'Danh sách công khai các phiếu đo EC thực địa đã duyệt. Ký hiệu tam giác tím trên bản đồ — không phải quan trắc MRC và không trộn vào chuỗi huấn luyện mô hình.',
    'subtle',
  );
  const actions = node('div', undefined, 'download-links');
  const refreshButton = node('button', 'Làm mới danh sách', 'secondary');
  refreshButton.type = 'button';
  const loadMoreButton = node('button', 'Tải thêm phiếu', 'secondary');
  loadMoreButton.type = 'button';
  loadMoreButton.hidden = true;
  actions.append(refreshButton, loadMoreButton);

  const status = node('p', 'Chưa tải phiếu đo thực địa đã duyệt.', 'subtle');
  status.setAttribute('role', 'status');

  const tableWrap = node('div', undefined, 'table-wrap');
  const table = node('table');
  const thead = node('thead');
  const headerRow = node('tr');
  for (const title of ['Thời điểm đo', 'EC chuẩn hóa (mS/m)', 'Đơn vị gốc', 'Loại vị trí', 'Cờ chất lượng', 'Mã phiếu']) {
    const th = node('th', title);
    th.scope = 'col';
    headerRow.append(th);
  }
  thead.append(headerRow);
  const tbody = node('tbody');
  table.append(thead, tbody);
  tableWrap.append(table);
  tableWrap.hidden = true;

  container.append(disclaimer, actions, status, tableWrap);
  host.replaceChildren(container);

  function publishToMap() {
    const mappable = filterMappableApprovedItems(items);
    eventTarget?.dispatchEvent?.(new CustomEvent('workspace:approved-field-measurements', { detail: mappable }));
    return mappable;
  }

  function renderRows() {
    tbody.replaceChildren();
    tableWrap.hidden = !items.length;
    for (const item of items) {
      const row = node('tr');
      const ecText = item.ec_mS_m === null ? '—' : `${num(item.ec_mS_m)} mS/m${item.ec_basis ? ` (${item.ec_basis})` : ''}`;
      for (const value of [
        formatObservedAt(item.observed_at),
        ecText,
        item.unit_original || '—',
        formatPositionKind(item.position_kind),
        formatFlags(item.flags),
        item.measurement_id || '—',
      ]) {
        row.append(node('td', String(value)));
      }
      tbody.append(row);
    }
  }

  function updateControls() {
    refreshButton.disabled = busy;
    loadMoreButton.hidden = !hasMore;
    loadMoreButton.disabled = busy || !hasMore;
  }

  async function fetchPage(append = false) {
    if (disposed || (append && (!hasMore || !cursor))) return;
    const req = requests.next();
    busy = true;
    if (!append) {
      items = [];
      seenIds = new Set();
      seenCursors = new Set();
      cursor = null;
      hasMore = false;
      total = 0;
      renderRows();
      status.textContent = 'Đang tải phiếu đo thực địa đã duyệt…';
    } else {
      status.textContent = `Đang tải thêm phiếu (${items.length}/${total})…`;
    }
    updateControls();

    try {
      const data = await loadPage(append ? cursor : null, { limit: pageSize, signal: req.signal });
      if (disposed || !req.isCurrent()) return;
      if (!data || !Array.isArray(data.items) || !Number.isSafeInteger(data.total) || data.total < 0 || typeof data.has_more !== 'boolean') {
        throw new Error('Phản hồi danh sách phiếu thực địa đã duyệt không đúng cấu trúc.');
      }
      if (data.has_more) {
        const next = data.next_cursor;
        const validCursor = next && typeof next.before_submitted_at === 'string' && typeof next.before_measurement_id === 'string';
        const cursorKey = validCursor ? `${next.before_submitted_at}|${next.before_measurement_id}` : '';
        if (!validCursor || !data.items.length || seenCursors.has(cursorKey)) {
          throw new Error('Phân trang phiếu thực địa đã duyệt không nhất quán.');
        }
        seenCursors.add(cursorKey);
        cursor = { before_submitted_at: next.before_submitted_at, before_measurement_id: next.before_measurement_id };
      } else {
        cursor = null;
      }

      for (const raw of data.items) {
        const clean = toPublicApprovedFieldMeasurement(raw);
        if (!clean) continue;
        if (clean.measurement_id && seenIds.has(clean.measurement_id)) continue;
        if (clean.measurement_id) seenIds.add(clean.measurement_id);
        items.push(clean);
      }
      total = data.total;
      hasMore = data.has_more;
      renderRows();
      const mappable = publishToMap();
      if (!items.length) {
        status.textContent = 'Chưa có phiếu đo thực địa đã duyệt nào.';
      } else if (hasMore) {
        status.textContent = `Đang hiển thị ${items.length}/${total} phiếu đã duyệt (${mappable.length} phiếu có tọa độ trên bản đồ; ký hiệu tam giác tím, không phải quan trắc MRC). Còn trang tiếp theo — nhấn "Tải thêm phiếu" để xem tiếp.`;
      } else {
        status.textContent = `Đã hiển thị toàn bộ ${items.length}/${total} phiếu đã duyệt (${mappable.length} phiếu có tọa độ trên bản đồ; ký hiệu tam giác tím, không phải quan trắc MRC).`;
      }
    } catch (error) {
      if (disposed || !req.isCurrent() || error?.name === 'AbortError') return;
      if (!append) publishToMap();
      status.textContent = append
        ? `Chưa tải thêm được phiếu đã duyệt: ${error.message} Danh sách đã tải (${items.length}/${total}) vẫn được giữ.`
        : `Chưa tải được phiếu đo thực địa đã duyệt: ${error.message}`;
    } finally {
      if (!disposed && req.isCurrent()) {
        busy = false;
        updateControls();
      }
    }
  }

  const onRefresh = () => fetchPage(false);
  const onLoadMore = () => fetchPage(true);
  refreshButton.addEventListener('click', onRefresh);
  loadMoreButton.addEventListener('click', onLoadMore);
  if (autoLoad) fetchPage(false);

  return {
    reload: () => fetchPage(false),
    loadMore: () => fetchPage(true),
    getItems: () => items.map(item => ({ ...item, flags: [...item.flags] })),
    destroy() {
      disposed = true;
      requests.next();
      refreshButton.removeEventListener('click', onRefresh);
      loadMoreButton.removeEventListener('click', onLoadMore);
      host.replaceChildren();
    },
  };
}
