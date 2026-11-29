import { createRequestGate, requestJSON } from '../api.js';
import { drawSeries } from '../shared/time-series.js';
import { formatWater } from '../shared/simulation-display.js';
import { $, node } from '../shared/ui.js';

const GATE_LABEL = { PASSED: 'Dự báo chính', NOT_PASSED: 'Chưa đạt cổng', NOT_APPLICABLE: 'Thử nghiệm thăm dò' };
const SALINITY = new Intl.NumberFormat('vi-VN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const tidalPeak = new Set(['tidal_peak_am', 'tidal_peak_pm']);
const MODEL_LABEL = { persistence: 'Persistence', climatology: 'Khí hậu theo mùa', ridge: 'Ridge', random_forest: 'Random Forest' };

export function fetchDailyPrediction({ station, issue_date, h }, api = requestJSON, options) {
  return api(`/daily/predict?${new URLSearchParams({ station, issue_date, h })}`, options);
}

export function predictionSummary(result) {
  return `${result.target_date} · ${formatWater(result.ec_mS_m)} · ${SALINITY.format(result.ec_mS_m * 0.0064)} g/L quy đổi · ${MODEL_LABEL[result.model] || result.model || 'Chưa rõ mô hình'} · ${GATE_LABEL[result.gate_status]}${result.fallback_reason ? ` · ${result.fallback_reason}` : ''}${result.selection_limitation ? ` · ${result.selection_limitation}` : ''}`;
}

export function predictionError(error) {
  const missing = error.detail?.missing_features;
  return error.status === 422 && missing?.length ? `${error.message} Đặc trưng thiếu: ${missing.join(', ')}.` : error.message;
}

export function prospectiveSummary(summary) {
  return `${summary.n} đã chấm · MAE phục vụ ${formatWater(summary.mae_mS_m)} vs persistence ${formatWater(summary.persistence_mae_mS_m)} · ${summary.n_partial || 0} PARTIAL (ngoài điểm chính) · ${summary.n_pending || 0} đang chờ đủ đỉnh${summary.n < 30 ? ' · chưa đủ mẫu để kết luận' : ''}`;
}

export function issueCells(row) {
  return [row.issue_date, String(row.h), row.status, MODEL_LABEL[row.model] || row.model || '—',
    formatWater(row.ec_mS_m), formatWater(row.observed_ec_mS_m),
    row.eligible ? formatWater(row.abs_error) : row.label_status === 'PARTIAL' ? 'PARTIAL · ngoài điểm chính' : row.label_status === 'PENDING' ? 'Đang chờ đủ AM/PM' : 'Chưa chấm hợp lệ'];
}

function daysFrom(day, offset) {
  return new Date(Date.parse(`${day}T00:00:00Z`) + offset * 86_400_000).toISOString().slice(0, 10);
}

export function createDailyForecast({ onPrediction } = {}) {
  const host = $('daily-forecast'), form = $('dailyForecastForm'), station = $('dailyForecastStation');
  const date = $('dailyForecastDate'), horizon = $('dailyForecastHorizon');
  const status = $('dailyForecastStatus'), chart = $('dailyForecastChart');
  const catalogRequests = createRequestGate(), dataRequests = createRequestGate(), issueRequests = createRequestGate();
  let items = [];
  function clearPrivate() {
    catalogRequests.next(); dataRequests.next();
    issueRequests.next();
    $('dailyIssueRows')?.replaceChildren();
    if ($('dailyIssueSummary')) $('dailyIssueSummary').textContent = '';
    items = [];
    form.hidden = true;
    station.replaceChildren(); horizon.replaceChildren(); chart.replaceChildren();
    date.value = ''; status.textContent = '';
  }
  async function refresh() {
    clearPrivate();
    const req = catalogRequests.next();
    status.textContent = 'Đang tải danh mục dự báo ngày…';
    try {
      const catalog = await requestJSON('/daily/catalog', req);
      if (!req.isCurrent()) return;
      items = catalog.items;
      for (const item of items) {
        const option = node('option', `${item.name_vi} · ${GATE_LABEL[item.gate.status]}`);
        option.value = item.station;
        station.append(option);
      }
      if (items.some(item => item.gate.status === 'PASSED')) $('multivariate-forecast').before(host);
      else $('multivariate-forecast').after(host);
      form.hidden = !items.length;
      syncStation();
    } catch (error) {
      if (req.isCurrent()) status.textContent = error.message;
    }
  }
  function syncStation() {
    dataRequests.next();
    chart.replaceChildren(); horizon.replaceChildren();
    const item = items.find(entry => entry.station === station.value);
    status.textContent = item ? GATE_LABEL[item.gate.status] : 'Danh mục dự báo ngày chưa có trạm.';
    if (!item) return;
    loadIssues();
    for (const h of item.horizons) {
      const selected = typeof item.selected_model === 'object' ? item.selected_model[h] : item.selected_model;
      const option = node('option', `${h} ngày · ${MODEL_LABEL[selected] || selected}`); option.value = h;
      horizon.append(option);
    }
  }
  async function loadIssues() {
    const req = issueRequests.next();
    const rows = $('dailyIssueRows'), summary = $('dailyIssueSummary');
    if (!rows || !summary) return;
    rows.replaceChildren(); summary.textContent = 'Đang tải sổ triển vọng…';
    const query = new URLSearchParams({ station: station.value });
    try {
      const [log, totals] = await Promise.all([
        requestJSON(`/daily/issues?${query}`, req), requestJSON(`/daily/prospective-summary?${query}`, req),
      ]);
      if (!req.isCurrent()) return;
      summary.textContent = prospectiveSummary(totals);
      for (const row of log.items.slice(0, 30)) {
        const tr = node('tr');
        for (const cell of issueCells(row)) tr.append(node('td', cell));
        rows.append(tr);
      }
    } catch (error) {
      if (req.isCurrent()) summary.textContent = error.message;
    }
  }
  station.addEventListener('change', syncStation);
  for (const input of [date, horizon]) input.addEventListener('change', () => {
    dataRequests.next(); chart.replaceChildren(); status.textContent = '';
  });
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const req = dataRequests.next();
    const query = { station: station.value, issue_date: date.value, h: Number(horizon.value) };
    chart.replaceChildren(); status.textContent = 'Đang tính EC ngày…';
    const params = new URLSearchParams({ station: query.station, start: daysFrom(query.issue_date, -30), end: query.issue_date });
    const [prediction, observations] = await Promise.allSettled([
      fetchDailyPrediction(query, requestJSON, req), requestJSON(`/daily/observations?${params}`, req),
    ]);
    if (!req.isCurrent()) return;
    const result = prediction.status === 'fulfilled' ? prediction.value : null;
    status.textContent = result ? predictionSummary(result) : predictionError(prediction.reason);
    const values = new Map();
    for (const item of observations.value?.items || []) {
      if (!tidalPeak.has(item.aggregation) || !Number.isFinite(item.ec_mS_m)) continue;
      const day = item.observation_date;
      values.set(day, Math.max(values.get(day) ?? 0, item.ec_mS_m));
    }
    drawSeries(chart, [
      { label: 'Đỉnh EC ngày', color: '#0f766e', points: [...values].sort().map(([date, value]) => ({ date, value })) },
      { label: 'Dự báo ngày', color: '#2563eb', points: result ? [{ date: result.target_date, value: result.ec_mS_m }] : [] },
    ], { title: 'Đỉnh EC ngày và dự báo (mS/m)', highlightDate: result?.target_date });
    if (observations.status === 'rejected') chart.append(node('p', observations.reason.message));
    if (result) onPrediction?.(result);
  });
  return { refresh, clearPrivate };
}
