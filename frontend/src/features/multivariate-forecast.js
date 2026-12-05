import { node, num, save, saveCSV } from "../shared/ui.js";
import { workspaceAPI as api } from "../shared/workspace-api.js";
import { createRequestGate } from "../api.js";
import { drawSeries } from "../shared/time-series.js";
import { createPredictionHistory } from "./prediction-history.js";
import { cropAdvisories } from "../shared/water-advisory.js";
import { validMonth, inputMonthFor, validPrediction, forecastMonthFromToday } from '../shared/forecast-contract.js';
import { DIRECT_FORECAST_SUBTITLE } from '../shared/forecast-map-overlay.js';
import { createForecastIssuePanel } from './forecast-issue-panel.js';
import { getCurrentRole } from '../auth/auth-service.js';
import { ROLE_PUBLIC } from '../auth/auth-roles.js';

export { forecastMonthFromToday } from '../shared/forecast-contract.js';

const EVALUATION_EC_DELAY_DAYS = 5;

export function createMultivariateForecast({ onStation, onPrediction, role = getCurrentRole } = {}) {
  const host = document.getElementById("multivariateForecastHost");
  if (!host) return { load: async () => {}, selectStation: async () => false };
  const catalogRequests = createRequestGate();
  const inputRequests = createRequestGate();
  const predictionRequests = createRequestGate();
  const evaluationRequests = createRequestGate();
  let evaluationStation = null;
  let stations = [], archive = null, result = null, busy = false, pendingForecastMonth = null, hydrologyReady = false;
  const fields = [
    { name: "rainfall_mm", label: "Lượng mưa", unit: "mm", min: "0" },
    { name: "temperature_degC", label: "Nhiệt độ", unit: "°C" },
    { name: "wind_source_units", label: "Gió", unit: "đơn vị nguồn", min: "0" },
  ];
  host.replaceChildren();
  const form = node("form", undefined, "field-grid mv-form");
  const station = node("select"), month = node("input"), mode = node("select");
  station.name = "station";
  month.name = "target_month";
  month.type = "month";
  month.required = true;
  mode.name = "input_mode";
  for (const [value, label] of [["ARCHIVE", "Dữ liệu khí tượng lưu trữ"], ["MANUAL", "Dữ liệu do người dùng cung cấp"]]) {
    const option = node("option", label);
    option.value = value;
    mode.append(option);
  }
  function labelFor(text, control) {
    const label = node("label", text);
    label.append(control);
    return label;
  }
  form.append(labelFor("Trạm dự báo", station), labelFor("Tháng cần dự báo EC", month));
  // manual weather inputs are an advanced mode: the default flow is station, month, result
  const advanced = node('details', undefined, 'wide mv-advanced');
  advanced.append(node('summary', 'Nâng cao: nguồn đầu vào và nhập tay khí tượng'), labelFor("Nguồn đầu vào", mode));
  const monthChoices = node('div', undefined, 'wide mv-month-choices');
  const currentMonth = node('button', '', 'secondary');
  const nextMonth = node('button', '', 'secondary');
  for (const button of [currentMonth, nextMonth]) button.type = 'button';
  function refreshMonthChoices() {
    currentMonth.textContent = `Tháng này · ${forecastMonthFromToday(0)}`;
    nextMonth.textContent = `Tháng sau · ${forecastMonthFromToday(1)}`;
  }
  refreshMonthChoices();
  for (const [button, offset] of [[currentMonth, 0], [nextMonth, 1]]) button.addEventListener('click', () => {
    refreshMonthChoices();
    month.value = forecastMonthFromToday(offset);
    loadInputs();
  });
  window.addEventListener('focus', refreshMonthChoices);
  monthChoices.append(node('span', 'Chọn nhanh kỳ dự báo:'), currentMonth, nextMonth);
  form.append(monthChoices);
  const inputMonth = node("p", "Chọn trạm và tháng để đọc kỳ dữ liệu đầu vào.", "subtle wide");
  form.append(inputMonth, advanced);
  const controls = new Map(), fieldLabels = new Map();
  for (const field of fields) {
    const control = node("input");
    control.type = "number";
    control.step = "any";
    control.name = field.name;
    control.required = true;
    if (field.min !== undefined) control.min = field.min;
    const title = node("span", `${field.label} (${field.unit})`);
    const label = node("label");
    label.append(title, control);
    advanced.append(label);
    control.addEventListener("invalid", () => { advanced.open = true; });
    controls.set(field.name, control);
    fieldLabels.set(field.name, title);
  }
  const source = node("p", "", "subtle wide");
  const submit = node("button", "Chạy dự báo đa biến");
  submit.type = "submit";
  submit.disabled = true;
  const action = node("div", undefined, "wide mv-actions");
  action.append(submit);
  const persistRun = node('input');
  persistRun.type = 'checkbox';
  persistRun.checked = true;
  const persistLabel = node('label', 'Lưu lượt chạy vào lịch sử dự báo');
  persistLabel.prepend(persistRun);
  action.append(persistLabel);
  const updatePersistencePermission = () => {
    const guest = role() === ROLE_PUBLIC;
    persistLabel.hidden = guest;
    if (guest) persistRun.checked = false;
  };
  window.addEventListener('workspace:auth-changed', updatePersistencePermission);
  updatePersistencePermission();
  form.append(source, action);
  const status = node("p", "Đang tải danh mục mô hình…", "subtle mv-status");
  status.setAttribute("role", "status");
  const modelInfo = node("p", "", "subtle mv-model-info");
  const output = node("section", undefined, "mv-result");
  output.setAttribute("aria-live", "polite");
  const exports = node("div", undefined, "download-links mv-exports");
  const jsonButton = node("button", "Tải dự báo JSON ↓", "secondary");
  const csvButton = node("button", "Tải dự báo CSV ↓", "secondary");
  const mapButton = node("button", "Áp dụng kịch bản dự báo lên bản đồ", "secondary");
  const restoreButton = node('button', 'Quay về dữ liệu Timeline gốc', 'secondary');
  restoreButton.type = 'button';
  const gateButton = node("button", "Dùng dự báo để kiểm tra cống", "secondary");
  gateButton.type = "button";
  gateButton.disabled = true;
  jsonButton.type = csvButton.type = mapButton.type = "button";
  jsonButton.disabled = csvButton.disabled = mapButton.disabled = true;
  exports.append(mapButton, restoreButton, jsonButton, csvButton, gateButton);
  host.append(node('p', DIRECT_FORECAST_SUBTITLE, 'subtle forecast-model-subtitle'), form, status, modelInfo, output, exports);
  const evaluation = node("details", undefined, "mv-evaluation");
  const evaluationSummary = node("summary", "Kiểm chứng dự báo khi EC ngừng cập nhật");
  const evaluationExperiment = node('select');
  evaluationExperiment.name = 'gap_experiment';
  for (const [value, label] of [['gap_2021_2023', '2021–2023 · thiếu EC liên tục 36 tháng'], ['gap_2022_2023', '2022–2023 · thiếu EC liên tục 24 tháng'], ['gap_2019_2021', '2019–2021 · giai đoạn đối chiếu 36 tháng']]) {
    const option = node('option', label); option.value = value; evaluationExperiment.append(option);
  }
  const evaluationStatus = node("p", "", "subtle");
  evaluationStatus.setAttribute("role", "status");
  const evaluationChart = node("div", undefined, "mv-evaluation-chart");
  const evaluationLegend = node("p", "Thực đo giữ lại để chấm điểm: xanh đậm · RF chỉ dùng khí tượng t−2 và tháng: cam · EC cuối cùng trước khi mất dữ liệu: xanh lam nét đứt.", "subtle");
  const evaluationMetrics = node("div", undefined, "mv-evaluation-metrics");
  const evaluationGuidance = node("p", "", "mv-evaluation-guidance");
  const evaluationRemedies = node("details", undefined, "mv-remedy-research");
  const evaluationFollowup = node("details", undefined, "mv-remedy-research");
  evaluation.append(evaluationSummary, labelFor('Giai đoạn mất EC giả lập', evaluationExperiment), evaluationStatus, evaluationGuidance, evaluationChart, evaluationLegend, evaluationMetrics, evaluationRemedies, evaluationFollowup);
  host.append(evaluation);
  const issuePanel = createForecastIssuePanel(host, { role });
  const predictionHistory = createPredictionHistory(host, { role,
    onSaved(data) {
      result = data;
      renderResult(data);
      jsonButton.disabled = csvButton.disabled = mapButton.disabled = gateButton.disabled = false;
      window.dispatchEvent(new CustomEvent("workspace:multivariate-prediction", { detail: data }));
      onPrediction?.(data);
      status.textContent = "Đã cập nhật kết quả theo lượt mô hình được máy chủ chạy lại và lưu vào lịch sử dự báo.";
    },
  });

  async function loadEvaluation() {
    const req = evaluationRequests.next(), selected = station.value;
    evaluationStation = selected;
    evaluationChart.replaceChildren();
    evaluationMetrics.replaceChildren();
    evaluationGuidance.textContent = "";
    evaluationRemedies.replaceChildren();
    evaluationRemedies.hidden = true;
    evaluationFollowup.replaceChildren();
    evaluationFollowup.hidden = true;
    evaluationLegend.hidden = true;
    evaluationStatus.textContent = "Đang tải đánh giá của mô hình đa biến…";
    if (!selected) { evaluationStatus.textContent = "Chọn trạm để xem đánh giá."; return; }
    try {
      const data = await api(`/multivariate/evaluation?${new URLSearchParams({ station: selected, protocol: 'FROZEN_EC_WEATHER_ONLY_V1', experiment: evaluationExperiment.value, ec_delay_days: EVALUATION_EC_DELAY_DAYS })}`, req);
      if (!req.isCurrent() || station.value !== selected) return;
      if (data.station !== selected || data.unit !== "mS/m" || data.protocol_id !== 'FROZEN_EC_WEATHER_ONLY_V1' || !Array.isArray(data.items)) throw new Error("Đánh giá trả về không khớp trạm, đơn vị EC hoặc giao thức khóa EC.");
      evaluationStatus.textContent = `Kiểm chứng hồi cứu ${data.period}: khóa EC đến ${data.frozen_ec_through?.slice(0, 7)} tại lần phát hành đầu ${data.first_issue_date_local}; mô hình giữ cố định, đầu vào t−2 cập nhật mỗi tháng. EC trong kỳ chỉ dùng để chấm sai số. Đây không phải dự báo toàn bộ giai đoạn từ một lần phát hành.`;
      const rows = data.items.filter(item => /^\d{4}-(0[1-9]|1[0-2])(?:-01)?$/.test(item.target_month || "")).sort((a, b) => a.target_month.localeCompare(b.target_month));
      const remedy = data.remedy_research;
      const remedyMatches = remedy?.protocol_id === 'FROZEN_EC_REMEDY_RESEARCH_V1' && remedy.station === selected && remedy.experiment === data.experiment && Number(remedy.ec_delay_days) === Number(data.ec_delay_days) && remedy.deployment_ready === false;
      const hydroRows = remedyMatches && Array.isArray(remedy.hydrology_series) ? remedy.hydrology_series : [];
      const hydroByMonth = new Map(hydroRows.map(item => [item.target_month?.slice(0, 7), item.predicted_ec_mS_m]));
      const hasHydrology = selected === 'MyTho' && rows.length > 0 && hydroRows.length === rows.length && hydroByMonth.size === rows.length && rows.every(row => Number.isFinite(hydroByMonth.get(row.target_month.slice(0, 7))));
      const series = [
        { key: "actual", label: "EC thực đo", color: "#12675a" },
        ...(hasHydrology ? [{ key: "WeatherHydrology", label: "RF + thủy văn (mô hình chính)", color: "#0b787e" }] : []),
        { key: "RandomForest", label: "RF chỉ khí tượng (đối chứng)", color: "#c26728" },
        { key: "FrozenPersistence", label: "EC cuối cùng trước khi mất dữ liệu", color: "#2676aa", dashed: true },
      ];
      const comparedValue = row => hasHydrology ? hydroByMonth.get(row.target_month.slice(0, 7)) : row.RandomForest;
      const worst = rows.filter(row => Number.isFinite(row.actual) && Number.isFinite(comparedValue(row)))
        .reduce((current, row) => !current || Math.abs(comparedValue(row) - row.actual) > Math.abs(comparedValue(current) - current.actual) ? row : current, null);
      drawSeries(evaluationChart, series.map(item => ({ ...item, points: rows.map(row => ({ date: `${row.target_month.slice(0, 7)}-01`, value: item.key === 'WeatherHydrology' ? hydroByMonth.get(row.target_month.slice(0, 7)) : row[item.key] })) })), { title: hasHydrology ? "EC thực đo và mô hình thủy văn chính trong kỳ thiếu EC" : "EC thực đo và dự báo khí tượng trong kỳ thiếu EC", connected: true, monthTicks: true, highlightDate: worst?.target_month });
      evaluationLegend.textContent = hasHydrology
        ? "Xanh đậm: EC thực đo · Xanh ngọc: mô hình chính thêm thủy văn · Cam: mô hình khí tượng cũ · Xanh lam nét đứt: giữ EC cuối cùng."
        : "Xanh đậm: EC thực đo · Cam: RF chỉ dùng khí tượng · Xanh lam nét đứt: giữ EC cuối cùng.";
      evaluationLegend.hidden = false;
      const table = node("table"), head = node("thead"), header = node("tr"), body = node("tbody");
      for (const label of ["Mô hình", "MAE (mS/m)", "RMSE (mS/m)", "Số tháng (n)"]) header.append(node("th", label));
      head.append(header);
      const hydrologyMetric = hasHydrology ? remedy.metrics?.WeatherHydrology : null;
      if (hydrologyMetric && Number(hydrologyMetric.n) === rows.length &&
          Number.isFinite(hydrologyMetric.mae_mS_m) && Number.isFinite(hydrologyMetric.rmse_mS_m)) {
        const row = node("tr");
        for (const value of ["RF khí tượng + thủy văn (mô hình chính)", num(hydrologyMetric.mae_mS_m), num(hydrologyMetric.rmse_mS_m), hydrologyMetric.n]) row.append(node("td", String(value)));
        body.append(row);
      }
      for (const { key, label } of data.methods || []) {
        const metric = data.metrics?.[key] || {}, row = node("tr");
        for (const value of [label, num(metric.mae_mS_m), num(metric.rmse_mS_m), metric.n ?? "—"]) row.append(node("td", String(value)));
        body.append(row);
      }
      table.append(head, body);
      evaluationMetrics.append(table, node('p', `SeasonalNaive dùng EC thực đo t−12 chỉ khả dụng ${data.seasonal_naive?.available_months ?? '—'}/${data.seasonal_naive?.total_months ?? '—'} tháng, nên không xếp hạng toàn kỳ. Đối chứng lặp mùa trong bảng chỉ lặp EC đã có trước mốc khóa, không nhận EC mới.`, 'subtle'), node("p", "Sai số nhỏ hơn là tốt hơn. So sánh với RF chỉ dùng chu kỳ tháng để kiểm tra đóng góp của khí tượng. Các kỳ đã từng được xem xét, đây là kiểm chứng hồi cứu; chưa có EC thực đo 2024–2026 để xác nhận sai số giai đoạn đó.", "subtle"));
      const rf = data.metrics?.RandomForest, frozen = data.metrics?.FrozenPersistence;
      if (hydrologyMetric && rf && frozen) evaluationGuidance.textContent = `RMSE hồi cứu: mô hình chính thêm thủy văn ${num(hydrologyMetric.rmse_mS_m)}, mô hình khí tượng cũ ${num(rf.rmse_mS_m)}, giữ EC cuối cùng ${num(frozen.rmse_mS_m)} mS/m. ${hydrologyMetric.rmse_mS_m > frozen.rmse_mS_m ? 'Trong kỳ này, cách giữ EC cuối cùng có sai số thấp hơn. ' : ''}Các điểm số này chưa xác nhận độ tin cậy cho tháng tương lai.`;
      else if (rf && frozen) evaluationGuidance.textContent = rf.rmse_mS_m > frozen.rmse_mS_m
        ? `Trong kỳ này, mô hình chỉ dùng khí tượng có RMSE ${num(rf.rmse_mS_m)} mS/m, cao hơn cách giữ EC cuối cùng (${num(frozen.rmse_mS_m)} mS/m). Không dùng riêng kết quả này để cảnh báo khi trạm mất EC lâu ngày.`
        : `Trong kỳ này, mô hình chỉ dùng khí tượng có RMSE ${num(rf.rmse_mS_m)} mS/m. Vẫn cần kiểm tra riêng các đỉnh EC và đối chiếu trạm lân cận trước khi dùng để cảnh báo.`;
      if (worst) evaluationGuidance.textContent += ` Lệch nhiều nhất tại ${worst.target_month.slice(0, 7)}: ${hasHydrology ? 'RF thủy văn' : 'RF khí tượng'} ${num(comparedValue(worst))}, EC nguồn ${num(worst.actual)} mS/m.`;
      if (remedyMatches) {
        evaluationRemedies.hidden = false;
        evaluationRemedies.append(node('summary', 'Thử thêm dữ liệu thủy văn và EC trạm lân cận'));
        evaluationRemedies.append(node('p', 'Cùng kỳ mất EC giả lập tại Mỹ Tho. Mô hình được huấn luyện một lần trước kỳ mất tín hiệu; chỉ dùng dữ liệu trạm khác đã giả định khả dụng vào ngày phát hành. Phương án thủy văn hiện là mô hình chính của Mỹ Tho, nhưng các điểm số ở đây vẫn là kiểm chứng hồi cứu.', 'subtle'));
        const comparison = node('table'), comparisonHead = node('thead'), comparisonHeader = node('tr'), comparisonBody = node('tbody');
        for (const label of ['Đầu vào mô hình', 'MAE', 'RMSE', 'Báo EC cao giả ≥100', 'Bỏ sót EC ≥100']) comparisonHeader.append(node('th', label));
        comparisonHead.append(comparisonHeader);
        for (const method of remedy.methods || []) {
          const metric = remedy.metrics?.[method.key];
          if (!metric) continue;
          const row = node('tr');
          for (const value of [method.label, `${num(metric.mae_mS_m)} mS/m`, `${num(metric.rmse_mS_m)} mS/m`, metric.false_alerts_100, metric.missed_high_100]) row.append(node('td', String(value)));
          comparisonBody.append(row);
        }
        comparison.append(comparisonHead, comparisonBody);
        const comparisonWrap = node('div', undefined, 'table-wrap');
        comparisonWrap.append(comparison);
        evaluationRemedies.append(comparisonWrap, node('p', '100 mS/m chỉ là mốc phân tích lỗi, không phải chuẩn tưới hay lệnh cống. Khí tượng t−1 hoặc tháng hiện tại chưa được chấm vì thiếu bản dự báo thời tiết lưu đúng ngày phát hành. Các kỳ lịch sử này đã được xem trước nên chưa chứng minh độ tin cậy vận hành.', 'subtle'));
      }
      const followup = data.followup_research;
      if (followup?.protocol_id === 'FROZEN_EC_FOLLOWUP_RESEARCH_V1' && followup.station === selected && followup.experiment === data.experiment && Number(followup.ec_delay_days) === Number(data.ec_delay_days) && followup.deployment_ready === false) {
        evaluationFollowup.hidden = false;
        evaluationFollowup.append(node('summary', 'Thử riêng EC từng trạm và mô hình tuyến tính'));
        evaluationFollowup.append(node('p', 'So sánh trên cùng kỳ mất EC. Ridge là hồi quy tuyến tính có điều chuẩn; phương án lai dùng RF học phần sai số còn lại. Các mô hình chỉ học EC Mỹ Tho trước khi mất tín hiệu.', 'subtle'));
        const table = node('table'), head = node('thead'), header = node('tr'), body = node('tbody');
        for (const label of ['Đầu vào và mô hình', 'MAE', 'RMSE', 'Báo EC cao giả ≥100', 'Bỏ sót EC ≥100']) header.append(node('th', label));
        head.append(header);
        for (const method of followup.methods || []) {
          const metric = followup.metrics?.[method.key];
          if (!metric) continue;
          const row = node('tr');
          for (const value of [method.label, `${num(metric.mae_mS_m)} mS/m`, `${num(metric.rmse_mS_m)} mS/m`, metric.false_alerts_100, metric.missed_high_100]) row.append(node('td', String(value)));
          body.append(row);
        }
        table.append(head, body);
        const wrap = node('div', undefined, 'table-wrap');
        wrap.append(table);
        evaluationFollowup.append(wrap, node('p', 'Các kỳ lịch sử đã được xem trước. Kết quả chưa chứng minh nguyên nhân vật lý, chưa đủ để loại vĩnh viễn EC trạm lân cận hoặc thay mô hình thủy văn chính. Chưa có chuỗi EC trực tiếp đủ tháng 2019–2023 ở Vàm Kênh, Hòa Định hoặc Bình Đại để thử cùng giao thức. Mốc 100 mS/m chỉ dùng phân tích lỗi.', 'subtle'));
      }
    } catch (error) {
      if (req.isCurrent() && station.value === selected) evaluationStatus.textContent = error.message;
    }
  }
  evaluationExperiment.addEventListener('change', loadEvaluation);

  const currentStation = () => stations.find(item => item.station === station.value);
  const textValue = value => value == null ? "Chưa có" : typeof value === "object" ? JSON.stringify(value) : String(value);
  function refreshButton() {
    submit.disabled = busy || !currentStation() || !validMonth(month.value) || !inputMonthFor(month.value) ||
      (station.value === 'MyTho' && !hydrologyReady) || (mode.value === "ARCHIVE" && archive?.complete !== true);
  }
  function clearResult(message = "Đầu vào đã thay đổi. Chạy lại mô hình để xem dự báo mới.") {
    predictionRequests.next();
    busy = false;
    result = null;
    predictionHistory.setCandidate(null);
    window.dispatchEvent(new CustomEvent("workspace:multivariate-clear"));
    output.replaceChildren();
    jsonButton.disabled = csvButton.disabled = mapButton.disabled = gateButton.disabled = true;
    status.textContent = message;
    refreshButton();
  }
  function describeModel() {
    const selected = currentStation();
    if (!selected) return;
    const cutoff = String(selected.trained_through || "").slice(0, 7);
    if (/^\d{4}-(0[1-9]|1[0-2])$/.test(cutoff)) {
      const [year, number] = cutoff.split("-").map(Number);
      const index = year * 12 + number;
      month.min = `${String(Math.floor(index / 12)).padStart(4, '0')}-${String(index % 12 + 1).padStart(2, '0')}`;
    } else month.removeAttribute("min");
    modelInfo.textContent = `Mô hình chính: ${selected.station === 'MyTho' ? 'RF khí tượng + thủy văn thượng nguồn' : 'RF khí tượng'} · huấn luyện đến ${textValue(selected.trained_through)} · trạm ${selected.site_name || selected.station}.`;
    for (const field of fields) {
      const feature = selected.features?.find(item => item.name === field.name);
      fieldLabels.get(field.name).textContent = `${feature?.label || field.label} (${feature?.unit || field.unit})`;
    }
  }
  function applyMode() {
    const manual = mode.value === "MANUAL";
    for (const control of controls.values()) control.readOnly = !manual;
    if (manual) {
      source.textContent = `Khí tượng do người dùng cung cấp.${station.value === 'MyTho' ? ' Thủy văn Kratie và Tân Châu vẫn lấy từ nguồn lưu trữ cùng tháng t−2.' : ''} Nếu chỉnh sửa dữ liệu đã nạp, kết quả sẽ ghi nguồn MANUAL.`;
    } else if (archive) {
      source.textContent = `Khí tượng: ${textValue(archive.source)} · đến ${textValue(archive.observed_through)}.${archive.hydrology ? ` Thủy văn: lưu lượng Kratie và mực nước Tân Châu đến ${archive.hydrology.observed_through}; ngày khả dụng ${archive.hydrology.assumed_available_at} là giả định.` : ''}`;
      for (const field of fields) controls.get(field.name).value = Number.isFinite(archive[field.name]) ? archive[field.name] : "";
    } else source.textContent = "Chưa có đầu vào lưu trữ cho kỳ đã chọn. Có thể chọn dữ liệu do người dùng cung cấp.";
    refreshButton();
  }
  async function loadInputs() {
    const req = inputRequests.next();
    archive = null;
    hydrologyReady = false;
    clearResult("Đang đọc dữ liệu đầu vào…");
    for (const control of controls.values()) control.value = "";
    describeModel();
    if (evaluationStation !== station.value) loadEvaluation();
    applyMode();
    if (!station.value || !validMonth(month.value) || !inputMonthFor(month.value)) {
      inputMonth.textContent = 'Chưa xác định kỳ khí tượng đầu vào.';
      status.textContent = "Chọn trạm và tháng dự báo hợp lệ.";
      return;
    }
    const target = month.value;
    const previous = inputMonthFor(target);
    inputMonth.textContent = `Dự báo EC tháng ${target} từ dữ liệu khí tượng tháng ${previous}.`;
    try {
      const data = await api(`/multivariate/inputs?${new URLSearchParams({ station: station.value, target_month: target })}`, req);
      if (!req.isCurrent()) return;
      if (data.station !== station.value || data.target_month !== target || data.input_month !== previous || data.wind_unit !== 'm/s' ||
          (station.value === 'MyTho' && (data.hydrology?.input_month !== previous || data.hydrology?.complete !== true ||
            ['kratie_q_t2', 'kratie_q3_t2', 'kratie_q_ratio_t2', 'tc_stage_t2', 'tc_stage3_t2'].some(name => !Number.isFinite(data.hydrology[name])))) ||
          (data.complete === true && fields.some(field => !Number.isFinite(data[field.name]) || (field.min === '0' && data[field.name] < 0)))) throw new Error("Đầu vào trả về không khớp trạm, kỳ khí tượng hoặc đơn vị hợp lệ.");
      archive = data;
      hydrologyReady = station.value !== 'MyTho' || data.hydrology?.complete === true;
      inputMonth.textContent = `Dự báo EC tháng ${target} · kỳ khí tượng đầu vào: ${data.input_month || previous}.`;
      if (data.wind_unit) fieldLabels.get("wind_source_units").textContent = `Gió (${data.wind_unit})`;
      for (const field of fields) controls.get(field.name).value = Number.isFinite(data[field.name]) ? data[field.name] : "";
      applyMode();
      status.textContent = data.complete ? "Đã nạp đầu vào. Có thể chạy dự báo đa biến." : "Kỳ lưu trữ thiếu dữ liệu. Chọn dữ liệu do người dùng cung cấp và điền đủ ba biến để dự báo.";
    } catch (error) {
      if (!req.isCurrent()) return;
      hydrologyReady = false;
      status.textContent = `Chưa có đủ đầu vào cho tháng ${previous} của trạm này. ${error.message}${station.value === 'MyTho' ? ' Cần cả dữ liệu thủy văn; nhập khí tượng thủ công không thay được phần thủy văn thiếu.' : ` Có thể nhập ba biến khí tượng có nguồn để dự báo tháng ${target}.`}`;
      applyMode();
    }
  }
  function renderResult(data) {
    output.replaceChildren();
    output.append(node("span", "DỰ BÁO EC THÁNG · MÔ HÌNH ĐA BIẾN", "tag"));
    output.append(node("h3", `${num(data.predicted_ec_mS_m)} mS/m`, "mv-predicted-ec"));
    output.append(node("p", `${currentStation()?.site_name || data.station} · tháng ${data.target_month} · nguồn đầu vào ${data.input_mode === "MANUAL" ? "người dùng cung cấp" : "lưu trữ"}`));
    if (data.station === 'MyTho' && data.hydrology_provenance) output.append(node('p', `Mô hình chính dùng lưu lượng Kratie và mực nước Tân Châu tháng ${data.hydrology_provenance.input_month}. Thời điểm nguồn thủy văn sẵn có được giả định là ${data.hydrology_provenance.assumed_available_at}; chưa xác nhận lịch công bố thực tế.`, 'subtle'));
    const distribution = data.ensemble_distribution;
    if (distribution?.unit === 'mS/m' && [distribution.p10, distribution.p90].every(Number.isFinite) && distribution.p10 <= distribution.p90) {
      const spread = node('section', undefined, 'mv-tree-spread');
      spread.append(node('h4', 'Mức phân tán giữa các cây Random Forest'));
      spread.append(node('p', `P10–P90: ${num(distribution.p10)}–${num(distribution.p90)} mS/m`, 'mv-spread-range'));
      const details = [
        ['P25', distribution.p25], ['P50', distribution.p50], ['P75', distribution.p75],
        ['IQR', distribution.iqr], ['Độ lệch chuẩn', distribution.std],
      ].filter(([, value]) => Number.isFinite(value)).map(([label, value]) => `${label}: ${num(value)} mS/m`);
      if (details.length) spread.append(node('p', details.join(' · '), 'subtle'));
      spread.append(node('p', `${Number.isInteger(distribution.n_estimators) ? `${distribution.n_estimators} cây. ` : ''}P10–P90 mô tả phân tán dự đoán giữa các cây; chưa phải khoảng dự báo hoặc khoảng tin cậy được hiệu chuẩn và không bao quát toàn bộ sai số thực tế.`, 'subtle'));
      output.append(spread);
    } else {
      output.append(node('p', 'Lượt chạy này chưa có phân phối dự đoán giữa các cây. Có thể chạy lại mô hình để cập nhật.', 'subtle'));
    }
    const cropSection = node('section', undefined, 'mv-crop-advisory');
    cropSection.append(node('h4', 'Đối chiếu EC dự báo với kịch bản cây trồng'));
    const cropTable = node('table'), cropHead = node('thead'), cropHeader = node('tr'), cropBody = node('tbody');
    for (const label of ['Cây trồng', 'Ngưỡng thấp / cao (mS/m)', 'Đối chiếu kịch bản']) cropHeader.append(node('th', label));
    cropHead.append(cropHeader);
    for (const item of cropAdvisories(data.predicted_ec_mS_m)) {
      const row = node('tr', undefined, `crop-advisory-${item.status}`);
      for (const text of [item.label, `${item.openBelowEc} / ${item.closeAboveEc}`, item.text]) row.append(node('td', text));
      cropBody.append(row);
    }
    cropTable.append(cropHead, cropBody);
    const cropTableWrap = node('div', undefined, 'table-wrap');
    cropTableWrap.append(cropTable);
    cropSection.append(cropTableWrap, node('p', 'Các ngưỡng minh họa dùng chung với mô phỏng bản đồ, chưa được xác nhận là tiêu chuẩn tưới. EC trung bình tháng không thay số đo tại vườn/cống và không xác nhận nước dùng cho sinh hoạt. Chưa quy đổi EC dự báo sang độ mặn vì thiếu hiệu chuẩn phù hợp.', 'subtle'));
    output.append(cropSection);
    if (data.target_is_before_current_month) output.append(node("p", "Dự báo hồi cứu: tháng mục tiêu nằm trong quá khứ. Đối chiếu mốc huấn luyện và thời điểm sẵn có của đầu vào khi diễn giải kết quả.", "mv-retrospective"));
    output.append(node("p", `Phiên bản ${textValue(data.model_version)} · thời điểm chạy ${textValue(data.issued_at)} · mã ${textValue(data.prediction_id)}`, "subtle"));
    const table = node("table", undefined, "mv-input-table");
    const head = node("thead"), header = node("tr");
    for (const title of ["Biến đầu vào", "Giá trị", "Đơn vị", "Nguồn"]) header.append(node("th", title));
    head.append(header);
    const body = node("tbody");
    for (const item of data.inputs || []) {
      const row = node("tr");
      for (const value of [item.label || item.name, num(item.value), item.unit, textValue(item.source)]) row.append(node("td", value));
      body.append(row);
    }
    table.append(head, body);
    output.append(node("h4", `Đầu vào tháng ${data.input_month || "—"}`), table);
    const training = data.training || {}, gap = data.gap_validation;
    const metrics = gap?.metrics?.RandomForest || data.metrics || {};
    const metricContext = gap ? `Kiểm chứng thiếu EC liên tục ${gap.period} của phương án đầu vào này, mô hình huấn luyện cố định tại mốc lịch sử` : 'Đánh giá lịch sử theo giao thức của phiên bản mô hình';
    output.append(node("p", `Huấn luyện đến ${textValue(training.through)} · ${textValue(training.samples)} mẫu. ${metricContext}: MAE ${num(metrics.mae_mS_m)} mS/m · RMSE ${num(metrics.rmse_mS_m)} mS/m · n = ${textValue(metrics.n)}.`, "mv-validation"));
    output.append(node("p", "MAE và RMSE mô tả sai số trên tập kiểm định; không phải khoảng tin cậy của dự báo riêng này. Kết quả EC theo tháng phục vụ đánh giá và lập kế hoạch.", "subtle"));
    if (data.feature_importance?.length) {
      output.append(node("h4", "Độ quan trọng của biến trong mô hình"));
      const list = node("ul", undefined, "mv-importance");
      for (const item of data.feature_importance) list.append(node("li", `${item.label || item.name}: ${num(item.importance)}`));
      output.append(list, node("p", "Độ quan trọng của biến mô tả mô hình, không chứng minh quan hệ nhân quả.", "subtle"));
    }
  }
  form.addEventListener("submit", async event => {
    event.preventDefault();
    if (!form.reportValidity() || submit.disabled) return;
    const persist = persistRun.checked;
    if (persist && result) status.textContent = "Đang chạy mô hình và lưu dự báo…";
    else clearResult("Đang chạy mô hình dự báo đa biến…");
    const req = predictionRequests.next();
    const payload = { station: station.value, target_month: month.value, input_mode: mode.value };
    if (mode.value === "MANUAL") {
      for (const field of fields) {
        const value = controls.get(field.name).value.trim();
        if (!value || !Number.isFinite(Number(value))) {
          status.textContent = "Cần đủ ba biến khí tượng với giá trị số hữu hạn.";
          return;
        }
        payload[field.name] = Number(value);
      }
    }
    busy = true;
    refreshButton();
    try {
      const response = await api(persist ? '/multivariate/history' : '/multivariate/predict', { ...req, method: 'POST', body: payload, timeoutMs: 120_000 });
      const data = persist ? response.prediction : response;
      if (!req.isCurrent()) return;
      if (!validPrediction(data, { ...payload, site_code: currentStation()?.site_code })) throw new Error("Kết quả dự báo không khớp yêu cầu, đầu vào hoặc đơn vị hợp lệ.");
      result = data;
      renderResult(data);
      predictionHistory.setCandidate(persist ? null : payload);
      predictionHistory.record(data);
      jsonButton.disabled = csvButton.disabled = mapButton.disabled = gateButton.disabled = false;
      window.dispatchEvent(new CustomEvent("workspace:multivariate-prediction", { detail: data }));
      onPrediction?.(data);
      status.textContent = persist
        ? `Đã lưu dự báo · ${data.prediction_id} · ${response.saved_at}. Có thể xem lại trong lịch sử.`
        : 'Đã chạy mô hình dự báo EC đa biến; chưa lưu vào lịch sử. Có thể tải JSON/CSV hoặc lưu riêng.';
    } catch (error) {
      if (req.isCurrent()) status.textContent = error.message;
    } finally {
      if (req.isCurrent()) { busy = false; refreshButton(); }
    }
  });
  station.addEventListener("change", () => { onStation?.(currentStation()?.site_code); loadInputs(); });
  month.addEventListener("input", loadInputs);
  window.addEventListener('workspace:select-forecast-month', event => {
    const requested = event.detail?.month;
    if (!validMonth(requested)) return;
    pendingForecastMonth = requested;
    if (stations.length) { month.value = requested; loadInputs(); }
  });
  mode.addEventListener("change", () => {
    inputRequests.next();
    clearResult();
    applyMode();
    if (mode.value === "ARCHIVE" && !archive) loadInputs();
  });
  for (const control of controls.values()) control.addEventListener("input", () => {
    inputRequests.next();
    clearResult();
  });
  jsonButton.addEventListener("click", () => { if (result) save(`${result.station}_${result.target_month}_multivariate.json`, result); });
  mapButton.addEventListener("click", () => {
    if (result) window.dispatchEvent(new CustomEvent("workspace:show-forecast-map", { detail: result }));
  });
  restoreButton.addEventListener('click', () => {
    window.dispatchEvent(new CustomEvent('workspace:restore-timeline'));
    location.hash = 'observations';
  });
  gateButton.addEventListener("click", () => {
    if (!result) return;
    window.dispatchEvent(new CustomEvent("workspace:apply-forecast-to-gate", { detail: result }));
    location.hash = "gates";
  });
  csvButton.addEventListener("click", () => {
    if (!result) return;
    const common = { prediction_id: result.prediction_id, model_version: result.model_version, station: result.station, site_code: result.site_code, target_month: result.target_month, predicted_ec_mS_m: result.predicted_ec_mS_m, unit: result.unit, data_kind: result.data_kind, input_mode: result.input_mode, input_month: result.input_month, issued_at: result.issued_at };
    for (const key of ['p10', 'p25', 'p50', 'p75', 'p90', 'iqr', 'std', 'n_estimators', 'unit', 'method', 'interpretation']) common[`ensemble_${key}`] = result.ensemble_distribution?.[key] ?? '';
    const rows = (result.inputs?.length ? result.inputs : [{}]).map(item => ({ ...common, input_name: item.name, input_value: item.value, input_unit: item.unit, input_source: textValue(item.source) }));
    saveCSV(`${result.station}_${result.target_month}_multivariate.csv`, rows, Object.keys(rows[0]));
  });
  async function load() {
    const req = catalogRequests.next();
    inputRequests.next();
    archive = null; stations = [];
    station.replaceChildren();
    for (const control of controls.values()) control.value = '';
    modelInfo.textContent = ''; source.textContent = ''; inputMonth.textContent = 'Chưa xác định kỳ khí tượng đầu vào.';
    evaluationRequests.next();
    evaluationStation = null;
    evaluationChart.replaceChildren();
    evaluationMetrics.replaceChildren();
    evaluationLegend.hidden = true;
    evaluationStatus.textContent = "Đang tải danh mục mô hình…";
    clearResult("Đang tải danh mục mô hình…");
    try {
      const data = await api("/multivariate/catalog", req);
      if (!req.isCurrent()) return;
      if (!Array.isArray(data.stations)) throw new Error("Danh mục mô hình không hợp lệ.");
      stations = data.stations;
      predictionHistory.setStations(stations);
      window.dispatchEvent(new CustomEvent("workspace:multivariate-catalog", { detail: data }));
      station.replaceChildren();
      for (const item of stations) {
        const option = node("option", item.site_name || item.station);
        option.value = item.station;
        station.append(option);
      }
      refreshMonthChoices();
      month.value = pendingForecastMonth || (validMonth(data.default_target_month) ? data.default_target_month : forecastMonthFromToday(1));
      if (!stations.length) { status.textContent = "Chưa có mô hình đa biến sẵn sàng."; refreshButton(); return; }
      await loadInputs();
    } catch (error) {
      if (req.isCurrent()) { status.textContent = error.message; refreshButton(); }
    }
  }
  async function selectStation(code) {
    const match = stations.find(item => item.site_code === code || item.station === code);
    if (!match) {
      inputRequests.next();
      archive = null;
      station.value = '';
      for (const control of controls.values()) control.value = '';
      modelInfo.textContent = ''; source.textContent = '';
      inputMonth.textContent = 'Chưa xác định kỳ khí tượng đầu vào.';
      evaluationRequests.next(); evaluationStation = null;
      evaluationChart.replaceChildren(); evaluationMetrics.replaceChildren(); evaluationLegend.hidden = true;
      evaluationStatus.textContent = 'Điểm này chưa có mô hình đa biến đã đăng ký.';
      clearResult('Điểm này chưa có mô hình đa biến đã đăng ký. Chọn một trạm trong danh mục để chạy dự báo.');
      return false;
    }
    if (station.value !== match.station) { station.value = match.station; await loadInputs(); }
    return true;
  }
  applyMode();
  return { load, selectStation, clearPrivate() {
    catalogRequests.next(); inputRequests.next(); evaluationRequests.next();
    issuePanel.clearPrivate();
    predictionHistory.clearPrivate();
    clearResult('Đăng nhập để xem dự báo.');
  } };
}
