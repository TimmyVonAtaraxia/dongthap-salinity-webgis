import { requestJSON } from '../api.js';
import { ROLE_INSPECTOR } from '../auth/auth-roles.js';
import { getCurrentRole } from '../auth/auth-service.js';
import { whenDatabase } from '../shared/capabilities.js';
import { forecastMonthFromToday, validMonth } from '../shared/forecast-contract.js';
import { node, num } from '../shared/ui.js';

export const FORECAST_ISSUE_SCHEDULE_CODE = 'MONTHLY_D06_PREV';

export function issueRow(item) {
  const { slot, events = [], issue, score } = item;
  return {
    month: String(slot.target_month).slice(0, 7), station: slot.station_key,
    status: issue?.issue_status || (events.some(event => event.event_type === 'MISSED') ? 'MISSED' : 'SCHEDULED'),
    forecast: issue ? `${num(issue.predicted_ec_mS_m)} mS/m` : '—',
    label: score ? `${num(score.observed_ec_mS_m)} mS/m (${score.obs_source})` : 'Chưa có nhãn',
    error: score ? `${num(score.abs_error_mS_m)} mS/m` : '—',
  };
}

export function scoreSummary(summary) {
  if (!summary.by_source) return 'Cần cập nhật máy chủ để xem sai số riêng theo nguồn MRC và EC25 thực địa.';
  return [['MRC', 'MRC'], ['FIELD_APPROVED', 'EC25 thực địa đã duyệt']].map(([source, label]) => {
    const metrics = summary.by_source[source] || {};
    const primary = metrics.on_time_n_scored
      ? `Đúng hạn: MAE ${num(metrics.on_time_mae_mS_m)} mS/m (n=${metrics.on_time_n_scored}).`
      : 'Đúng hạn: chưa có EC tháng đủ điều kiện để chấm — mới kiểm chứng hạ tầng phát hành.';
    const late = metrics.late_n_scored
      ? `Phát hành trễ: MAE ${num(metrics.late_mae_mS_m)} mS/m (n=${metrics.late_n_scored}), báo cáo riêng.`
      : 'Phát hành trễ: chưa có điểm đủ điều kiện.';
    return `${label} · ${primary} ${late}`;
  }).join(' ');
}

export function formatIssueTriggerItem(item) {
  const station = item?.station || 'Không rõ trạm';
  const status = item?.status || 'UNKNOWN';
  if (status === 'ON_TIME' || status === 'LATE') {
    const label = status === 'ON_TIME' ? 'Đã phát hành đúng hạn (ON_TIME)' : 'Đã phát hành trễ (LATE · báo cáo tách khỏi đúng hạn)';
    const ec = Number.isFinite(item.predicted_ec_mS_m) ? `${num(item.predicted_ec_mS_m)} mS/m` : '—';
    return {
      station,
      status,
      ok: true,
      text: `${station}: ${label} · EC ${ec}${item.issue_id ? ` · mã ${item.issue_id}` : ''}${item.issued_at ? ` · lúc ${item.issued_at}` : ''}.`,
    };
  }
  if (status === 'MISSED') {
    return {
      station,
      status,
      ok: false,
      text: `${station}: Bỏ lỡ (MISSED${item.http_status ? ` · HTTP ${item.http_status}` : ''}) — ${item.reason || 'Thiếu đầu vào hoặc không chạy được mô hình.'}`,
    };
  }
  return {
    station,
    status,
    ok: false,
    text: `${station}: Lỗi (${status}${item.http_status ? ` · HTTP ${item.http_status}` : ''}) — ${item.reason || 'Không tạo được bản phát hành cho trạm này.'}`,
  };
}

export function summarizeIssueTriggerResponse(response) {
  if (!response || !Array.isArray(response.items)) {
    throw new Error('Phản hồi phát hành không đúng cấu trúc danh sách theo từng trạm.');
  }
  const entries = response.items.map(formatIssueTriggerItem);
  const succeeded = entries.filter(entry => entry.ok);
  const failed = entries.filter(entry => !entry.ok);
  const target = response.target_month || 'đã chọn';
  let summary;
  if (!entries.length) {
    summary = `Tháng ${target}: API không trả về trạng thái trạm nào.`;
  } else if (failed.length === 0 && succeeded.length >= 3) {
    summary = `Tháng ${target}: đã phát hành cho cả ${succeeded.length} trạm (${succeeded.map(entry => `${entry.station}: ${entry.status}`).join(', ')}).`;
  } else if (succeeded.length === 0) {
    summary = `Tháng ${target}: chưa phát hành được trạm nào (${failed.length} trạm lỗi hoặc bỏ lỡ). Xem chi tiết từng trạm bên dưới.`;
  } else {
    summary = `Tháng ${target}: kết quả hỗn hợp — ${succeeded.length} trạm đã tạo bản phát hành, ${failed.length} trạm lỗi hoặc bỏ lỡ. Xem chi tiết từng trạm bên dưới.`;
  }
  return { summary, entries, succeededCount: succeeded.length, failedCount: failed.length };
}

export function describeIssueApiError(error) {
  const status = error?.status;
  if (status === 401) return 'Chưa đăng nhập hoặc phiên đã hết hạn (HTTP 401). Đăng nhập lại bằng tài khoản Người kiểm tra (INSPECTOR).';
  if (status === 403) return 'Không đủ quyền phát hành dự báo (HTTP 403). Chỉ Người kiểm tra (INSPECTOR) mới được tạo bản phát hành theo lịch.';
  if (status === 409) return `Bản phát hành đã tồn tại (HTTP 409): ${error.message}`;
  if (status === 422) return `Chưa thỏa điều kiện phát hành theo lịch (HTTP 422): ${error.message}`;
  if (status === 503) return `Kho lưu trữ phát hành chưa sẵn sàng (HTTP 503): ${error.message}`;
  return `Không gọi được API phát hành: ${error?.message || 'Lỗi kết nối.'}`;
}

export function createForecastIssuePanel(
  host,
  {
    load = () => whenDatabase(() => requestJSON('/forecast-issues')),
    issue = payload => requestJSON('/forecast-issues', { method: 'POST', body: payload, timeoutMs: 120_000 }),
    role = getCurrentRole,
    eventTarget = globalThis.window,
    defaultMonth = () => forecastMonthFromToday(1),
  } = {},
) {
  const panel = node('details', undefined, 'mv-issue-ledger');
  panel.append(node('summary', 'Sổ phát hành và sai số vận hành thật'));
  const note = node('p', 'Lịch MONTHLY_D06_PREV: 09:00 ngày 06 tháng trước. Bản MISSED và LATE được giữ riêng; dự báo đã lưu thủ công không phải bản phát hành mù. Sai số MRC và EC25 thực địa báo cáo riêng vì cơ sở nhiệt độ của MRC chưa được xác nhận.', 'subtle');

  const triggerSection = node('section', undefined, 'mv-issue-trigger');
  if (triggerSection.dataset) triggerSection.dataset.visibleForRoles = ROLE_INSPECTOR;
  triggerSection.append(
    node('h4', 'Phát hành dự báo theo lịch (chỉ Người kiểm tra)'),
    node(
      'p',
      'Lịch MONTHLY_D06_PREV: 09:00 ngày 06 của tháng trước (UTC+7). API không phát hành cho tháng hiện tại/quá khứ, lịch trước ngày mở sổ 14/11/2026 hoặc khi chưa tới giờ phát hành; phát hành sau 10:00 sẽ ghi trạng thái trễ (LATE) và tách khỏi sai số đúng hạn.',
      'subtle',
    ),
  );
  const triggerControls = node('div', undefined, 'filters');
  const targetMonthLabel = node('label', 'Tháng mục tiêu phát hành');
  const targetMonthInput = node('input');
  targetMonthInput.type = 'month';
  targetMonthInput.name = 'issue_target_month';
  targetMonthInput.value = defaultMonth();
  targetMonthLabel.append(targetMonthInput);

  const openConfirmButton = node('button', 'Phát hành dự báo theo lịch');
  openConfirmButton.type = 'button';
  triggerControls.append(targetMonthLabel, openConfirmButton);

  const confirmBox = node('div', undefined, 'mv-issue-confirm');
  confirmBox.setAttribute('role', 'region');
  confirmBox.setAttribute('aria-label', 'Xác nhận phát hành dự báo theo lịch');
  confirmBox.hidden = true;
  const confirmMessage = node('p', '');
  const confirmActions = node('div', undefined, 'download-links');
  const confirmButton = node('button', 'Xác nhận phát hành');
  confirmButton.type = 'button';
  const cancelButton = node('button', 'Hủy', 'secondary');
  cancelButton.type = 'button';
  confirmActions.append(confirmButton, cancelButton);
  confirmBox.append(confirmMessage, confirmActions);

  const triggerStatus = node('p', '', 'subtle');
  triggerStatus.setAttribute('role', 'status');
  const triggerResults = node('ul', undefined, 'mv-issue-results');
  triggerResults.hidden = true;
  triggerSection.append(triggerControls, confirmBox, triggerStatus, triggerResults);

  const refresh = node('button', 'Làm mới sổ phát hành', 'secondary'); refresh.type = 'button';
  const status = node('p', 'Chưa tải sổ phát hành.', 'subtle');
  status.setAttribute('role', 'status');
  const metrics = node('p', '', 'subtle');
  const table = node('table'), head = node('thead'), header = node('tr'), body = node('tbody');
  for (const title of ['Tháng', 'Trạm', 'Trạng thái', 'Dự báo', 'Nhãn EC', 'Sai số tuyệt đối']) header.append(node('th', title));
  head.append(header); table.append(head, body);
  panel.append(note, triggerSection, refresh, status, metrics, table);
  host.append(panel);

  let submitting = false;
  let pendingTargetMonth = null;

  function setControlsDisabled(disabled) {
    targetMonthInput.disabled = disabled;
    openConfirmButton.disabled = disabled;
    confirmButton.disabled = disabled;
    cancelButton.disabled = disabled;
  }

  function closeConfirmation() {
    pendingTargetMonth = null;
    confirmBox.hidden = true;
    confirmMessage.textContent = '';
  }

  function clearTriggerFeedback() {
    closeConfirmation();
    triggerStatus.textContent = '';
    triggerResults.replaceChildren();
    triggerResults.hidden = true;
  }

  function updateRoleVisibility() {
    const canIssue = role() === ROLE_INSPECTOR;
    triggerSection.hidden = !canIssue;
    if (!canIssue) clearTriggerFeedback();
  }

  async function reload() {
    status.textContent = 'Đang đọc sổ phát hành…';
    refresh.disabled = true;
    try {
      const report = await load();
      if (!Array.isArray(report.items) || !report.summary) throw new Error('Sổ phát hành không đúng cấu trúc.');
      body.replaceChildren();
      for (const item of report.items) {
        const values = issueRow(item), row = node('tr');
        row.dataset.status = values.status;
        for (const key of ['month', 'station', 'status', 'forecast', 'label', 'error']) row.append(node('td', values[key]));
        body.append(row);
      }
      metrics.textContent = scoreSummary(report.summary);
      status.textContent = report.items.length
        ? `${report.items.length} slot ${report.items_truncated ? 'mới nhất đang hiển thị' : 'trong sổ'}; thống kê tính trên toàn bộ kỳ lọc.`
        : 'Chưa có slot nào. Chưa có dữ liệu chấm vận hành.';
    } catch (error) {
      status.textContent = `Không đọc được sổ phát hành: ${error.message}`;
    } finally {
      refresh.disabled = false;
    }
  }

  openConfirmButton.addEventListener('click', () => {
    if (submitting || role() !== ROLE_INSPECTOR) return;
    const month = targetMonthInput.value.trim();
    if (!validMonth(month)) {
      closeConfirmation();
      triggerStatus.textContent = 'Vui lòng chọn tháng mục tiêu hợp lệ theo định dạng YYYY-MM.';
      return;
    }
    pendingTargetMonth = month;
    confirmMessage.textContent = `Xác nhận tạo bản phát hành theo lịch ${FORECAST_ISSUE_SCHEDULE_CODE} (09:00 ngày 06 tháng trước) cho tháng ${month}? Đây là thao tác tạo bản phát hành chính thức vào sổ cho ba trạm, khác với chạy dự báo đa biến hoặc lưu lượt chạy thủ công.`;
    confirmBox.hidden = false;
    triggerStatus.textContent = '';
  });

  cancelButton.addEventListener('click', () => {
    if (submitting) return;
    closeConfirmation();
    openConfirmButton.focus?.();
  });

  targetMonthInput.addEventListener('input', () => {
    if (!submitting) closeConfirmation();
  });

  confirmButton.addEventListener('click', async () => {
    if (submitting || role() !== ROLE_INSPECTOR) return;
    const targetMonth = pendingTargetMonth || targetMonthInput.value.trim();
    if (!validMonth(targetMonth)) {
      closeConfirmation();
      triggerStatus.textContent = 'Vui lòng chọn tháng mục tiêu hợp lệ theo định dạng YYYY-MM.';
      return;
    }
    submitting = true;
    setControlsDisabled(true);
    confirmBox.hidden = true;
    triggerResults.replaceChildren();
    triggerResults.hidden = true;
    triggerStatus.textContent = `Đang gửi yêu cầu phát hành theo lịch cho tháng ${targetMonth}…`;

    try {
      const response = await issue({
        target_month: targetMonth,
        schedule_code: FORECAST_ISSUE_SCHEDULE_CODE,
      });
      if (role() !== ROLE_INSPECTOR) return;
      const parsed = summarizeIssueTriggerResponse(response);
      triggerStatus.textContent = parsed.summary;
      for (const entry of parsed.entries) {
        const li = node('li', entry.text);
        if (li.dataset) {
          li.dataset.station = entry.station;
          li.dataset.status = entry.status;
        }
        triggerResults.append(li);
      }
      triggerResults.hidden = !parsed.entries.length;
    } catch (error) {
      if (role() === ROLE_INSPECTOR) {
        triggerStatus.textContent = describeIssueApiError(error);
      }
    } finally {
      pendingTargetMonth = null;
      submitting = false;
      setControlsDisabled(false);
      await reload();
    }
  });

  eventTarget?.addEventListener?.('workspace:auth-changed', updateRoleVisibility);
  refresh.addEventListener('click', reload);
  updateRoleVisibility();
  reload();

  return {
    reload,
    clearPrivate() {
      clearTriggerFeedback();
      updateRoleVisibility();
    },
    destroy() {
      eventTarget?.removeEventListener?.('workspace:auth-changed', updateRoleVisibility);
    },
  };
}
