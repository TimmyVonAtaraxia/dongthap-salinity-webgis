import { node } from '../shared/ui.js';
import { workspaceAPI } from '../shared/workspace-api.js';
import { ROLE_FIELD_STAFF, ROLE_INSPECTOR } from '../auth/auth-roles.js';

const STAFF_ROLES = new Set([ROLE_FIELD_STAFF, ROLE_INSPECTOR]);
const AGG_LABELS = {
  spot_07h: 'Đo 07h00',
  tidal_peak_am: 'Đỉnh triều sáng',
  tidal_peak_pm: 'Đỉnh triều chiều',
  max_to_morning: 'Max tới sáng',
};

function fmtDateVi(iso) {
  if (!iso || !/^\d{4}-\d{2}-\d{2}$/.test(iso)) return iso || '—';
  const [y, m, d] = iso.split('-');
  return `${d}/${m}/${y}`;
}

function readFileAsBase64(file) {
  if (typeof file?.arrayBuffer === 'function') {
    return file.arrayBuffer().then(buf => {
      const bytes = new Uint8Array(buf);
      let binary = '';
      for (let i = 0; i < bytes.length; i += 0x8000) {
        binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
      }
      return btoa(binary);
    });
  }
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result || '').split(',').pop() || '');
    reader.onerror = () => reject(new Error('Không đọc được tệp đã chọn.'));
    reader.readAsDataURL(file);
  });
}

export function createLiveBulletinPanel(
  host,
  role = 'PUBLIC',
  { api = workspaceAPI, onUpdated = null, onStatus = null, doc = globalThis.document, win = globalThis.window } = {},
) {
  if (!host || !STAFF_ROLES.has(role)) {
    host?.replaceChildren();
    return { reloadStatus: async () => null, destroy() { host?.replaceChildren(); } };
  }

  let disposed = false;
  let previewRows = [];

  const root = node('section', undefined, 'live-bulletin-panel');
  const head = node('div', undefined, 'live-bulletin-head');
  const titleWrap = node('div');
  titleWrap.append(
    node('h3', 'Đồng bộ bản tin mặn mới'),
    node('p', 'Bấm bất kỳ lúc nào (kể cả cách 2–3 ngày/lần): hệ thống tự gom các ngày mới trên Thủy lợi Tiền Giang, chống trùng lặp và nối thẳng vào biến latest cho dự báo AI.', 'subtle'),
  );
  const syncBtn = node('button', 'Cập nhật bản tin từ Thủy lợi Tiền Giang', 'primary');
  syncBtn.type = 'button';
  syncBtn.id = 'liveBulletinSyncBtn';
  head.append(titleWrap, syncBtn);

  const statusLine = node('p', 'Đang kiểm tra dữ liệu bản tin live…', 'live-bulletin-status');
  statusLine.id = 'liveBulletinStatus';
  statusLine.setAttribute('role', 'status');

  const scheduleLine = node('p', '', 'subtle live-bulletin-schedule');
  scheduleLine.id = 'liveBulletinSchedule';
  scheduleLine.hidden = true;

  const runsDetails = node('details', undefined, 'live-bulletin-runs');
  runsDetails.hidden = true;
  runsDetails.append(node('summary', 'Lịch sử các lần cào gần đây'));
  const runsHost = node('div', undefined, 'table-wrap');
  runsDetails.append(runsHost);

  const feedback = node('p', '', 'live-bulletin-feedback');
  feedback.id = 'liveBulletinFeedback';
  feedback.setAttribute('role', 'status');
  feedback.hidden = true;

  // Backup manual import / paste panel
  const manualDetails = node('details', undefined, 'live-bulletin-manual');
  manualDetails.append(node('summary', 'Nhập / Dán bản tin thủ công (HTML / CSV / Excel / PDF)'));
  const manualBody = node('div', undefined, 'live-bulletin-manual-body');
  manualBody.append(node(
    'p',
    'Dùng khi thuyloitiengiang.vn gián đoạn hoặc bạn tải sẵn bản tin: chọn tệp (.html, .csv, .xlsx, .pdf) hoặc mở PDF copy bảng mục II. ĐỘ MẶN TRÊN SÔNG dán vào ô dưới.',
    'subtle',
  ));

  const controls = node('div', undefined, 'live-bulletin-controls');
  const fileInput = node('input');
  fileInput.type = 'file';
  fileInput.accept = '.html,.htm,.csv,.xlsx,.xlsm,.pdf';
  fileInput.id = 'liveBulletinFile';
  const fileLabel = node('label', 'Chọn tệp bản tin');
  fileLabel.append(fileInput);

  const dateInput = node('input');
  dateInput.type = 'date';
  dateInput.id = 'liveBulletinReportDate';
  const dateLabel = node('label', 'Ngày bản tin (tuỳ chọn)');
  dateLabel.append(dateInput);

  const noteInput = node('input');
  noteInput.type = 'text';
  noteInput.maxLength = 120;
  noteInput.placeholder = 'Ví dụ: Bản tin PDF 13/12/2026';
  noteInput.id = 'liveBulletinNote';
  const noteLabel = node('label', 'Ghi chú nguồn');
  noteLabel.append(noteInput);

  controls.append(fileLabel, dateLabel, noteLabel);

  const textArea = node('textarea');
  textArea.id = 'liveBulletinPaste';
  textArea.rows = 5;
  textArea.placeholder = 'Hoặc dán trực tiếp bảng mục II. ĐỘ MẶN TRÊN SÔNG từ PDF / trang web vào đây…';
  const textLabel = node('label', 'Dán văn bản bảng mặn');
  textLabel.append(textArea);

  const manualActions = node('div', undefined, 'live-bulletin-actions');
  const previewBtn = node('button', 'Xem trước bảng trích xuất', 'secondary');
  previewBtn.type = 'button';
  previewBtn.id = 'liveBulletinPreviewBtn';
  const commitBtn = node('button', 'Lưu vào kho live & cập nhật dự báo', 'primary');
  commitBtn.type = 'button';
  commitBtn.id = 'liveBulletinCommitBtn';
  commitBtn.disabled = true;
  manualActions.append(previewBtn, commitBtn);

  const previewHost = node('div', undefined, 'live-bulletin-preview');
  previewHost.id = 'liveBulletinPreviewHost';

  manualBody.append(controls, textLabel, manualActions, previewHost);
  manualDetails.append(manualBody);
  root.append(head, statusLine, scheduleLine, feedback, runsDetails, manualDetails);
  host.replaceChildren(root);

  function showFeedback(text, isError = false) {
    feedback.textContent = text;
    feedback.dataset.kind = isError ? 'error' : 'ok';
    feedback.hidden = !text;
  }

  function fmtStampVn(iso) {
    if (!iso) return '—';
    const ms = Date.parse(iso);
    if (!Number.isFinite(ms)) return iso;
    return new Intl.DateTimeFormat('vi-VN', {
      timeZone: 'Asia/Ho_Chi_Minh', day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false,
    }).format(new Date(ms));
  }

  function renderScheduler(sched) {
    if (!sched) {
      scheduleLine.hidden = true;
      runsDetails.hidden = true;
      return;
    }
    const nextText = sched.next_run_at_vn ? fmtStampVn(sched.next_run_at_vn) : '—';
    const last = sched.last_run;
    const lastText = last ? ` · Lần gần nhất: ${fmtStampVn(last.finished_at_utc || last.started_at_utc)} (${last.status === 'SUCCESS' ? `OK, +${last.added_rows || 0} dòng` : `Lỗi: ${last.error || 'không rõ'}`})` : '';
    scheduleLine.textContent = `Lịch tự động: ${sched.schedule_label || '09:00 & 17:00 hằng ngày'} · Kế tiếp: ${nextText}${lastText}`;
    scheduleLine.hidden = false;

    const runs = Array.isArray(sched.recent_runs) ? sched.recent_runs : [];
    if (!runs.length) {
      runsDetails.hidden = true;
      return;
    }
    const triggerMap = { SCHEDULED: 'Tự động', STARTUP_CATCHUP: 'Cào bù', MANUAL: 'Thủ công' };
    const table = node('table');
    const thead = node('thead');
    const hrow = node('tr');
    for (const h of ['Thời điểm', 'Kiểu', 'Trạng thái', 'Bài / Dòng mới', 'Ghi chú']) hrow.append(node('th', h));
    thead.append(hrow);
    const tbody = node('tbody');
    for (const r of runs) {
      const tr = node('tr');
      tr.append(
        node('td', fmtStampVn(r.finished_at_utc || r.started_at_utc)),
        node('td', triggerMap[r.trigger] || r.trigger || '—'),
        node('td', r.status === 'SUCCESS' ? 'Thành công' : 'Lỗi'),
        node('td', `${r.fetched_articles ?? 0} bài / +${r.added_rows ?? 0} dòng`),
        node('td', r.error || (r.new_dates?.length ? r.new_dates.map(fmtDateVi).join(', ') : 'Không có bản tin mới')),
      );
      tbody.append(tr);
    }
    table.append(thead, tbody);
    runsHost.replaceChildren(table);
    runsDetails.hidden = false;
  }

  function renderStatus(info) {
    if (!info) return;
    const latest = fmtDateVi(info.latest_observation_date);
    const age = Number.isFinite(info.age_days) ? (info.age_days === 0 ? 'hôm nay' : `cách đây ${info.age_days} ngày`) : 'chưa rõ';
    statusLine.textContent = `Số đo mới nhất: ${latest} (${age}) · ${info.station_count || 0} trạm · ${info.row_count || 0} dòng live · Ghép động latest đang bật.`;
    renderScheduler(info.scheduler);
    onStatus?.(info);
  }

  function emitUpdated(detail) {
    onUpdated?.(detail);
    win?.dispatchEvent?.(new CustomEvent('workspace:live-bulletins-updated', { detail }));
  }

  async function reloadStatus() {
    try {
      const data = await api('/station-research/live-bulletins/status');
      if (!disposed) renderStatus(data);
      return data;
    } catch (error) {
      if (!disposed) statusLine.textContent = `Chưa đọc được trạng thái bản tin live: ${error.message}`;
      return null;
    }
  }

  function renderPreview(data) {
    previewHost.replaceChildren();
    previewRows = Array.isArray(data?.rows) ? data.rows.map(r => ({ ...r, _checked: true })) : [];
    for (const warn of data?.warnings || []) {
      previewHost.append(node('p', warn, 'notice'));
    }
    if (!previewRows.length) {
      commitBtn.disabled = true;
      return;
    }
    const summary = node('p', `Trích xuất được ${previewRows.length} dòng số đo${data?.report_date ? ` (mốc báo cáo ${fmtDateVi(data.report_date)})` : ''}. Kiểm tra nhanh rồi bấm Lưu.`, 'subtle');
    const wrap = node('div', undefined, 'table-wrap');
    const table = node('table');
    const thead = node('thead');
    const headRow = node('tr');
    for (const h of ['Chọn', 'Trạm', 'Ngày đo', 'Kiểu đo', 'Độ mặn (g/L)', 'Ghi chú']) {
      headRow.append(node('th', h));
    }
    thead.append(headRow);
    const tbody = node('tbody');
    previewRows.forEach((row, index) => {
      const tr = node('tr');
      const chk = node('input');
      chk.type = 'checkbox';
      chk.checked = true;
      chk.setAttribute('aria-label', `Chọn dòng ${index + 1}`);
      chk.addEventListener('change', () => {
        row._checked = chk.checked;
        commitBtn.disabled = !previewRows.some(item => item._checked);
      });
      const tdChk = node('td');
      tdChk.append(chk);

      const valInput = node('input');
      valInput.type = 'number';
      valInput.step = '0.01';
      valInput.min = '0';
      valInput.max = '45';
      valInput.value = String(row.value_g_l ?? '');
      valInput.className = 'live-bulletin-val-input';
      valInput.addEventListener('change', () => {
        const parsed = Number.parseFloat(valInput.value);
        if (Number.isFinite(parsed) && parsed >= 0 && parsed <= 45) row.value_g_l = parsed;
      });
      const tdVal = node('td');
      tdVal.append(valInput);

      tr.append(
        tdChk,
        node('td', `${row.station_label || row.station} (${row.station})`),
        node('td', fmtDateVi(row.observation_date)),
        node('td', AGG_LABELS[row.aggregation] || row.aggregation),
        tdVal,
        node('td', row.clock_text || ''),
      );
      tbody.append(tr);
    });
    table.append(thead, tbody);
    wrap.append(table);
    previewHost.append(summary, wrap);
    commitBtn.disabled = false;
  }

  async function runSync() {
    syncBtn.disabled = true;
    showFeedback('');
    statusLine.textContent = 'Đang kiểm tra và kéo bản tin mới từ Thủy lợi Tiền Giang…';
    try {
      const result = await api('/station-research/live-bulletins/sync', {
        method: 'POST',
        body: { since_days: 30, max_articles: 15 },
        timeoutMs: 60_000,
      });
      if (disposed) return null;
      if (result.status) renderStatus(result.status);
      if (result.added_rows > 0) {
        const datesText = (result.new_dates || []).map(fmtDateVi).join(', ');
        showFeedback(`Đã thêm ${result.added_rows} dòng số đo mới (${datesText}). Dự báo 7 ngày và biểu đồ trạm đã tự dùng mốc mới.`);
        emitUpdated(result);
      } else {
        showFeedback(`Chưa có bản tin nào mới hơn ${fmtDateVi(result.status?.latest_observation_date)} (đã kiểm tra ${result.fetched_articles} bài gần đây).`);
      }
      return result;
    } catch (error) {
      if (!disposed) {
        showFeedback(error.message, true);
        reloadStatus();
      }
      return null;
    } finally {
      if (!disposed) syncBtn.disabled = false;
    }
  }

  async function runPreview() {
    previewBtn.disabled = true;
    commitBtn.disabled = true;
    showFeedback('');
    try {
      const file = fileInput.files?.[0] || null;
      const body = {
        filename: file?.name || null,
        content_base64: file ? await readFileAsBase64(file) : null,
        pasted_text: file ? null : (textArea.value || ''),
        report_date: dateInput.value || null,
      };
      const data = await api('/station-research/live-bulletins/preview', {
        method: 'POST',
        body,
        timeoutMs: 30_000,
      });
      if (disposed) return null;
      renderPreview(data);
      return data;
    } catch (error) {
      if (!disposed) showFeedback(error.message, true);
      return null;
    } finally {
      if (!disposed) previewBtn.disabled = false;
    }
  }

  async function runCommit() {
    const selected = previewRows
      .filter(r => r._checked)
      .map(({ _checked, ec_mS_m, ...rest }) => rest);
    if (!selected.length) return null;
    commitBtn.disabled = true;
    showFeedback('');
    try {
      const result = await api('/station-research/live-bulletins/commit', {
        method: 'POST',
        body: { rows: selected, source_note: noteInput.value || '' },
        timeoutMs: 30_000,
      });
      if (disposed) return null;
      if (result.status) renderStatus(result.status);
      const datesText = (result.new_dates || []).map(fmtDateVi).join(', ');
      showFeedback(`Đã lưu ${result.added_rows} dòng vào kho live${datesText ? ` (${datesText})` : ''}. Biểu đồ và biến latest dự báo đã cập nhật.`);
      previewRows = [];
      previewHost.replaceChildren();
      emitUpdated(result);
      return result;
    } catch (error) {
      if (!disposed) {
        showFeedback(error.message, true);
        commitBtn.disabled = false;
      }
      return null;
    }
  }

  syncBtn.addEventListener('click', runSync);
  previewBtn.addEventListener('click', runPreview);
  commitBtn.addEventListener('click', runCommit);

  const initialPromise = reloadStatus();
  return {
    reloadStatus,
    ready: initialPromise,
    destroy() {
      disposed = true;
      syncBtn.removeEventListener('click', runSync);
      previewBtn.removeEventListener('click', runPreview);
      commitBtn.removeEventListener('click', runCommit);
      host.replaceChildren();
    },
  };
}
