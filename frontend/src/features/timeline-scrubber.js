import { createRequestGate } from '../api.js';
import { workspaceAPI } from '../shared/workspace-api.js';
import { $, node, num } from '../shared/ui.js';
import { formatWater } from '../shared/simulation-display.js';
import { validMonth, validEc, forecastMonthFromToday } from '../shared/forecast-contract.js';
import { resolveValidTimelineMonth } from '../shared/timeline-months.js';
export { resolveValidTimelineMonth } from '../shared/timeline-months.js';

import { ADVISORY_PRESETS } from '../shared/water-advisory.js';
import { EXPANDED_TYPE_OPTIONS, typeLabel, dailyControlsMarkup, strictLegendItems, monthlyContextNotes, OBSERVATION_TYPE_OPTIONS } from './daily-strict-layer.js';
export { ADVISORY_PRESETS };

export function calendarDayWindow(day, min, max) {
  const stamp=Date.parse(`${day}T00:00:00Z`), first=Date.parse(`${min}T00:00:00Z`), last=Date.parse(`${max}T00:00:00Z`);
  if (![stamp,first,last].every(Number.isFinite) || stamp<first || stamp>last) throw new Error('Ngày xem nằm ngoài khoảng dữ liệu; chỉ dự báo đến 7 ngày sau hôm nay.');
  const start=Math.max(first,Math.min(stamp-15*86400000,last-30*86400000));
  return Array.from({length:Math.min(31,Math.floor((last-start)/86400000)+1)},(_,i)=>new Date(start+i*86400000).toISOString().slice(0,10));
}

export function simulationInputLabel(item) {
  if (item?.data_regime === 'OBSERVED_MRC') return `Mẫu nguồn MRC${item.imputed ? ' + nội suy thời gian' : ''}`;
  if (item?.data_regime === 'SEASONAL_SCENARIO') return 'Kịch bản trung vị mùa lịch sử · chưa có khí tượng tương lai';
  if (item?.data_kind === 'MULTIVARIATE_MONTHLY_FORECAST') return 'Dự báo EC đa biến · khí tượng ERA5 đã có';
  return item?.data_regime === 'ML_FORECAST_ERA5' ? 'Ước tính hồi cứu · khí tượng ERA5' : 'Nguồn đầu vào chưa xác định';
}

export function validateThresholds(opening, closing) {
  if (opening === '' || closing === '') throw new Error('Nhập đủ hai ngưỡng EC.');
  const open_below_ec = Number(opening), close_above_ec = Number(closing);
  if (!Number.isFinite(open_below_ec) || !Number.isFinite(close_above_ec) ||
      open_below_ec < 0 || close_above_ec <= open_below_ec) {
    throw new Error('Ngưỡng phải hữu hạn, không âm; ngưỡng lấy nước phải nhỏ hơn ngưỡng ngăn mặn.');
  }
  return { open_below_ec, close_above_ec };
}

export function createSimulationFrameLoader({ api = workspaceAPI, onFrame, onError, onLoading, onClamp, availableMonths } = {}) {
  const requests = createRequestGate();
  return {
    cancel() { requests.next(); },
    setAvailableMonths(months) { availableMonths = [...months]; requests.next(); },
    async load(period, thresholds, { daily = false, observationType, anchorPolicy, method, subset, basis, config, model, h, referenceDate } = {}) {
      const req = requests.next();
      let year_month = daily ? period.slice(0, 7) : period;
      if (!daily && availableMonths !== undefined) {
        const resolved = resolveValidTimelineMonth(year_month, availableMonths);
        if (!resolved.month) { onError?.(new Error('Chưa có tháng Timeline có frame dữ liệu.')); return null; }
        if (resolved.clamped) onClamp?.({ requestedMonth: year_month, ...resolved });
        year_month = resolved.month;
      }
      onLoading?.({ year_month, thresholds, ...(daily ? { observation_date: period } : {}) });
      try {
        const expanded = daily && anchorPolicy === 'EXPANDED';
        // Date delivery combines historical reconstruction with genuine future calendar forecasts.
        const mapped = expanded && Boolean(basis) && (subset || 'all') === 'all';
        const query = new URLSearchParams({ ...(daily ? { date: period } : { year_month }), ...thresholds,
          ...(daily && observationType ? { observation_type: observationType } : {}),
          ...(daily && anchorPolicy && !expanded ? { anchor_policy: anchorPolicy } : {}),
          ...(expanded ? { method: method || 'linear' } : {}),
          ...(expanded && !mapped ? { subset: subset || 'all' } : {}),
          ...(mapped ? { basis, config: config || 'M1', model: model || 'RF', h: h || '1' } : {}),
          ...(mapped && basis === 'delivery' && referenceDate ? { reference_date: referenceDate } : {}) });
        const path = mapped ? '/station-research/map/frame' : expanded ? '/station-research/expanded/frame' : `/simulation/${daily ? 'daily-frame' : 'frame'}`;
        const frame = await api(`${path}?${query}`, { ...req, timeoutMs: 60_000 });
        if (!req.isCurrent()) return null;
        if (frame.year_month !== year_month || frame.simulation_layer !== true ||
            (mapped && basis === 'delivery' && referenceDate && frame.reference_date !== referenceDate) ||
            (daily && (frame.observation_date !== period || !Array.isArray(frame.daily_station_observations))) ||
            !Array.isArray(frame.river_segments) || !Array.isArray(frame.gates) ||
            (frame.inputs && frame.inputs.year_month !== year_month) ||
            (Array.isArray(frame.gates) && frame.gates.some(gate => !gate?.gate_code || (gate.simulated_outside_ec_mS_m == null
              ? gate.ec_status !== 'NO_ESTIMATE' : !validEc(gate.simulated_outside_ec_mS_m)))) ||
            frame.thresholds?.open_below_ec_ms_m !== thresholds.open_below_ec ||
            frame.thresholds?.close_at_or_above_ec_ms_m !== thresholds.close_above_ec) {
          throw new Error('Khung mô phỏng không khớp thời điểm hoặc ngưỡng đang chọn.');
        }
        onFrame?.(frame);
        return frame;
      } catch (error) {
        if (req.isCurrent() && error.name !== 'AbortError') onError?.(error);
        return null;
      }
    },
  };
}

export function renderSpatialSummary(frame) {
  const box = $('simulationSpatialSummary');
  if (!box) return;
  box.replaceChildren();
  box.hidden = !frame;
  if (!frame) return;
  const counts = new Map();
  let noEstimate = 0;
  for (const gate of frame.gates || []) {
    if (gate.ec_status === 'NO_ESTIMATE') { noEstimate += 1; continue; }
    counts.set(gate.simulated_gate_state, (counts.get(gate.simulated_gate_state) || 0) + 1);
  }
  const group = node('div', undefined, 'spatial-kpi-group');
  const heading = frame.mode === 'DAILY_STRICT' ? 'Quan trắc ngày' : frame.mode === 'MONTHLY_CONTEXT' ? 'Bối cảnh tháng' : 'Mô phỏng';
  group.append(node('strong', frame.research_expanded
    ? `${frame.delivery_kind === 'FUTURE_FORECAST' ? 'Dự báo tương lai' : 'Nghiên cứu ngày'} · ${frame.n_anchors} neo nhiều nhất trên một sông · ${num(frame.supported_length_km)} km được hỗ trợ`
    : `${heading} · ${(frame.gates || []).length} cống`));
  for (const [code, label, color] of [
    ['OPEN_INTAKE', 'thuận lợi theo ngưỡng', 'safe'],
    ['CAUTION_TRANSITION', 'cần đo kiểm', 'caution'],
    ['CLOSED_SALINITY_BARRIER', 'ngăn mặn', 'risk'],
  ]) {
    group.append(node('span', `${counts.get(code) || 0} ${label}`, `spatial-pill pill-${color}`));
    counts.delete(code);
  }
  const unknown = [...counts.values()].reduce((sum, count) => sum + count, 0);
  if (unknown) group.append(node('span', `${unknown} chưa xác định`, 'spatial-pill'));
  if (noEstimate) group.append(node('span', `${noEstimate} chưa có ước tính (liên kết cống – sông chưa duyệt hoặc ngoài miền neo)`, 'spatial-pill'));
  const open = frame.thresholds?.open_below_ec_ms_m;
  const close = frame.thresholds?.close_at_or_above_ec_ms_m;
  const levels = node('div', undefined, 'spatial-kpi-group');
  if (Number.isFinite(open) && Number.isFinite(close) && close > open) {
    levels.append(node('span', `EC dưới ${num(open)} mS/m: dưới ngưỡng lấy`, 'spatial-pill pill-safe'));
    levels.append(node('span', `EC ${num(open)}–<${num(close)} mS/m: chuyển tiếp`, 'spatial-pill pill-caution'));
    levels.append(node('span', `EC từ ${num(close)} mS/m: đạt ngưỡng ngừng lấy`, 'spatial-pill pill-risk'));
  }
  const input = frame.mode === 'DAILY_STRICT' ? `${frame.delivery_kind === 'FUTURE_FORECAST' ? 'Dự báo tương lai' : frame.delivery_kind === 'HISTORICAL_RECONSTRUCTION' ? 'Bổ khuyết quá khứ' : 'Quan trắc ngày'} ${frame.observation_date} · ${typeLabel(frame.observation_type)} · ${frame.n_anchors ?? 0} neo trên tuyến nhiều neo nhất. `
    : frame.inputs ? `Đầu vào ${frame.year_month}: ${simulationInputLabel(frame.inputs)} · ${frame.interpolation_mode === 'PIECEWISE_3_STATION' ? 'Nội suy 3 trạm, 2 chặng qua Mỹ Thuận' : 'Nội suy 2 trạm · khuyết mẫu Mỹ Thuận'}. ` : '';
  const notes = [...strictLegendItems(frame), ...monthlyContextNotes(frame)];
  const details = node('ul', undefined, 'spatial-context-notes');
  details.setAttribute('aria-label', frame.mode === 'DAILY_STRICT' ? 'Chú giải lớp quan trắc ngày nghiêm ngặt' : 'Nhãn bối cảnh tháng');
  details.append(...notes.map(text => node('li', text)));
  box.append(group, levels, node('small', `${input}Màu theo ngưỡng cảnh báo EC của kịch bản đang chọn. Chọn cống hoặc nhánh để xem chi tiết.`, 'spatial-click-hint'), ...(notes.length ? [details] : []));
}

export function createTimelineScrubber({ initialMode = 'day' } = {}) {
  const host = $('simulationTimeline');
  const state = { items: [], index: 0, unit: 'ec', thresholds: { ...ADVISORY_PRESETS.citrus }, playing: false, speed: 1 };
  const initialRequests = createRequestGate();
  const dateRequests = createRequestGate();
  let mode = initialMode;
  let selectedDate = '';
  let referenceDate = '';
  let minDate = '', maxDate = '';
  let playbackTimer, scrubTimer, thresholdTimer, playbackGeneration = 0, pendingMonth = null, clampNotice = '';
  let forecastJumpButtons = [];
  let dayItems = [];
  const modelSetting = id => document.getElementById(id)?.value || undefined;
  let forecastContext = null, statusMessage = '', statusError = false, currentFrame = null;
  host.innerHTML = `<div id="simulationProfilePanel" hidden><div id="simulationRiverProfile" hidden></div></div><div class="timeline-banner"><div class="timeline-month"><small>Tháng đang xem</small><strong id="simulationMonth">—</strong><span id="simulationRegime" class="timeline-regime">Đang đọc dữ liệu</span></div><div class="timeline-stations"><div><small>Thượng lưu: Tân Châu</small><strong id="simulationTanChau">—</strong></div><div><small>Trung lưu: Mỹ Thuận</small><strong id="simulationMyThuan">—</strong></div><div><small>Hạ lưu: Mỹ Tho</small><strong id="simulationMyTho">—</strong></div></div><p id="simulationWeather" class="timeline-weather"></p></div>
    <div class="timeline-controls"><button id="simulationPrev" type="button" aria-label="Lùi một bước">‹</button><button id="simulationPlay" type="button" disabled>Phát</button><button id="simulationNext" type="button" aria-label="Tiến một bước">›</button><label class="timeline-speed">Tốc độ<select id="simulationSpeed"><option value="1">1x</option><option value="2">2x</option><option value="4">4x</option></select></label><label class="timeline-month-picker">Chọn tháng<select id="simulationMonthPicker" aria-label="Chọn tháng có frame dữ liệu" disabled></select></label><input id="simulationSlider" type="range" min="0" max="0" value="0" step="1" disabled aria-label="Tháng mô phỏng" aria-valuetext="Đang tải"><button id="simulationRetry" type="button" hidden>Thử lại</button></div>
    <div class="timeline-axis"><span id="simulationStart">—</span><span>QUAN TRẮC MRC <i></i> KHÍ TƯỢNG &amp; ML</span><span id="simulationEnd">—</span></div>
    <div class="timeline-secondary"><div class="profile-dock-heading"><button id="simulationProfileToggle" type="button" aria-expanded="false" aria-controls="simulationProfilePanel">Xem cắt dọc sông</button><span id="simulationProfileTitle" class="profile-dock-title">Sơ đồ cắt dọc Sông Tiền</span></div><div id="simulationJumps" class="timeline-jumps" aria-label="Chọn nhanh giai đoạn"></div></div><p id="simulationStatus" class="timeline-status" role="status">Đang tải trục sông và dòng thời gian…</p>`;
  host.dataset.profileExpanded = 'false';
  host.dataset.mode = mode;
  host.innerHTML = `<div class="daily-map-controls" role="group" aria-label="Thời điểm mô phỏng">
    <button id="simulationModeMonth" type="button" aria-pressed="true">Tháng</button>
    <button id="simulationModeDay" type="button" aria-pressed="false" disabled>Ngày</button>
    <label id="simulationDateControl" hidden>Chọn ngày <select id="simulationDatePicker" disabled></select></label>
    <label id="simulationDateAnyControl" hidden><span id="simulationDateLabel">Ngày xem</span> <input id="simulationDateInput" type="date" disabled></label>
    ${dailyControlsMarkup()}
  </div>${host.innerHTML}`;
  const datePicker = $('simulationDatePicker');
  $('simulationProfileToggle').addEventListener('click', () => {
    const expanded = $('simulationProfilePanel').hidden;
    $('simulationProfilePanel').hidden = !expanded;
    host.dataset.profileExpanded = String(expanded);
    $('simulationProfileToggle').setAttribute('aria-expanded', String(expanded));
    $('simulationProfileToggle').textContent = expanded ? 'Ẩn cắt dọc sông' : 'Xem cắt dọc sông';
    emit('workspace:simulation-profile-toggle', { expanded });
  });
  const slider = $('simulationSlider'), play = $('simulationPlay');
  function emit(name, detail) { window.dispatchEvent(new CustomEvent(name, { detail })); }
  function refreshForecastJumps() {
    for (const [button, offset] of forecastJumpButtons) button.textContent = `${offset ? 'Tháng sau' : 'Tháng này'} · ${forecastMonthFromToday(offset)}`;
  }
  window.addEventListener('focus', refreshForecastJumps);
  function stop() {
    playbackGeneration += 1;
    state.playing = false;
    clearTimeout(playbackTimer);
    play.textContent = 'Phát';
    play.setAttribute('aria-pressed', 'false');
  }
  function status(text, error = false) {
    statusMessage = text; statusError = error;
    renderStatus();
  }
  function renderStatus() {
    const text = forecastContext ? `Đang xem lớp sông dự báo ${forecastContext.targetMonth} · Tân Châu ${num(forecastContext.tanchauEc)} → Mỹ Thuận ${num(forecastContext.mythuanEc)} → Mỹ Tho ${num(forecastContext.mythoEc)} mS/m · nội suy 3 trạm; cống của Timeline nền tạm ẩn.` : statusMessage;
    $('simulationStatus').textContent = clampNotice ? `${clampNotice} ${text}` : text;
    $('simulationStatus').title = $('simulationStatus').textContent;
    $('simulationStatus').classList.toggle('is-error', statusError);
  }
  function frameStatus(frame) {
    const ecConversionNote = state.unit === 'ec' ? ' EC hiển thị được quy đổi tham khảo từ độ mặn (0,0064 g/L = 1 mS/m).' : '';
    if (frame.value_basis === 'delivery' && frame.training?.status === 'TRAINED_AND_EVALUATED') {
      const score = frame.training.scores?.find(s => s.split === 'test' && s.scenario === 'NATURAL');
      const paired = frame.training.paired_test;
      return `${frame.observation_date} · ${typeLabel(frame.observation_type)} · ${frame.delivery_kind === 'FUTURE_FORECAST' ? 'Dự báo' : 'Ước lượng quá khứ'} từ ${frame.model.family}. Bấm trạm để xem giá trị, nguồn và loại ước lượng. ${frame.forecast.nature}${score ? ` Sai số kiểm tra mô hình: ${num(score.station_macro_MAE)} g/L.` : ''}${paired && paired.model_macro_MAE >= paired.persistence_macro_MAE ? ' Mô hình thử nghiệm chưa vượt mốc giữ số đo gần nhất.' : ''}${ecConversionNote}${frame.values_withheld ? ' Một số giá trị hạn chế công bố.' : ''}`;
    }
    if (frame.value_basis === 'observed' && frame.daily_station_observations?.length) return `Số đo ngày ${frame.observation_date} · ${typeLabel(frame.observation_type)}. Bấm trạm để đọc giá trị và nguồn; bật Nội suy để xem đoạn sông đủ điều kiện.${ecConversionNote}${frame.values_withheld ? ' Một số giá trị hạn chế công bố.' : ''}`;
    if (frame.observation_date && !frame.daily_station_observations?.length && frame.delivery_kind !== 'FUTURE_FORECAST') return `Ngày ${frame.observation_date} · ${typeLabel(frame.observation_type)}: chưa có số đo hoặc ước tính bổ khuyết trong phạm vi mô hình đã kiểm tra. Chọn ngày khác.`;
    if (frame.delivery_kind === 'FUTURE_FORECAST') return frame.model_available
      ? `Dự báo nghiên cứu ngày ${frame.observation_date} (+${frame.forecast.actual_lead_days} ngày) · ${typeLabel(frame.observation_type)} · M1 D+1 lặp, tham chiếu ${frame.forecast.reference_dates.join(', ')}. Quy tắc lặp chưa kiểm định độc lập; tháng 12 ngoài mùa huấn luyện.${frame.values_withheld ? ' Giá trị chỉ dành cho tài khoản nội bộ.' : ''}`
      : `Ngày dự báo ${frame.observation_date} · ${typeLabel(frame.observation_type)}: chưa có dự báo đủ đầu vào cho kiểu này. Không thay bằng số đo hoặc kiểu khác.`;
    if (frame.delivery_kind === 'HISTORICAL_RECONSTRUCTION') return `Bổ khuyết quá khứ ngày ${frame.observation_date} · ${typeLabel(frame.observation_type)} · thực đo ưu tiên, ngày thiếu dùng ước tính ngoài tập học; không phải số đo.${frame.values_withheld ? ' Giá trị hạn chế quyền công bố.' : ''}`;
    if (frame.values_withheld && !frame.observation_date) return `Khung tháng ${frame.year_month}: công khai vị trí và bối cảnh khí tượng; giá trị MRC/RIA2 và nội suy dẫn xuất đang hạn chế quyền công bố.`;
    if (frame.research_expanded) return `Đang xem nghiên cứu mở rộng ngày ${frame.observation_date} · ${typeLabel(frame.observation_type)} · ${frame.interpolation_method_label}${frame.values_withheld ? ' · giá trị không công khai, cần đăng nhập nội bộ' : ''}. Không dùng cho quyết định vận hành.`;
    if (frame.mode === 'DAILY_STRICT') return `Đang xem quan trắc ngày ${frame.observation_date} · ${OBSERVATION_TYPE_OPTIONS.find(o => o.value === frame.observation_type)?.label || frame.observation_type} · chỉ nội suy giữa hai neo cùng ngày, cùng kiểu, cùng tuyến · ${frame.anchor_policy}${frame.layer_fully_verified ? '' : ' (lớp nghiên cứu)'} · phương pháp ${frame.interpolation_method}, chờ benchmark. Đoạn nét đứt: ngoài miền nội suy.`;
    if (frame.observation_date) return `Đang xem ${frame.observation_date} · EC hạ lưu theo ngày và neo thượng lưu theo tháng ${frame.year_month}. Chọn điểm trạm để xem EC và nguồn.`;
    return `Đang xem ${frame.year_month} · ${state.unit === 'ec' ? 'EC nội suy (mS/m)' : 'độ mặn quy đổi ước tính (g/L)'} trên trục Sông Tiền và các nhánh có cống · ${simulationInputLabel(frame.inputs)}. Màu cảnh báo theo mốc EC đang chọn; cần đo thực tế tại nơi sử dụng.`;
  }
  function formatLegendBound(value) {
    if (state.unit === 'salinity') {
      const salinity = (value * 0.0064).toLocaleString('vi-VN', { maximumFractionDigits: 2 });
      return `${num(value)} mS/m (~${salinity} g/L)`;
    }
    return `${num(value)} mS/m`;
  }
  function renderGateThresholds(open, close) {
    const valid = Number.isFinite(open) && Number.isFinite(close) && close > open;
    const title = $('simulationLegendTitle');
    if (title) {
      title.textContent = state.unit === 'salinity'
        ? 'Dải màu cảnh báo EC · mS/m (kèm g/L ước tính)'
        : 'Dải màu cảnh báo EC mô phỏng · mS/m';
    }
    $('simulationLegendGateThresholds').textContent = valid
      ? `EC càng cao nước càng mặn · Xem xét lấy <${num(open)} mS/m; ngăn mặn từ ${num(close)} mS/m.`
      : 'Ngưỡng cảnh báo chưa hợp lệ; kiểm tra hai giá trị đã nhập.';
    $('simulationLegendTicks').replaceChildren(...(valid ? [
      node('span', `An toàn · Dưới ${formatLegendBound(open)}`, 'ec-level-safe'),
      node('span', `Chú ý · ${num(open)} đến dưới ${formatLegendBound(close)}`, 'ec-level-caution'),
      node('span', `Nguy cơ mặn · Từ ${formatLegendBound(close)}`, 'ec-level-risk'),
    ] : [node('span', 'Chưa có mức cảnh báo hợp lệ')]));
  }
  window.addEventListener('workspace:active-forecast-context', event => {
    forecastContext = event.detail; renderStatus();
  });
  function renderBanner() {
    const item = state.items[state.index];
    if (!item) return;
    slider.value = state.index;
    slider.setAttribute('aria-valuetext', item.year_month);
    slider.style.setProperty('--progress', `${state.index / Math.max(1, state.items.length - 1) * 100}%`);
    $('simulationMonth').textContent = item.year_month;
    $('simulationMonthPicker').value = item.year_month;
    const regime = resolveValidTimelineMonth(item.year_month, [item.year_month]);
    const observed = regime.regimeLabel === 'HISTORICAL_MRC_OBSERVED';
    $('simulationRegime').textContent = item.values_withheld
      ? 'Chỉ metadata · giá trị MRC/RIA2 chưa được phép công bố'
      : `${simulationInputLabel(item)} · ${item.interpolation_mode === 'PIECEWISE_3_STATION' ? 'Nội suy 3 trạm, 2 chặng' : 'Nội suy 2 trạm: khuyết mẫu Mỹ Thuận'}`;
    $('simulationRegime').dataset.regime = observed ? 'observed' : 'estimate';
    $('simulationRegime').title = observed ? 'Tổng hợp các mẫu nguồn sẵn có, giữ cờ O/E và chất lượng; không đại diện chuỗi đo liên tục cả tháng. Đoạn sông và cống là mô phỏng.' : item.data_regime === 'SEASONAL_SCENARIO' ? 'Kịch bản tham khảo từ trung vị lịch sử cùng tháng; không phải dự báo khí tượng tương lai hay số đo thực tế.' : 'Dự báo hoặc ước tính từ mô hình; chưa phải dự báo vận hành được kiểm chứng.';
    $('simulationTanChau').textContent = formatWater(item.tan_chau_ec_mS_m, state.unit, item.tan_chau_salinity_g_l);
    $('simulationMyTho').textContent = formatWater(item.my_tho_ec_mS_m, state.unit, item.my_tho_salinity_g_l);
    $('simulationMyThuan').textContent = Number.isFinite(item.my_thuan_ec_mS_m) ? formatWater(item.my_thuan_ec_mS_m, state.unit) : 'Khuyết mẫu · nội suy 2 trạm';
    const direction = item.wind?.direction_from_degrees;
    const directionNote = Number.isFinite(direction) ? ` · từ ${Math.round(direction)}°`
      : item.wind?.visualization?.kind === 'SEASONAL_VECTOR_CLIMATOLOGY' ? ' · hướng trên bản đồ ước tính theo mùa'
      : ' · chưa có hướng';
    $('simulationWeather').textContent = `${item.data_regime === 'SEASONAL_SCENARIO' ? 'Trung vị ERA5 2010–2023' : 'ERA5'} · Mưa ${num(item.rainfall_mm)} mm · ${num(item.temperature_degC)} °C · Gió ${num(item.wind_speed_ms)} m/s${directionNote}${item.imputed && item.data_regime !== 'SEASONAL_SCENARIO' ? ' · EC có nội suy thời gian' : ''}`;
  }
  const loader = createSimulationFrameLoader({
    availableMonths: [],
    onLoading(detail) {
      currentFrame = null;
      renderGateThresholds(detail.thresholds?.open_below_ec, detail.thresholds?.close_above_ec);
      renderSpatialSummary(null);
      host.dataset.loading = 'true';
      status(`Đang tải kịch bản ${detail.observation_date ? `ngày ${detail.observation_date}` : `tháng ${detail.year_month}`}…`);
      $('simulationRetry').hidden = true;
      emit('workspace:simulation-loading', detail);
    },
    onFrame(frame) {
      currentFrame = frame;
      $('simulationProfileTitle').textContent = 'Sơ đồ cắt dọc Sông Tiền';
      renderGateThresholds(frame.thresholds?.open_below_ec_ms_m, frame.thresholds?.close_at_or_above_ec_ms_m);
      renderSpatialSummary(frame);
      host.dataset.loading = 'false';
      emit('workspace:simulation-frame', frame);
      status(frameStatus(frame));
      if (frame.observation_date) {
        $('simulationRegime').textContent = frame.delivery_kind === 'FUTURE_FORECAST'
          ? 'Dự báo tương lai · nghiên cứu'
          : frame.value_basis === 'observed'
            ? 'Số đo thực tế theo ngày'
            : ['delivery', 'model'].includes(frame.value_basis)
              ? (frame.forecast?.status === 'POSTHOC_RECONSTRUCTION' || frame.delivery_kind === 'HISTORICAL_RECONSTRUCTION'
                  ? 'Tái dựng quá khứ · mô hình'
                  : 'Ước tính mô hình')
              : 'Thực đo / ước tính bổ khuyết';
        $('simulationWeather').textContent = '';
      }
    },
    onError(error) {
      currentFrame = null;
      renderSpatialSummary(null);
      host.dataset.loading = 'false';
      stop();
      status(error.message, true);
      $('simulationRetry').hidden = false;
    },
  });
  function requestFrame() {
    if ((mode === 'month' && !state.items.length) || (mode === 'day' && (!selectedDate || datePicker.disabled))) return Promise.resolve(null);
    clearTimeout(scrubTimer);
    // Every entry point (jump, play, retry or scrub) must use the visible inputs.
    // An invalid edit must never revive a frame with previously valid thresholds.
    try {
      state.thresholds = validateThresholds($('simulationOpenBelow').value, $('simulationCloseAbove').value);
    } catch (error) {
      renderGateThresholds(null, null);
      loader.cancel();
      renderSpatialSummary(null);
      emit('workspace:simulation-loading', { year_month: mode === 'day' ? selectedDate.slice(0, 7) : state.items[state.index].year_month, thresholds: null });
      host.dataset.loading = 'false';
      stop();
      status(error.message, true);
      return Promise.resolve(null);
    }
    return loader.load(mode === 'day' ? selectedDate : state.items[state.index].year_month, { ...state.thresholds },
      { daily: mode === 'day', observationType: $('simulationObservationType').value, anchorPolicy: $('simulationAnchorPolicy').value,
        method: $('simulationMethod').value, subset: $('simulationSubset').value, basis: modelSetting('mapBasis') || 'observed',
        config: modelSetting('mapModelConfig'), model: modelSetting('mapModelFamily'), h: modelSetting('mapModelH'), referenceDate });
  }
  // The same slider, play and step controls serve both modes; in day mode they walk the dates that have data.
  function renderDaySlider() {
    const delivery = modelSetting('mapBasis') === 'delivery';
    const index = Math.max(0, dayItems.indexOf(selectedDate));
    slider.max = Math.max(0, dayItems.length - 1);
    slider.value = index;
    slider.setAttribute('aria-label', 'Ngày dự báo hoặc bổ khuyết');
    slider.setAttribute('aria-valuetext', selectedDate || 'chưa chọn');
    slider.style.setProperty('--progress', `${index / Math.max(1, dayItems.length - 1) * 100}%`);
    $('simulationMonth').textContent = selectedDate || '—';
    $('simulationDateLabel').textContent = delivery ? 'Ngày xem' : 'Ngày xem số đo';
    $('simulationDateInput').value = selectedDate;
    $('simulationPrev').disabled = delivery && selectedDate<=minDate;
    $('simulationNext').disabled = delivery && selectedDate>=maxDate;
    if (!delivery) { $('simulationDateInput').removeAttribute('max'); $('simulationDateInput').removeAttribute('min'); }
    $('simulationStart').textContent = dayItems[0] || '—';
    $('simulationEnd').textContent = dayItems.at(-1) || '—';
    datePicker.value = selectedDate;
  }
  function chooseDay(day) {
    if (modelSetting('mapBasis') === 'delivery') {
      try { const window=calendarDayWindow(day,minDate,maxDate); if (!dayItems.includes(day)) dayItems=window; }
      catch (error) { $('simulationDateInput').value=selectedDate; status(error.message,true); return Promise.resolve(null); }
    }
    selectedDate = day;
    if (!dayItems.includes(day)) {
      dayItems = [...dayItems, day].sort();
    }
    renderDaySlider();
    return requestFrame();
  }
  function stepBy(offset) {
    stop(); clampNotice = '';
    if (mode !== 'day') return chooseIndex(state.index + offset);
    if (modelSetting('mapBasis') === 'delivery') {
      const next=new Date(Date.parse(`${selectedDate}T00:00:00Z`)+offset*86400000).toISOString().slice(0,10);
      return next<minDate || next>maxDate ? Promise.resolve(null) : chooseDay(next);
    }
    if (!dayItems.length) return Promise.resolve(null);
    const index = Math.max(0, Math.min(dayItems.length - 1, Math.max(0, dayItems.indexOf(selectedDate)) + offset));
    return chooseDay(dayItems[index]);
  }
  function syncConversionNote() {
    const note = $('simulationConversionNote');
    if (!note) return;
    if (mode === 'day' && state.unit === 'ec') {
      note.hidden = false;
      note.textContent = 'EC ngày được quy đổi tham khảo từ độ mặn bản tin/mô hình (g/L ÷ 0,0064); không phải EC đo trực tiếp.';
    } else if (mode !== 'day' && state.unit === 'salinity') {
      note.hidden = false;
      note.textContent = 'Độ mặn chỉ là ước tính quy đổi từ EC (1 mS/m ≈ 0,0064 g/L); màu cảnh báo vẫn theo EC.';
    } else {
      note.hidden = true;
      note.textContent = '';
    }
  }
  function renderMode(next) {
    mode = next;
    host.dataset.mode = next;
    $('simulationModeMonth').setAttribute('aria-pressed', String(next === 'month'));
    $('simulationModeDay').setAttribute('aria-pressed', String(next === 'day'));
    $('simulationDateControl').hidden = true;
    $('simulationDateAnyControl').hidden = next !== 'day';
    host.dispatchEvent?.(new CustomEvent('timeline:mode', { bubbles: true, detail: { mode: next } }));
    $('simulationObservationTypeControl').hidden = next !== 'day';
    const caption = host.querySelector?.('.timeline-month small'); if (caption) caption.textContent = next === 'day' ? 'Ngày đang xem' : 'Tháng đang xem';
    $('simulationAnchorPolicyControl').hidden = true;
    syncPolicyControls();
    syncConversionNote();
  }
  function syncPolicyControls() {
    const expanded = $('simulationAnchorPolicy').value === 'EXPANDED';
    $('simulationMethodControl').hidden = true;
    $('simulationSubsetControl').hidden = true;
    const types = $('simulationObservationType');
    const current = types.value;
    const allTypes = expanded ? [...OBSERVATION_TYPE_OPTIONS, ...EXPANDED_TYPE_OPTIONS] : OBSERVATION_TYPE_OPTIONS;
    const wanted = modelSetting('mapBasis') === 'delivery' ? allTypes.filter(o => ['at_07h', 'daily_max_2peaks', 'max_to_morning'].includes(o.value)) : allTypes;
    types.replaceChildren(...wanted.map(item => { const option = node('option', item.label); option.value = item.value; return option; }));
    types.value = wanted.some(item => item.value === current) ? current : wanted[0].value;
  }
  async function loadDates() {
    const req = dateRequests.next();
    currentFrame = null;
    loader.cancel();
    renderSpatialSummary(null);
    emit('workspace:simulation-loading', { year_month: state.items[state.index]?.year_month, thresholds: state.thresholds });
    datePicker.disabled = true;
    $('simulationDateInput').disabled=true;
    $('simulationRetry').hidden = true;
    host.dataset.loading = 'true';
    status('Đang tải ngày dự báo và bổ khuyết quá khứ…');
    try {
      const expanded = $('simulationAnchorPolicy').value === 'EXPANDED';
      const query = new URLSearchParams({ observation_type: $('simulationObservationType').value,
        ...(expanded ? { subset: $('simulationSubset').value } : { anchor_policy: $('simulationAnchorPolicy').value }) });
      const basis = modelSetting('mapBasis') || 'observed';
      const mapped = expanded && basis && basis !== 'observed' && $('simulationSubset').value === 'all';
      const path = mapped ? '/station-research/map/dates' : expanded ? '/station-research/expanded/dates' : '/simulation/daily-dates';
      const dateQuery = mapped ? new URLSearchParams({ observation_type: $('simulationObservationType').value,
        config: modelSetting('mapModelConfig') || 'M1', model: modelSetting('mapModelFamily') || 'RF', h: modelSetting('mapModelH') || '1', basis,
        ...(basis === 'delivery' && referenceDate ? { reference_date: referenceDate } : {}) }) : query;
      const { items, default_date: defaultDate, anchor_counts: anchorCounts = {}, min_date: firstDate, max_date: lastDate } = await workspaceAPI(`${path}?${dateQuery}`, req);
      if (!req.isCurrent()) return;
      if (basis === 'delivery') {
        referenceDate = '';
        minDate=firstDate; maxDate=lastDate;
        $('simulationDateInput').min=minDate;
        $('simulationDateInput').max=maxDate;
      }
      if (!Array.isArray(items) || !items.length) throw new Error('Chưa có ngày quan trắc cho kiểu đã chọn.');
      datePicker.replaceChildren(...items.map(day => {
        const option = node('option', `${day} · ${anchorCounts[day] ?? 0} neo`); option.value = day;
        return option;
      }));
      if (basis === 'delivery' ? !selectedDate || selectedDate<minDate || selectedDate>maxDate : !items.includes(selectedDate)) {
        const month = state.items[state.index]?.year_month;
        selectedDate = defaultDate || items.findLast(day => day.startsWith(month)) || items.at(-1);
      }
      dayItems = basis==='delivery' ? calendarDayWindow(selectedDate,minDate,maxDate) : items;
      datePicker.disabled = false;
      $('simulationDateInput').disabled=false;
      renderDaySlider();
      await requestFrame();
    } catch (error) {
      if (!req.isCurrent()) return;
      host.dataset.loading = 'false';
      status(error.message, true);
      $('simulationRetry').hidden = false;
    }
  }
  $('simulationModeDay').addEventListener('click', () => {
    if (mode === 'day') return;
    stop(); clearTimeout(scrubTimer); clearTimeout(thresholdTimer);
    clampNotice = '';
    renderMode('day');
    emit('workspace:simulation-selection', { year_month: state.items[state.index]?.year_month, source: 'user' });
    loadDates();
  });
  $('simulationModeMonth').addEventListener('click', () => {
    if (mode === 'month') return;
    dateRequests.next();
    renderMode('month');
    slider.max = Math.max(0, state.items.length - 1);
    slider.setAttribute('aria-label', 'Tháng mô phỏng');
    renderBanner();
    requestFrame();
  });
  datePicker.addEventListener('change', () => { stop(); chooseDay(datePicker.value); });
  $('simulationDateInput').addEventListener('change', event => {
    const day = event.target.value;
    if (!day) return;
    stop();
    if (modelSetting('mapBasis') === 'delivery') {
      chooseDay(day);
      return;
    }
    if (dayItems.includes(day)) { chooseDay(day); return; }
    // The server decides whether this date has an estimate; never snap an arbitrary date to a different day.
    chooseDay(day);
  });
  $('simulationPrev').addEventListener('click', () => stepBy(-1));
  $('simulationNext').addEventListener('click', () => stepBy(1));
  host.addEventListener('timeline:settings', () => { syncPolicyControls(); if (mode === 'day') { stop(); loadDates(); } });
  for (const id of ['simulationObservationType', 'simulationSubset']) $(id).addEventListener('change', () => { if (mode === 'day') loadDates(); });
  $('simulationAnchorPolicy').addEventListener('change', () => { syncPolicyControls(); if (mode === 'day') loadDates(); });
  $('simulationMethod').addEventListener('change', () => { if (mode === 'day') requestFrame(); });
  function chooseIndex(index, debounce = false, source = 'user') {
    if (!state.items.length) return Promise.resolve(null);
    currentFrame = null;
    state.index = Number.isFinite(index) ? Math.max(0, Math.min(state.items.length - 1, Math.trunc(index))) : 0;
    emit('workspace:simulation-selection', { year_month: state.items[state.index].year_month, source });
    renderBanner();
    loader.cancel();
    renderSpatialSummary(null);
    emit('workspace:simulation-loading', { year_month: state.items[state.index]?.year_month, thresholds: state.thresholds });
    if (debounce) {
      clearTimeout(scrubTimer);
      status(`Đang chọn tháng ${state.items[state.index]?.year_month}…`);
      host.dataset.loading = 'true';
      scrubTimer = setTimeout(requestFrame, 120);
      return Promise.resolve(null);
    }
    return requestFrame();
  }
  function resolveMonth(month) {
    const resolved = resolveValidTimelineMonth(month, state.items.map(item => item.year_month));
    clampNotice = resolved.clamped ? `Tháng ${month || 'được yêu cầu'} không có frame dữ liệu; đã chuyển về ${resolved.month}.` : '';
    return state.items.findIndex(item => item.year_month === resolved.month);
  }
  function selectMonth(month, { source = 'user' } = {}) {
    stop(); clearTimeout(scrubTimer); clearTimeout(thresholdTimer);
    dateRequests.next();
    renderMode('month');
    if (!state.items.length) { pendingMonth = month; return Promise.resolve(null); }
    pendingMonth = null;
    return chooseIndex(resolveMonth(month), false, source);
  }
  function selectScenario({ month, preset } = {}) {
    const thresholds = ADVISORY_PRESETS[preset];
    if (thresholds) {
      state.thresholds = { ...thresholds };
      $('simulationThresholdPreset').value = preset;
      $('simulationOpenBelow').value = thresholds.open_below_ec;
      $('simulationCloseAbove').value = thresholds.close_above_ec;
    }
    if (month) return selectMonth(month);
    stop(); clearTimeout(scrubTimer); clearTimeout(thresholdTimer);
    return requestFrame();
  }
  window.addEventListener('workspace:simulation-scenario', event => selectScenario(event.detail));
  async function tick(generation) {
    if (!state.playing || generation !== playbackGeneration || document.hidden) return;
    if (mode === 'day') {
      if (!dayItems.length) return stop();
      if (modelSetting('mapBasis') === 'delivery' && selectedDate>=maxDate) return stop();
      await chooseDay(dayItems[(dayItems.indexOf(selectedDate) + 1) % dayItems.length]);
    } else await chooseIndex((state.index + 1) % state.items.length);
    if (state.playing && generation === playbackGeneration) playbackTimer = setTimeout(() => tick(generation), 1500 / state.speed);
  }
  play.addEventListener('click', () => {
    if (state.playing) return stop();
    clampNotice = '';
    state.playing = true;
    play.textContent = 'Tạm dừng';
    play.setAttribute('aria-pressed', 'true');
    tick(++playbackGeneration);
  });
  $('simulationSpeed').addEventListener('change', event => { state.speed = Number(event.target.value); });
  slider.addEventListener('input', () => {
    stop(); clampNotice = '';
    if (mode !== 'day') { chooseIndex(Number(slider.value), true); return; }
    selectedDate = dayItems[Number(slider.value)] || selectedDate;
    $('simulationMonth').textContent = selectedDate;
  });
  slider.addEventListener('change', () => {
    stop(); clampNotice = '';
    if (mode === 'day') chooseDay(dayItems[Number(slider.value)] || selectedDate); else chooseIndex(Number(slider.value));
  });
  $('simulationMonthPicker').addEventListener('change', event => selectMonth(event.target.value));
  $('simulationRetry').addEventListener('click', () => mode === 'day' && datePicker.disabled ? loadDates() : state.items.length ? requestFrame() : load());
  function applyThresholds() {
    clearTimeout(thresholdTimer);
    stop();
    requestFrame();
  }
  $('simulationThresholdPreset').addEventListener('change', event => {
    const preset = ADVISORY_PRESETS[event.target.value];
    if (!preset) { $('simulationOpenBelow').focus(); return; }
    $('simulationOpenBelow').value = preset.open_below_ec;
    $('simulationCloseAbove').value = preset.close_above_ec;
    applyThresholds();
  });
  $('simulationThresholdForm').addEventListener('submit', event => { event.preventDefault(); clearTimeout(thresholdTimer); applyThresholds(); });
  for (const id of ['simulationOpenBelow', 'simulationCloseAbove']) $(id).addEventListener('input', () => {
    currentFrame = null;
    renderGateThresholds(null, null);
    $('simulationThresholdPreset').value = 'custom';
    stop();
    clearTimeout(scrubTimer);
    loader.cancel();
    renderSpatialSummary(null);
    emit('workspace:simulation-loading', { year_month: state.items[state.index]?.year_month, thresholds: null });
    status('Đang nhập ngưỡng kịch bản…');
    clearTimeout(thresholdTimer);
    thresholdTimer = setTimeout(applyThresholds, 500);
  });
  for (const input of document.querySelectorAll('input[name="simulationUnit"]')) input.addEventListener('change', () => {
    if (!input.checked) return;
    state.unit = input.value;
    syncConversionNote();
    const open = currentFrame?.thresholds?.open_below_ec_ms_m ?? state.thresholds?.open_below_ec;
    const close = currentFrame?.thresholds?.close_at_or_above_ec_ms_m ?? state.thresholds?.close_above_ec;
    renderGateThresholds(open, close);
    if (currentFrame) status(frameStatus(currentFrame)); else renderStatus();
    if (mode === 'day') renderDaySlider(); else renderBanner();
    emit('workspace:simulation-unit', { unit: state.unit });
  });
  window.addEventListener('workspace:viewchange', event => { if (event.detail.view !== 'observations') stop(); });
  document.addEventListener('visibilitychange', () => { if (document.hidden) stop(); });
  async function load() {
    currentFrame = null;
    stop();
    dateRequests.next();
    $('simulationModeDay').disabled = true;
    clearTimeout(scrubTimer); clearTimeout(thresholdTimer); loader.cancel();
    if (!pendingMonth && state.items.length) pendingMonth = state.items[state.index]?.year_month;
    state.items = [];
    loader.setAvailableMonths([]);
    $('simulationMonthPicker').replaceChildren();
    $('simulationMonthPicker').disabled = true;
    renderSpatialSummary(null);
    emit('workspace:simulation-loading', { year_month: pendingMonth, thresholds: null });
    host.dataset.loading = 'true';
    for (const id of ['simulationMonth', 'simulationTanChau', 'simulationMyThuan', 'simulationMyTho']) $(id).textContent = '—';
    $('simulationRegime').textContent = 'Đang tải đầu vào mô phỏng';
    $('simulationWeather').textContent = '';
    $('simulationJumps').replaceChildren();
    const req = initialRequests.next();
    play.disabled = slider.disabled = true;
    $('simulationRetry').hidden = true;
    status('Đang tải trục sông và dòng thời gian…');
    try {
      const [corridor, timeline] = await Promise.all([
        workspaceAPI('/simulation/corridor', req),
        workspaceAPI('/simulation/timeline', { ...req, timeoutMs: 60_000 }),
      ]);
      if (!req.isCurrent()) return;
      if (!Array.isArray(timeline.items) || !timeline.items.length || !Array.isArray(corridor.gates) || !corridor.corridor ||
          timeline.items.some((item, index) => !validMonth(item.year_month) || (index && item.year_month <= timeline.items[index - 1].year_month))) throw new Error('Chưa có dữ liệu không gian / thời gian hợp lệ.');
      state.items = timeline.items;
      loader.setAvailableMonths(state.items.map(item => item.year_month));
      state.index = pendingMonth ? resolveMonth(pendingMonth)
        : Math.max(0, state.items.findLastIndex(item => item.year_month <= forecastMonthFromToday(0)));
      pendingMonth = null;
      for (const item of state.items) {
        const option = node('option', item.year_month); option.value = item.year_month;
        $('simulationMonthPicker').append(option);
      }
      $('simulationMonthPicker').disabled = false;
      slider.max = state.items.length - 1;
      $('simulationStart').textContent = state.items[0].year_month;
      $('simulationEnd').textContent = state.items.at(-1).year_month;
      emit('workspace:simulation-corridor', corridor);
      $('simulationJumps').replaceChildren();
      const jumps = [['2016-03', 'Đỉnh mặn lịch sử 03/2016'], ['2022-10', 'Mùa lũ 10/2022'], ['2024-04', 'Mùa khô 04/2024'], [state.items.at(-1).year_month, `Cuối dòng thời gian ${state.items.at(-1).year_month.slice(5)}/${state.items.at(-1).year_month.slice(0, 4)}`]];
      for (const [month, label] of jumps) {
        const index = state.items.findIndex(item => item.year_month === month);
        const button = node('button', label);
        button.type = 'button';
        button.disabled = index < 0;
        button.addEventListener('click', () => { stop(); clampNotice = ''; chooseIndex(index); });
        $('simulationJumps').append(button);
      }
      forecastJumpButtons = [0, 1].map(offset => {
        const button = node('button');
        button.type = 'button';
        button.className = 'forecast-jump';
        button.addEventListener('click', () => {
          stop();
          const requested = forecastMonthFromToday(offset);
          selectMonth(requested);
        });
        $('simulationJumps').append(button);
        return [button, offset];
      });
      refreshForecastJumps();
      play.disabled = slider.disabled = false;
      $('simulationModeDay').disabled = false;
      renderBanner();
      renderMode(mode);
      if (mode === 'day') await loadDates();
      else await requestFrame();
    } catch (error) {
      if (!req.isCurrent()) return;
      host.dataset.loading = 'false';
      status(error.message, true);
      $('simulationRetry').hidden = false;
    }
  }
  return { load, stop, selectMonth, selectScenario };
}
