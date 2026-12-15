import { node, num, save } from '../shared/ui.js';
import { activeForecastContext, forecastModelLabel } from '../shared/forecast-map-overlay.js';
import { DEFAULT_GATE_RULE_PROFILE, evaluateGateIntakeCondition, deriveForecastAdvisoryForGate } from '../shared/gate-intake-rules.js';
import { projectForecastContextForGate } from './gate-forecast-context.js';
import { createRequestGate, requestJSON } from '../api.js';
import { createGateIntakeMeasurementForm } from './gate-intake-measurement-form.js';
import { createGateRuleProfileEditor } from './gate-rule-profile-editor.js';
import { renderGateIntakeConclusion } from './gate-intake-conclusion-summary.js';
import { createGateIntakeEvaluationDetails } from './gate-intake-evaluation-details.js';
import { convertInput, salinityText, toEcMsM } from './gate-salinity-unit.js';

const shortDate = iso => (iso && iso.length >= 10 ? `${iso.slice(8, 10)}/${iso.slice(5, 7)}` : '—');
const fullDate = iso => (iso && iso.length >= 10 ? `${iso.slice(8, 10)}/${iso.slice(5, 7)}/${iso.slice(0, 4)}` : '—');
const trendLabel = trend => ({ RISING: 'Tăng ↑', FALLING: 'Giảm ↓', STABLE: 'Ổn định →' }[trend] || '—');
const daySourceLabel = source => (source === 'PERSISTENCE' ? 'Giữ số đo' : source === 'WITHHELD' ? 'Chưa công bố' : 'Mô hình');
const dayLevel = (ecMsM, profile) => (!Number.isFinite(ecMsM) ? 'unknown'
  : ecMsM >= profile.maxExteriorEcMsM ? 'risk' : ecMsM >= 0.8 * profile.maxExteriorEcMsM ? 'caution' : 'safe');

function gateCoordinates(targetGate) {
  if (!targetGate || targetGate.map_coordinate_status === 'PLACEHOLDER') return null;
  const pair = targetGate.coordinates || targetGate.geometry?.coordinates;
  if (!Array.isArray(pair) || pair.length !== 2) return null;
  const [lon, lat] = pair;
  if (!Number.isFinite(lon) || !Number.isFinite(lat)) return null;
  return { lon, lat, key: `${lon.toFixed(6)},${lat.toFixed(6)}` };
}

function wireForecastContext(ctx) {
  if (!ctx || typeof ctx !== 'object') return ctx;
  if (ctx.contextKind !== 'DAILY_7D_FORECAST') return ctx;
  return {
    contextKind: ctx.contextKind,
    sourceModel: ctx.sourceModel,
    stationId: ctx.stationId,
    stationName: ctx.stationName,
    selectionBasis: ctx.selectionBasis,
    distanceKm: ctx.distanceKm,
    originDate: ctx.originDate,
    targetType: ctx.targetType,
    peakDate: ctx.peakDate,
    peakSalinityGL: ctx.peakSalinityGL,
    nextDayDate: ctx.nextDayDate,
    nextDaySalinityGL: ctx.nextDaySalinityGL,
    trend: ctx.trend,
    referenceStationEc: ctx.referenceStationEc,
    projectedGateEc: null,
  };
}

export function createGateIntakeScreening(host, { now = () => new Date().toISOString(), schedule = setTimeout, cancel = clearTimeout,
  serverEvaluate = payload => requestJSON('/gate-screening/evaluate', { method: 'POST', body: payload }),
  loadDailyP90 = () => requestJSON('/gate-screening/reference-p90'),
  loadDailyContext = null,
  eventTarget = globalThis.window, documentTarget = globalThis.document, role = 'INSPECTOR', defaultUnit = 'gl' } = {}) {
  if (!host) return { setGate() {}, setSpatialFrame() {}, destroy() {} };
  let gate = null, baseFrame = null, externalForecast = activeForecastContext, result = null, expiryTimer = null, disposed = false, evaluationSerial = 0, unit = defaultUnit;
  let dailyPayload = null, dailyLoading = false, dailyError = '', manualStationId = null, lastCoordKey = '';
  const dailyRequests = createRequestGate();
  const staff = role !== 'PUBLIC';
  const controls = new Map();
  const panel = node('section', undefined, 'panel gate-intake-screening');
  panel.append(node('h3', DEFAULT_GATE_RULE_PROFILE.ruleName));
  const gateTitle = node('p', 'Chọn cống để kiểm tra điều kiện lấy nước.', 'gate-screening-gate');
  const version = node('p', `${DEFAULT_GATE_RULE_PROFILE.ruleId} · ${DEFAULT_GATE_RULE_PROFILE.ruleVersion}`, 'subtle');
  const technical = node('details'); technical.append(node('summary', 'Thông tin kỹ thuật'), version);
  panel.append(gateTitle);
  const contextSection = node('section', undefined, 'gate-screening-forecast');
  contextSection.append(node('h3', 'Phần A · Xu thế dự báo'));
  const forecastSummary = node('div'); forecastSummary.id = 'gateIntakeForecastSummary';
  forecastSummary.setAttribute('aria-live', 'polite');
  contextSection.append(forecastSummary);
  const fieldSection = node('section');
  fieldSection.append(node('h3', 'Phần B · Số đo tại cống (cùng một thời điểm)'));
  const form = node('form', undefined, 'field-grid gate-intake-form');
  form.id = 'gateIntakeForm'; form.noValidate = true;
  const addControl = (name, label, type = 'number', target = controls, parent = form) => {
    const control = node('input'); control.type = type; control.name = name;
    if (type === 'number') control.step = 'any';
    const wrapper = node('label', label); wrapper.append(control); parent.append(wrapper); target.set(name, control);
    return control;
  };
  createGateIntakeMeasurementForm(form, controls, addControl, { unit, onUnit: next => {
    for (const name of ['exteriorEcMsM', 'interiorEcMsM']) controls.get(name).value = convertInput(controls.get(name).value, next);
    unit = next; edited();
  } });
  const profileEditor = staff ? createGateRuleProfileEditor(addControl, { loadDailyP90, onChange: () => edited() }) : null;
  const evaluationDetails = staff ? createGateIntakeEvaluationDetails() : null;
  const actions = node('div', undefined, 'wide draft-actions');
  const submit = node('button', 'Kiểm tra điều kiện xem xét lấy nước'); submit.type = 'submit'; submit.disabled = true;
  const download = staff ? node('button', 'Tải bảng kiểm tra JSON ↓', 'secondary') : null;
  if (download) { download.type = 'button'; download.disabled = true; }
  actions.append(submit);
  if (staff) { form.append(profileEditor.details); actions.append(download); }
  form.append(actions);
  const conclusion = node('div', undefined, 'gate-intake-conclusion'); conclusion.id = 'gateIntakeConclusion'; conclusion.setAttribute('role', 'status');
  const serverStatus = node('p', '', 'subtle'); serverStatus.id = 'gateIntakeServerStatus';
  fieldSection.append(form, conclusion);
  if (staff) fieldSection.append(evaluationDetails.expiry);
  fieldSection.append(serverStatus);
  if (staff) fieldSection.append(evaluationDetails.wrap);
  panel.append(contextSection, fieldSection); if (staff) panel.append(technical); host.replaceChildren(panel);

  function readProfile() {
    return profileEditor ? profileEditor.readGateRuleProfile() : DEFAULT_GATE_RULE_PROFILE;
  }
  function activeForecast() {
    if (externalForecast) return externalForecast;
    if (manualStationId === '__NONE__') return null;
    return dailyPayload?.forecastContext || null;
  }
  function gateContext() {
    const current = activeForecast();
    return current ? projectForecastContextForGate(current, gate, baseFrame) : null;
  }
  function renderStationControl() {
    const available = dailyPayload?.availableStations;
    if (!gate || !loadDailyContext || externalForecast || (!Array.isArray(available) || !available.length)) return null;
    const bar = node('div', undefined, 'gate-forecast-station-bar');
    const select = node('select');
    select.id = 'gateForecastStationSelect';
    select.setAttribute('aria-label', 'Chọn trạm dự báo ngày tham chiếu');
    const autoLabel = !manualStationId && dailyPayload?.selectedStation?.name
      ? `Tự động · ${dailyPayload.selectedStation.name}`
      : 'Tự động (gần cống nhất / đại diện vùng)';
    const autoOpt = node('option', autoLabel);
    autoOpt.value = '';
    select.append(autoOpt);
    const nearbyIds = new Set();
    for (const st of dailyPayload.nearbyStations || []) {
      nearbyIds.add(st.stationId);
      const opt = node('option', `${st.name} · ${num(st.distanceKm)} km (gần cống)`);
      opt.value = st.stationId;
      select.append(opt);
    }
    for (const st of available) {
      if (nearbyIds.has(st.stationId)) continue;
      const suffix = Number.isFinite(st.distanceKm) ? ` · ${num(st.distanceKm)} km`
        : st.chainageKm != null ? ` · km ${num(st.chainageKm)}` : '';
      const opt = node('option', `${st.name}${suffix}`);
      opt.value = st.stationId;
      select.append(opt);
    }
    const noneOpt = node('option', 'Tắt ngữ cảnh dự báo (mặc định 6 giờ)');
    noneOpt.value = '__NONE__';
    select.append(noneOpt);
    select.value = manualStationId || '';
    select.addEventListener('change', () => {
      const next = select.value;
      if (next === '__NONE__') {
        dailyRequests.next();
        dailyLoading = false;
        dailyError = '';
        manualStationId = '__NONE__';
        if (result) runEvaluation();
        else renderForecast();
        return;
      }
      manualStationId = next || null;
      fetchDailyContext(gate, manualStationId);
    });
    const label = node('label', 'Trạm dự báo tham chiếu');
    label.append(select);
    bar.append(label);
    return bar;
  }
  function renderForecast() {
    forecastSummary.replaceChildren();
    try {
      const profile = readProfile();
      version.textContent = `${profile.ruleId} · ${profile.ruleVersion}`;
      if (dailyLoading && !externalForecast) {
        forecastSummary.append(node('strong', 'Đang tải xu thế dự báo 7 ngày…'));
        forecastSummary.append(node('p', 'Đang đối chiếu trạm dự báo ngày phù hợp cho công trình.', 'subtle'));
        return;
      }
      const advisory = deriveForecastAdvisoryForGate(gateContext(), profile);
      if (advisory.contextKind === 'DAILY_7D_FORECAST' && dailyPayload?.selectedStation) {
        const station = dailyPayload.selectedStation;
        const head = node('div', undefined, 'gate-forecast-head');
        const badge = node(
          'span',
          advisory.isHighVigilance
            ? `Cảnh giác cao · Hạn mẫu ${advisory.effectiveMaxSampleAgeHours} giờ`
            : `Bình thường · Hạn mẫu ${advisory.effectiveMaxSampleAgeHours} giờ`,
          advisory.isHighVigilance ? 'gate-vigilance-badge gate-vigilance-high' : 'gate-vigilance-badge gate-vigilance-normal',
        );
        const meta = node('span', `Dự báo 7 ngày · Phát hành ${fullDate(station.originDate)} · ${station.targetTypeLabel}`, 'subtle');
        head.append(badge, meta);
        forecastSummary.append(head);

        const stationBar = renderStationControl();
        if (stationBar) forecastSummary.append(stationBar);

        const basisNote = station.selectionBasis === 'NEAREST_FORECAST_STATION' || dailyPayload.selectionBasis === 'NEAREST_FORECAST_STATION'
          ? `Đang dùng tự động: ${station.name} · cách cống ${num(station.distanceKm)} km (đường chim bay; chưa xác lập liên thông thủy lực).`
          : dailyPayload.selectionBasis === 'MANUAL_STATION'
            ? `Đang chọn thủ công: ${station.name}${Number.isFinite(station.distanceKm) ? ` · cách cống ${num(station.distanceKm)} km (đường chim bay)` : ''}.`
            : dailyPayload.gateHasCoordinates
              ? `Không có trạm dự báo ngày trong 50 km · đang dùng tự động trạm đại diện vùng: ${station.name}.`
              : `Công trình chưa có tọa độ xác minh · đang dùng tự động trạm đại diện vùng: ${station.name}.`;
        forecastSummary.append(node('p', basisNote, 'subtle'));

        const metrics = node('div', undefined, 'gate-forecast-metrics');
        const addMetric = (labelText, valueText, subText) => {
          const card = node('div', undefined, 'gate-forecast-metric');
          card.append(node('span', labelText, 'subtle'), node('strong', valueText));
          if (subText) card.append(node('small', subText, 'subtle'));
          metrics.append(card);
        };
        addMetric(
          `Ngày tới (${shortDate(station.nextDay?.date)})`,
          salinityText(station.nextDay?.ecMsM, unit),
          daySourceLabel(station.nextDay?.source),
        );
        addMetric(
          `Cao nhất 7 ngày (${shortDate(station.peak?.date)})`,
          salinityText(station.peak?.ecMsM, unit),
          unit === 'gl' ? `${num(station.peak?.ecMsM)} mS/m` : `${num(station.peak?.salinityGL)} g/L`,
        );
        addMetric(
          'Xu thế 7 ngày',
          trendLabel(station.trend),
          `${station.modelDays} ngày mô hình · ${station.persistenceDays} giữ số đo`,
        );
        forecastSummary.append(metrics);

        const strip = node('div', undefined, 'gate-forecast-days');
        for (const day of station.days || []) {
          const cell = node('div', undefined, 'gate-forecast-day');
          cell.dataset.level = dayLevel(day.ecMsM, profile);
          cell.append(
            node('span', shortDate(day.date), 'gate-day-date'),
            node('strong', day.ecMsM !== null ? salinityText(day.ecMsM, unit) : '—'),
            node('small', daySourceLabel(day.source), 'subtle'),
          );
          strip.append(cell);
        }
        forecastSummary.append(strip);
        forecastSummary.append(node('p', advisory.advisoryMessage));

        const more = node('details');
        more.append(node('summary', 'Xem chi tiết'));
        more.append(node(
          'p',
          `So sánh kích hoạt cảnh giác cao: đỉnh dự báo tại ${station.name} là ${num(advisory.stationForecastEc)} mS/m (${num(station.peak?.salinityGL)} g/L), `
          + `đối chiếu ngưỡng P90 đang áp dụng ${num(advisory.p90Threshold)} mS/m và 80% ngưỡng EC ngoài (${num(advisory.gateRatioThresholdEcMsM)} mS/m).`,
        ));
        if (station.stationP90) {
          const p90 = station.stationP90;
          more.append(node(
            'p',
            `P90 thực nghiệm chuỗi ngày tại ${station.name}: thô ${num(p90.rawP90MsM)} mS/m`
            + (p90.cappedBySafetyLimit ? ` (trần an toàn ${num(p90.appliedP90MsM)} mS/m).` : '.'),
            'subtle',
          ));
        }
        more.append(node('p', 'Lưu ý khoa học: dự báo 7 ngày tại trạm tham chiếu chưa xác lập liên thông thủy lực tới cống, chỉ điều chỉnh thời hạn mẫu đo ở Phần B và không thay thế số đo tại chỗ.', 'subtle'));
        forecastSummary.append(more);
        return;
      }

      const heading = node('strong', advisory.isHighVigilance ? 'Cảnh giác cao' : advisory.hasForecastContext ? 'Chưa kích hoạt cảnh giác cao' : 'Chưa có ngữ cảnh dự báo');
      heading.className = advisory.isHighVigilance ? 'gate-vigilance-high' : '';
      forecastSummary.append(heading);
      const stationBar = renderStationControl();
      if (stationBar) forecastSummary.append(stationBar);
      const more = node('details'); more.append(node('summary', 'Xem chi tiết'));
      if (advisory.hasForecastContext) forecastSummary.append(node('p', `Dự báo tại Mỹ Tho: ${salinityText(advisory.stationForecastEc, unit)}.`, 'gate-screening-main'));
      if (manualStationId === '__NONE__') {
        forecastSummary.append(node('p', `Đã tắt ngữ cảnh dự báo; áp dụng thời hạn mẫu đo mặc định ${advisory.effectiveMaxSampleAgeHours} giờ.`));
      } else if (dailyError && !externalForecast) {
        forecastSummary.append(node('p', `Chưa tải được dự báo 7 ngày (${dailyError}); áp dụng thời hạn mẫu đo mặc định ${advisory.effectiveMaxSampleAgeHours} giờ.`));
        if (gate && loadDailyContext) {
          const retry = node('button', 'Thử tải lại', 'secondary');
          retry.type = 'button';
          retry.addEventListener('click', () => fetchDailyContext(gate, manualStationId));
          forecastSummary.append(retry);
        }
      } else if (dailyPayload && dailyPayload.available === false && !externalForecast) {
        forecastSummary.append(node('p', `${dailyPayload.message || 'Chưa có ngữ cảnh dự báo.'} Áp dụng thời hạn mẫu đo mặc định ${advisory.effectiveMaxSampleAgeHours} giờ.`));
      } else {
        forecastSummary.append(node('p', advisory.advisoryMessage));
      }
      if (advisory.hasForecastContext) {
        const source = ['MULTIVARIATE_RF_5', 'RF_compact'].includes(advisory.sourceModel) ? forecastModelLabel(advisory.sourceModel) : advisory.sourceModel;
        more.append(node('p', `${source} · tháng mục tiêu ${advisory.targetMonth || 'chưa khai báo'} · Tân Châu ${num(advisory.tanchauEc)} → Mỹ Thuận ${num(advisory.mythuanEc)} → Mỹ Tho ${num(advisory.stationForecastEc)} mS/m.`));
        const upstreamBasis = advisory.tanchauBasis === 'TIMELINE_BASELINE' ? 'EC Tân Châu lấy từ Timeline nền.'
          : advisory.tanchauBasis === 'ASSUMED_DEFAULT_25' ? 'EC Tân Châu là giá trị giả định 25 mS/m.'
            : advisory.tanchauBasis === 'MODEL_PREDICTION' ? 'EC ba trạm từ mô hình dự báo; nội suy hai chặng qua Mỹ Thuận.' : 'Chưa khai báo nguồn riêng của EC Tân Châu.';
        more.append(node('p', upstreamBasis, 'subtle'));
        const projected = gateContext();
        more.append(node('p', advisory.projectionBasis === 'GEOMETRIC_AXIS_INTERPOLATION'
          ? `EC dự báo tại vị trí chiếu của cống: ${num(advisory.projectedGateEc)} mS/m · km ${num(projected.projectedChainageKm)}${Number.isFinite(projected.projectionDistanceKm) ? ` · cách trục ${num(projected.projectionDistanceKm)} km` : ''}. Nội suy hình học phục vụ sàng lọc không gian, chưa xác lập kết nối thủy lực.`
          : 'Chưa có vị trí chiếu hợp lệ của cống; dùng EC dự báo Mỹ Tho làm ngữ cảnh thay thế, không coi là EC tại cống.'));
        more.append(node('p', `Cảnh giác cao nếu Mỹ Tho ≥ P90 ${num(advisory.p90Threshold)} mS/m, hoặc EC tại vị trí chiếu ≥ 80% ngưỡng EC ngoài (${num(advisory.gateRatioThresholdEcMsM)} mS/m), hoặc ngữ cảnh mô hình đã bật cảnh giác cao.`, 'subtle'));
      }
      more.append(node('p', 'Xu thế dự báo chỉ điều chỉnh thời hạn mẫu đo. Kết luận ở Phần B cần số đo hiện trường của cả hai phía cống.', 'subtle'));
      forecastSummary.append(more);
    } catch (error) { forecastSummary.append(node('p', error.message, 'error')); }
  }
  function fetchDailyContext(targetGate, stationOverride = manualStationId) {
    if (disposed || !loadDailyContext || !targetGate?.gate_code || externalForecast || stationOverride === '__NONE__') return;
    const req = dailyRequests.next();
    const targetCode = targetGate.gate_code;
    const coords = gateCoordinates(targetGate);
    lastCoordKey = coords ? coords.key : '';
    dailyLoading = true;
    dailyError = '';
    renderForecast();
    Promise.resolve()
      .then(() => loadDailyContext({
        gateCode: targetCode,
        stationId: stationOverride || null,
        lat: coords?.lat ?? null,
        lon: coords?.lon ?? null,
        signal: req.signal,
      }))
      .then(payload => {
        if (disposed || !req.isCurrent() || gate?.gate_code !== targetCode || externalForecast || manualStationId === '__NONE__') return;
        dailyLoading = false;
        dailyPayload = payload || null;
        dailyError = '';
        if (result) runEvaluation();
        else renderForecast();
      })
      .catch(error => {
        if (disposed || !req.isCurrent() || gate?.gate_code !== targetCode || error?.name === 'AbortError') return;
        dailyLoading = false;
        dailyPayload = null;
        dailyError = error?.message || 'Không tải được dữ liệu dự báo 7 ngày.';
        if (result) runEvaluation();
        else renderForecast();
      });
  }
  function invalidate(message = 'Phiếu đã thay đổi. Cần kiểm tra lại điều kiện hiện tại.') {
    evaluationSerial++; cancel(expiryTimer); expiryTimer = null; result = null;
    if (download) download.disabled = true;
    serverStatus.textContent = '';
    conclusion.dataset.status = 'PENDING'; conclusion.textContent = message; evaluationDetails?.clear();
  }
  function measurementInput() {
    const local = controls.get('measuredAtLocal').value;
    return { gateId: gate.gate_code, gateName: gate.gate_name || gate.gate_code,
      ...Object.fromEntries(['exteriorStageM', 'interiorStageM', 'measuredBy', 'mechanicalStatus'].map(name => [name, controls.get(name).value])),
      ...Object.fromEntries(['exteriorEcMsM', 'interiorEcMsM'].map(name => [name, toEcMsM(controls.get(name).value, unit)])),
      measuredAtIso: local ? `${local.length === 16 ? local + ':00' : local}+07:00` : null,
      sameElevationDatum: controls.get('sameElevationDatum').checked === true,
      dataKind: 'DECLARED_FIELD_MEASUREMENT',
    };
  }
  function runEvaluation() {
    if (disposed || !gate) return null;
    cancel(expiryTimer); expiryTimer = null;
    try {
      const measured = measurementInput(), profile = readProfile(), context = gateContext(), evaluatedAt = now();
      result = { ...evaluateGateIntakeCondition(measured, profile, context, evaluatedAt), measurementInput: measured };
      const serial = ++evaluationSerial, localResult = result;
      serverStatus.textContent = 'Đang đối chiếu quy tắc trên máy chủ…';
      if (download) download.disabled = true;
      Promise.resolve().then(() => serverEvaluate({ measurement: measured, profile, forecast_context: wireForecastContext(context), now_iso: evaluatedAt }))
        .then(remote => {
          if (disposed || serial !== evaluationSerial || result !== localResult) return;
          const compared = remote.evaluatedAtIso
            ? evaluateGateIntakeCondition(measured, profile, context, remote.evaluatedAtIso)
            : localResult;
          const localChecks = compared.criteriaChecks.map(item => [item.id, item.status]);
          const remoteChecks = (remote.criteriaChecks || []).map(item => [item.id, item.status]);
          const matches = staff ? remote.status === compared.status && JSON.stringify(remoteChecks) === JSON.stringify(localChecks) &&
            remote.effectiveMaxSampleAgeHours === compared.forecastAdvisory.effectiveMaxSampleAgeHours : remote.status === compared.status;
          serverStatus.textContent = matches ? staff ? 'Máy chủ đã đối chiếu cùng kết quả và từng tiêu chí.' : 'Máy chủ đã đối chiếu kết luận.' :
            `Kết quả khác nhau: giao diện ${compared.status}, máy chủ ${remote.status || 'không rõ'}. Cần kiểm tra trước khi dùng.`;
          serverStatus.dataset.status = matches ? 'MATCH' : 'MISMATCH';
          if (download) download.disabled = !matches;
          if (matches && remote.evaluatedAtIso) {
            result = { ...compared, measurementInput: measured };
            renderGateIntakeConclusion(conclusion, result, unit);
            evaluationDetails?.render(result, unit);
            cancel(expiryTimer);
            const remaining = result.sampleExpiresAtIso
              ? Date.parse(result.sampleExpiresAtIso) - Date.parse(result.evaluatedAtIso) + 1 : 0;
            expiryTimer = remaining > 0 ? schedule(runEvaluation, Math.min(remaining, 2_147_483_647)) : null;
          } else if (matches) {
            renderGateIntakeConclusion(conclusion, result, unit);
          } else if (!matches) {
            cancel(expiryTimer); expiryTimer = null;
            result = null;
            evaluationDetails?.clear();
            conclusion.dataset.status = 'UNVERIFIED';
            conclusion.textContent = remote.statusTitle && remote.summaryReason
              ? `${remote.statusTitle}. ${remote.summaryReason}`
              : 'Chưa xác nhận được kết luận trên máy chủ. Cần kiểm tra lại.';
          }
        }).catch(error => {
          if (disposed || serial !== evaluationSerial) return;
          serverStatus.textContent = `Chưa đối chiếu được với máy chủ: ${error.message}`;
          serverStatus.dataset.status = 'UNVERIFIED';
          if (download) download.disabled = true;
          cancel(expiryTimer); expiryTimer = null;
          result = null;
          evaluationDetails?.clear();
          conclusion.dataset.status = 'UNVERIFIED';
          conclusion.textContent = 'Chưa xác nhận được kết luận trên máy chủ. Thử kiểm tra lại.';
        });
      renderGateIntakeConclusion(conclusion, result, unit);
      conclusion.dataset.status = 'PENDING';
      conclusion.append(node('p', 'Kết quả tạm tính; đang chờ máy chủ xác nhận.'));
      evaluationDetails?.render(result, unit);
      renderForecast();
      const delay = result.sampleExpiresAtIso ? Date.parse(result.sampleExpiresAtIso) - Date.parse(result.evaluatedAtIso) + 1 : 0;
      if (delay > 0) expiryTimer = schedule(runEvaluation, Math.min(delay, 2_147_483_647));
      return result;
    } catch (error) { invalidate(error.message); return null; }
  }
  function setGate(value) {
    const changed = value?.gate_code !== gate?.gate_code;
    const nextCoordKey = gateCoordinates(value)?.key || '';
    const coordsUpdated = !changed && Boolean(nextCoordKey) && nextCoordKey !== lastCoordKey;
    gate = value?.gate_code ? value : null;
    submit.disabled = !gate;
    gateTitle.textContent = gate ? `${gate.gate_name || gate.gate_code} · ${gate.gate_code}` : 'Chọn cống để kiểm tra điều kiện lấy nước.';
    if (changed || !gate) {
      dailyRequests.next();
      dailyLoading = false;
      dailyPayload = null;
      dailyError = '';
      manualStationId = null;
      lastCoordKey = nextCoordKey;
      for (const [name, control] of controls) { control.value = ''; if (name === 'sameElevationDatum') control.checked = false; }
      invalidate(gate ? 'Chưa đánh giá. Nhập bộ số đo tại cống và nhấn kiểm tra.' : 'Chọn cống để kiểm tra điều kiện lấy nước.');
      if (gate && loadDailyContext && !externalForecast) {
        fetchDailyContext(gate, null);
        return;
      }
    } else if (coordsUpdated && loadDailyContext && !externalForecast && !manualStationId) {
      fetchDailyContext(gate, null);
      return;
    } else if (result) runEvaluation();
    renderForecast();
  }
  function updateContext(value) {
    externalForecast = value || null;
    if (!externalForecast && gate && loadDailyContext && manualStationId !== '__NONE__' && !dailyPayload && !dailyLoading) {
      fetchDailyContext(gate, manualStationId);
      return;
    }
    if (result) runEvaluation();
    else renderForecast();
  }
  function setSpatialFrame(value) { baseFrame = value; if (result) runEvaluation(); else renderForecast(); }
  form.addEventListener('submit', event => { event.preventDefault(); runEvaluation(); });
  const edited = () => { invalidate(); renderForecast(); };
  form.addEventListener('input', edited); form.addEventListener('change', edited);
  download?.addEventListener('click', () => {
    if (!result || download.disabled) return;
    if (result.sampleExpiresAtIso && Date.parse(now()) > Date.parse(result.sampleExpiresAtIso)) { runEvaluation(); return; }
    save(`${gate.gate_code}_intake_screening.json`, result);
  });
  const listeners = [['workspace:active-forecast-context', event => updateContext(event.detail)],
    ['workspace:simulation-frame', event => setSpatialFrame(event.detail)],
    ['workspace:live-bulletins-updated', () => {
      if (gate && loadDailyContext && !externalForecast && manualStationId !== '__NONE__') {
        fetchDailyContext(gate, manualStationId);
      }
    }]];
  listeners.forEach(([name, listener]) => eventTarget?.addEventListener(name, listener));
  const refresh = () => { if (!documentTarget?.hidden && result) runEvaluation(); };
  documentTarget?.addEventListener?.('visibilitychange', refresh);
  eventTarget?.addEventListener?.('focus', refresh);
  invalidate('Chọn cống để kiểm tra điều kiện lấy nước.'); renderForecast();
  return { setGate, setSpatialFrame, setForecastContext: updateContext, evaluate: runEvaluation, getResult: () => result,
    destroy() { disposed = true; dailyRequests.next(); cancel(expiryTimer); listeners.forEach(([name, listener]) => eventTarget?.removeEventListener(name, listener));
      documentTarget?.removeEventListener?.('visibilitychange', refresh); eventTarget?.removeEventListener?.('focus', refresh); },
  };
}
