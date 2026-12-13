import { $, num, node, saveCSV, sourceAnchor } from "../shared/ui.js";
import { workspaceAPI as api } from "../shared/workspace-api.js";
import { createRequestGate } from "../api.js";
import { dateOnly, recentDateWindow, filterObservations } from "../research-utils.js";
import { drawSeries } from "../shared/time-series.js";
import { createResearchMap } from "./observations-map.js";
import { ecComparison, setECComparison, comparisonLines } from "../shared/ec-scenario.js";
import { loadThresholdPresets, populateThresholdPresets, presetReference } from "../shared/threshold-presets.js";
import { createTimelineScrubber, renderSpatialSummary } from "./timeline-scrubber.js";
import { formatWater } from "../shared/simulation-display.js";
import { isPresentationStation, sortStationsByCoverage } from './map-reading.js';
import { createRiverProfile } from './river-profile.js';
import { createObservationLoader } from '../shared/observation-contract.js';
import { validPrediction } from '../shared/forecast-contract.js';
import { getCurrentRole } from '../auth/auth-service.js';
import { ROLE_PUBLIC } from '../auth/auth-roles.js';
import { createForecastMapBridge, loadMultivariateForecastContext, forecastModelLabel,
  normalizeForecastContext, FORECAST_SPATIAL_DISCLAIMER } from '../shared/forecast-map-overlay.js';

export function createObservations({ onForecast } = {}) {
  const state = { collection: { features: [] }, catalogStations: [], selectedKey: null, showAllStations: false, summary: { sources: [] }, rows: [], shown: [], rowsStatus: 'idle', filterDirty: false };
  const loadRequests = createRequestGate();
  const stationLoader = createObservationLoader({
    onResult(result) {
      state.rows = result.items;
      state.rowsStatus = 'ready';
      state.filterDirty = false;
      renderObservations();
    },
    onError(error) { state.rowsStatus = 'error'; $('observationStatus').textContent = error.message; },
  });
  let hasFitted = false;
  const map = createResearchMap($("researchMap"), { onSelect: selectStation, onTileError: () => {
    $("tileError").hidden = false;
  } });
  window.addEventListener('workspace:catalog-stations-ready', event => {
    state.catalogStations = event.detail?.stations || [];
    renderStations();
  });
  window.addEventListener('workspace:active-station-changed', event => {
    state.selectedKey = event.detail?.station_id || null;
    if (state.selectedKey) {
      state.site = null;
      map.select(null);
    }
    renderStations();
  });
  window.addEventListener('workspace:station-scope-changed', event => {
    state.showAllStations = Boolean(event.detail?.showAll);
    renderStations();
  });
  map.setGateVisible(false);
  map.setMappedGateVisible(true);
  const timeline = createTimelineScrubber();
  const profile = createRiverProfile($('simulationRiverProfile'));
  let activeForecast = null, baselineMonth = null;
  const overlayRequests = createRequestGate();
  const rasterRequests = createRequestGate();
  const rasterToggle = $('simulationRasterToggle'), rasterStatus = $('simulationRasterStatus');
  let rasterMonth = null;
  async function refreshRaster() {
    const req = rasterRequests.next();
    const visible = rasterToggle.getAttribute('aria-pressed') === 'true';
    map.setRasterPoints([]);
    rasterStatus.hidden = !visible;
    if (!visible) return;
    if (!/^(2020|2024)-\d\d$/.test(rasterMonth || '')) {
      rasterStatus.textContent = 'Chọn tháng năm 2020 hoặc 2024 để xem ước tính Zenodo.';
      return;
    }
    rasterStatus.textContent = 'Đang tải điểm ước tính Zenodo…';
    try {
      const { items } = await api(`/simulation/raster-points?${new URLSearchParams({ year_month: rasterMonth })}`, req);
      if (!req.isCurrent()) return;
      map.setRasterPoints(items);
      rasterStatus.textContent = items.length ? `${items.length} điểm tím · Độ mặn mô hình hóa Zenodo ${rasterMonth}. Chọn điểm để xem PSU và EC quy đổi.` : 'Raster Zenodo chưa có giá trị tại các tọa độ trạm của tháng này.';
    } catch (error) {
      if (req.isCurrent()) rasterStatus.textContent = error.message;
    }
  }
  rasterToggle.addEventListener('click', () => {
    rasterToggle.setAttribute('aria-pressed', String(rasterToggle.getAttribute('aria-pressed') !== 'true'));
    refreshRaster();
  });
  const bridge = createForecastMapBridge({
    onFrame(frame) {
      window.dispatchEvent(new CustomEvent('workspace:display-simulation-frame', { detail: frame }));
      if (frame) { profile.setFrame(frame); polishProfile(); } else profile.clear();
      renderSpatialSummary(frame?.overlayMetadata ? null : frame);
    },
    onContext(context) {
      activeForecast = context;
      renderForecastBanner();
      if (context) $('mapForecastStatus').hidden = true;
    },
    onError: showOverlayError,
  });
  // Keep the shared profile's keyboard-accessible SVG dots, without its legacy chip matrix.
  function polishProfile() {
    const host = $('simulationRiverProfile');
    if (!host.querySelector('.river-profile-line')) return;     // the day profile keeps its own heading
    host.querySelector('.river-profile-gates')?.remove();
    host.querySelector('.river-profile-header')?.remove();
    const points = (host.querySelector('.river-profile-line')?.getAttribute('points') || '')
      .trim().split(/\s+/).filter(Boolean).map(point => point.split(',').map(Number));
    for (const dot of host.querySelectorAll('.river-profile-tick')) {
      const x = Number(dot.getAttribute('cx'));
      const right = points.findIndex(point => point[0] >= x);
      if (right < 0) continue;
      const a = points[Math.max(0, right - 1)], b = points[right];
      const fraction = (x - a[0]) / (b[0] - a[0] || 1);
      dot.setAttribute('cy', String(a[1] + (b[1] - a[1]) * fraction));
      dot.setAttribute('r', '3');
    }
  }
  function renderForecastBanner() {
    $('mapForecastBanner').hidden = !activeForecast;
    if (!activeForecast) return;
    const ec = value => Number.isFinite(value) ? value.toLocaleString('vi-VN', { maximumFractionDigits: 6 }) : 'khuyết mẫu';
    $('mapForecastValue').textContent = `${forecastModelLabel(activeForecast.sourceModel)} · Tân Châu ${ec(activeForecast.tanchauEc)} → Mỹ Thuận ${ec(activeForecast.mythuanEc)} → Mỹ Tho ${ec(activeForecast.mythoEc)} mS/m`;
    const upstreamBasis = activeForecast.interpolationMode === 'TWO_STATION_FALLBACK_MISSING_MYTHUAN'
      ? 'Nội suy 2 trạm: khuyết mẫu lịch sử Mỹ Thuận' : 'Nội suy 3 trạm, 2 chặng dọc sông';
    $('mapForecastContext').textContent = `Dự báo ${activeForecast.targetMonth} · nền ${baselineMonth || '—'} · ${upstreamBasis} · P90 Mỹ Tho ${num(activeForecast.p90Threshold)} mS/m${activeForecast.isHighVigilance ? ' · Cảnh giác cao' : ''}`;
    $('mapForecastDisclaimer').textContent = `${FORECAST_SPATIAL_DISCLAIMER}. Bản đồ biểu thị mức cảnh báo theo EC; cống của Timeline tạm ẩn khi xem kịch bản dự báo.`;
  }
  function showOverlayError(error) {
    $('mapForecastStatus').hidden = false;
    $('mapForecastStatus').textContent = error.message;
  }
  async function applyOverlay(context, req, prediction = null) {
    // Validate before selecting any month; the RF archive supplies one station only.
    normalizeForecastContext(context);
    await timeline.selectMonth(context.targetMonth, { source: 'forecast' });
    if (!req.isCurrent()) return;
    const frame = bridge.apply(context);
    if (prediction) map.setForecast(prediction);
    if (!frame && !bridge.getBaseFrame()) {
      showOverlayError(new Error('Đang chờ frame Timeline hợp lệ để áp dụng kịch bản dự báo.'));
    }
    requestAnimationFrame(() => { map.refresh(); map.fit(); });
  }
  window.addEventListener('workspace:show-forecast-map', async event => {
    clearForecastBanner();
    const req = overlayRequests.next();
    location.hash = 'observations';
    showOverlayError(new Error('Đang lấy dự báo EC tại ba trạm cho cùng kịch bản…'));
    try {
      const prediction = event.detail;
      if (!validPrediction(prediction)) throw new Error('Dự báo đa biến không hợp lệ.');
      const context = await loadMultivariateForecastContext(prediction, api, req);
      if (req.isCurrent()) await applyOverlay(context, req, prediction);
    } catch (error) { if (req.isCurrent() && error.name !== 'AbortError') showOverlayError(error); }
  });
  window.addEventListener('workspace:apply-forecast-overlay', async event => {
    clearForecastBanner();
    const req = overlayRequests.next();
    location.hash = 'observations';
    try {
      const original = event.detail;
      // RF_compact supplies My Tho only; obtain the other two station models
      // for this target month rather than borrowing a clamped timeline month.
      const missing = await Promise.all(['TanChau', 'MyThuan'].map(station => api('/multivariate/predict', {
        ...req, method: 'POST', body: { station, target_month: original.targetMonth, input_mode: 'ARCHIVE' }, timeoutMs: 120_000,
      })));
      if (missing.some((item, index) => !validPrediction(item, { station: ['TanChau', 'MyThuan'][index],
        site_code: ['MRC_VN_019803', 'MRC_VN_019804'][index], target_month: original.targetMonth, input_mode: 'ARCHIVE' }))) throw new Error('Dự báo bổ sung không khớp ba trạm.');
      if (req.isCurrent()) await applyOverlay({ ...original, tanchauEc: missing[0].predicted_ec_mS_m,
        mythuanEc: missing[1].predicted_ec_mS_m, tanchauBasis: 'MODEL_PREDICTION', mythuanBasis: 'MULTIVARIATE_RF_5' }, req);
    }
    catch (error) { if (req.isCurrent() && error.name !== 'AbortError') showOverlayError(error); }
  });
  function clearForecastBanner() {
    overlayRequests.next(); bridge.clear(); map.setForecast(null); $('mapForecastStatus').hidden = true;
  }
  window.addEventListener('workspace:simulation-selection', event => {
    if (event.detail?.source === 'forecast') return;
    clearForecastBanner(); map.setForecast(null); $('mapForecastStatus').hidden = true;
  });
  window.addEventListener('workspace:multivariate-prediction', clearForecastBanner);
  window.addEventListener('workspace:multivariate-clear', clearForecastBanner);
  window.addEventListener('workspace:restore-timeline', clearForecastBanner);
  $('mapForecastDismiss').addEventListener('click', clearForecastBanner);
  let profileHasFitted = false;
  window.addEventListener('workspace:simulation-frame', event => {
    baselineMonth = event.detail.year_month;
    rasterMonth = event.detail.observation_date ? null : baselineMonth;
    refreshRaster();
    bridge.setBaseFrame(event.detail);
    if (!profileHasFitted && !$('observations').hidden) requestAnimationFrame(() => {
      map.refresh();
      map.fit();
      profileHasFitted = true;
    });
  });
  window.addEventListener('workspace:simulation-loading', () => {
    baselineMonth = null; bridge.setBaseFrame(null);
    rasterMonth = null; refreshRaster();
  });
  window.addEventListener('workspace:simulation-unit', event => { profile.setUnit(event.detail.unit); polishProfile(); });
  const dockSize = new ResizeObserver(() => {
    const scene = $('researchMap').parentElement;
    scene.style.setProperty('--timeline-height', `${Math.ceil($('simulationTimeline').getBoundingClientRect().height)}px`);
  });
  dockSize.observe($('simulationTimeline'));
  window.addEventListener('workspace:simulation-profile-toggle', () => {
    requestAnimationFrame(() => { map.refresh(); });
  });
  $('toggleStationList').addEventListener('click', () => {
    const show = $('stationPanel').hidden;
    $('stationPanel').hidden = !show;
    $('mapLayout').classList.toggle('stations-open', show);
    $('mapLayout').classList.toggle('stations-collapsed', !show);
    $('toggleStationList').setAttribute('aria-expanded', String(show));
    $('toggleStationList').textContent = show ? 'Ẩn danh sách trạm' : 'Hiện danh sách trạm';
    requestAnimationFrame(() => { map.refresh(); map.fit(); });
  });
  function showThresholds(show) {
    $('simulationThresholdPopover').hidden = !show;
    $('simulationThresholdToggle').setAttribute('aria-expanded', String(show));
    if (show) $('simulationOpenBelow').focus();
  }
  function showLegend(show) {
    $('mapLegendPopover').hidden = !show;
    $('mapLegendToggle').setAttribute('aria-expanded', String(show));
  }
  function showWarningKey(show) {
    $('mapWarningContent').hidden = !show;
    $('mapWarningToggle').setAttribute('aria-expanded', String(show));
  }
  $('mapWarningToggle').addEventListener('click', () => showWarningKey($('mapWarningContent').hidden));
  $('mapLegendToggle').addEventListener('click', () => showLegend($('mapLegendPopover').hidden));
  $('simulationThresholdToggle').addEventListener('click', () => showThresholds($('simulationThresholdPopover').hidden));
  $('simulationThresholdPreset').addEventListener('change', event => {
    if (event.target.value === 'custom') showThresholds(true);
  });
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !$('simulationThresholdPopover').hidden) {
      showThresholds(false);
      $('simulationThresholdToggle').focus();
    }
    if (event.key === 'Escape' && !$('mapLegendPopover').hidden) {
      showLegend(false); $('mapLegendToggle').focus();
    }
    if (event.key === 'Escape' && !$('mapWarningContent').hidden) {
      showWarningKey(false); $('mapWarningToggle').focus();
    }
  });
  document.addEventListener('click', event => {
    if (!event.target.closest('.simulation-hud')) showThresholds(false);
    if (!event.target.closest('.map-legend-control')) showLegend(false);
  });
  for (const [id, apply] of [
    ['simulationRiverToggle', value => map.setRiverParticles(value)],
    ['simulationWindToggle', value => map.setWindVisible(value)],
  ]) $(id).addEventListener('click', () => {
    const enabled = $(id).getAttribute('aria-pressed') !== 'true';
    $(id).setAttribute('aria-pressed', String(enabled));
    apply(enabled);
  });
  const motionPreference = globalThis.matchMedia?.('(prefers-reduced-motion: reduce)');
  const motionToggle = $('simulationMotionToggle');
  let motionChoiceMade = false;
  function showMotionState(enabled) {
    motionToggle.setAttribute('aria-pressed', String(enabled));
    motionToggle.textContent = enabled ? 'Tạm dừng hoạt ảnh' : 'Bật hoạt ảnh';
    motionToggle.title = enabled ? 'Dừng vệt chuyển động và xem ký hiệu hướng tĩnh.' : 'Phát vệt chuyển động trên sông và lớp gió theo ý bạn.';
  }
  showMotionState(!motionPreference?.matches);
  motionPreference?.addEventListener?.('change', () => {
    if (!motionChoiceMade) showMotionState(!motionPreference.matches);
  });
  motionToggle.addEventListener('click', () => {
    motionChoiceMade = true;
    const enabled = motionToggle.getAttribute('aria-pressed') !== 'true';
    showMotionState(enabled);
    map.setMotionEnabled(enabled);
  });
  timeline.load();
  const mapPanelEl = document.querySelector('.windy-map-panel');
  if (mapPanelEl) mapPanelEl.dataset.baseTheme = 'light';
  const themeButtons = [...$('mapBaseTheme').querySelectorAll('button[data-theme]')];
  for (const btn of themeButtons) {
    btn.addEventListener('click', () => {
      const theme = btn.dataset.theme;
      themeButtons.forEach(b => b.setAttribute('aria-pressed', String(b === btn)));
      map.setBaseTheme(theme);
      if (mapPanelEl) mapPanelEl.dataset.baseTheme = theme;
    });
  }
  $('stationDetails').addEventListener('toggle', () => {
    if ($('stationDetails').open && state.site && !state.filterDirty) renderObservations();
  });
  function renderSiteValue() {
    const ec = state.site?.latest_ec_mS_m;
    $('siteEC').textContent = Number.isFinite(ec) ? num(ec) : '—';
    $('siteECUnit').textContent = 'mS/m · mẫu nguồn mới nhất của điểm';
  }
  function refreshMap() {
    if ($("observations").hidden) return;
    requestAnimationFrame(() => {
      map.refresh();
      if (!hasFitted && state.collection.features.length) {
        map.fit();
        hasFitted = true;
      }
    });
  }
  window.addEventListener("workspace:viewchange", (event) => {
    if (event.detail.view === "observations") refreshMap();
  });
  function clearObservations() {
    state.rows = [];
    state.rowsStatus = 'idle';
    state.filterDirty = false;
    state.shown = [];
    $("observationChart").replaceChildren();
    $("observationRows").replaceChildren();
    $("downloadRows").disabled = true;
  }

  function showError(message) {
    stationLoader.cancel(); loadRequests.next();
    clearForecastBanner(); map.setForecast(null); $('mapForecastStatus').hidden = true;
    state.site = null;
    hasFitted = false;
    state.collection = { type: "FeatureCollection", features: [] };
    clearObservations();
    map.setStations(state.collection);
    $("stationList").replaceChildren(node("p", message, "subtle"));
    $("observationStatus").textContent = message;
    $("siteTitle").textContent = "Chưa có điểm đo";
    $("siteEC").textContent = "—";
    $('siteECUnit').textContent = 'mS/m · mẫu nguồn mới nhất của điểm';
    $('stationComparisonStatus').textContent = '';
    $("siteProvider").textContent = "QUAN TRẮC";
    $("siteRole").textContent = "";
    $("siteWarning").textContent = "";
    $("openStationForecast").hidden = true;
    $("stationForecastNote").textContent = "";
    $("mapCount").textContent = "Lớp MRC và RIA2: 0 điểm";
    $("retryObservations").disabled = true;
    $("dateFrom").value = "";
    $("dateTo").value = "";
  }

  const fold = value => String(value || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();

  function renderStations() {
    const search = fold($("stationSearch").value);
    $("stationList").replaceChildren();
    const matches = state.catalogStations.filter(s => fold(`${s.name} ${s.station_id} ${s.branch || ''}`).includes(search));
    const ready = sortStationsByCoverage(matches.filter(isPresentationStation));
    const extra = sortStationsByCoverage(matches.filter(s => !isPresentationStation(s)));
    const appendCatalogGroup = (heading, list) => {
      if (!list.length) return;
      $("stationList").append(node("p", heading, "subtle station-list-heading"));
      for (const s of list) {
        const active = state.selectedKey === s.station_id;
        const button = node("button", undefined, "station-button" + (active ? " selected" : ""));
        button.type = "button";
        button.setAttribute("aria-pressed", String(active));
        const tags = [s.has_rf ? 'RF' : null, s.has_intraday_2h ? 'Sóng 2h' : null].filter(Boolean).join(' · ');
        const meta = `${s.branch || 'Sông Tiền'} · ${s.days || 0} ngày${s.chainage_km != null ? ` · km ${num(s.chainage_km)}` : ''}${tags ? ` · ${tags}` : ''}${s.location ? '' : ' · chưa có tọa độ'}`;
        button.append(node("strong", s.name), node("small", meta));
        button.addEventListener("click", () => map.readStationById?.(s.station_id, true));
        $("stationList").append(button);
      }
    };
    appendCatalogGroup(`Trạm đủ dữ liệu (${ready.length})`, ready);
    if (state.showAllStations) {
      appendCatalogGroup(`Trạm ít dữ liệu & điểm bổ sung (${extra.length})`, extra);
      const baseMatches = state.collection.features.filter(f2 => fold(`${f2.properties.site_name} ${f2.properties.site_code} ${f2.properties.provider || ''}`).includes(search));
      if (baseMatches.length) {
        $("stationList").append(node("p", "Điểm lưu trữ lịch sử EC (MRC / RIA2)", "subtle station-list-heading"));
        for (const f of baseMatches) {
          const p = f.properties, active = state.selectedKey === p.site_code;
          const button = node("button", undefined, "station-button" + (active ? " selected" : ""));
          button.type = "button";
          button.setAttribute("aria-pressed", String(active));
          button.append(node("strong", p.site_name), node("small", `${p.provider} · ${p.observation_count} mẫu · ${dateOnly(p.last_observed_date)}`), node('span', formatWater(p.latest_ec_mS_m), 'station-water-value'));
          button.addEventListener("click", () => selectStation(p.site_code, { userAction: true }));
          $("stationList").append(button);
        }
      }
    }
    if (!$("stationList").children.length) {
      $("stationList").append(node("p", "Không có điểm đo phù hợp.", "subtle"));
    }
  }

  async function selectStation(code, { userAction = true } = {}) {
    if (userAction && map.readStationById?.(code, true)) return;
    const site = state.collection.features.find((f) => f.properties.site_code === code)?.properties;
    clearForecastBanner(); map.setForecast(null); $('mapForecastStatus').hidden = true;
    if (!site) { stationLoader.cancel(); clearObservations(); return; }
    if (userAction) {
      map.closeReadingCard?.();
      map.focusSite?.(code);
      const details = $('stationDetails');
      if (details) details.open = true;
    }
    sessionStorage.setItem("workspace.station", code);
    state.site = site;
    state.selectedKey = code;
    clearObservations();
    state.rowsStatus = 'loading';
    $("retryObservations").disabled = false;
    renderStations();
    map.select(code);
    $("siteTitle").textContent = site.site_name;
    $("siteProvider").textContent = `${site.provider} / ${site.site_code}`;
    $("siteRole").textContent = site.study_role || "Quan trắc EC có nguồn tại điểm đo";
    renderSiteValue();
    const hasExperiment = Boolean(site.model_station) || state.summary.experiments?.some(ex => ex.site_code === code);
    $("openStationForecast").hidden = !hasExperiment || getCurrentRole() === ROLE_PUBLIC;
    $("stationForecastNote").textContent = hasExperiment
      ? "Chạy mô hình đa biến từ khí tượng có nguồn tại cùng trạm; xem dự báo EC tháng và đầu vào."
      : "Điểm này chưa có thí nghiệm kiểm chứng EC tháng; chỉ hiển thị quan trắc có nguồn.";
    $("siteWarning").textContent = site.site_code.startsWith("RIA2_") ? `Có ${site.observation_count} mẫu, chỉ ghi ngày đo, không có giờ. CRS chưa xác nhận; chưa đủ chuỗi để kiểm chứng dự báo mẫu EC tháng kế tiếp. ${site.site_code === "RIA2_DT_05" ? "Nhãn địa danh Vĩnh Thới trong bản tin cần đối chiếu." : ""}` : `Giữ nguyên cờ chất lượng từng dòng từ nguồn. Dữ liệu gần nhất: ${site.last_observed_date ? dateOnly(site.last_observed_date) : "chưa có"}. Mốc thời gian nguồn chưa xác nhận giờ lấy mẫu thực tế; số liệu lịch sử dùng để tra cứu và kiểm chứng.`;
    renderStationComparison();
    if (site.first_observed_date && site.last_observed_date) {
      [$("dateFrom").value, $("dateTo").value] = recentDateWindow(site);
    } else {
      $("dateFrom").value = "";
      $("dateTo").value = "";
    }
    $("observationStatus").textContent = "Đang tải số đo…";
    $("observationChart").replaceChildren();
    $("observationRows").replaceChildren();
    $("downloadRows").disabled = true;
    await stationLoader.load(code);
  }

  function renderObservations() {
    if (!state.site || state.rowsStatus !== 'ready' || state.filterDirty) return;
    try {
      state.shown = filterObservations(state.rows, $("dateFrom").value, $("dateTo").value);
    } catch (error) {
      state.shown = [];
      $("downloadRows").disabled = true;
      $("observationChart").replaceChildren();
      $("observationRows").replaceChildren();
      $("observationStatus").textContent = error.message;
      return;
    }
    const gap = state.site.max_gap_days;
    const estimated = state.shown.filter(row => row.observed_or_estimated === 'E').length;
    $("observationStatus").textContent = `${state.shown.length}/${state.rows.length} mẫu nguồn${estimated ? ` · ${estimated} ước tính (E)` : ''} · ${state.site.sampling_label || "Mẫu có nguồn"}${Number.isFinite(gap) ? ` · Khoảng trống dài nhất: ${gap} ngày.` : "."}`;
    $("downloadRows").disabled = !state.shown.length;
    drawSeries($("observationChart"), [
      { label: "EC mẫu nguồn quan trắc", color: "#087f78", points: state.shown.filter(r => r.observed_or_estimated !== 'E').map(r => ({ date: r.observed_date, value: r.ec_mS_m })) },
      { label: "EC ước tính (E)", color: "#b57428", points: state.shown.filter(r => r.observed_or_estimated === 'E').map(r => ({ date: r.observed_date, value: r.ec_mS_m })) },
    ], { title: `EC ${state.site.site_name}; từng điểm là một mẫu có nguồn, ước tính (E) được ghi riêng.`, referenceLines: comparisonLines() });
    $("observationRows").replaceChildren();
    for (const r of state.shown) {
      const row = node("tr"), source = state.summary.sources.find((s) => s.source_id === r.source_id), cell = node("td");
      cell.append(sourceAnchor(source, r.source_id), node("small", r.source_locator));
      row.append(node("td", r.time_precision === 'SOURCE_TIMESTAMP' && r.observed_at ? new Date(r.observed_at).toLocaleString('vi-VN', { timeZone: 'Asia/Ho_Chi_Minh' }) + ' (UTC+7)' : dateOnly(r.observed_date)), node("td", num(r.ec_mS_m)), cell);
      $("observationRows").append(row);
    }
  }

  function exportRows() {
    if (!state.site || !state.shown.length) return;
    const keys = ["site_code", "observed_date", "observed_at", "time_precision", "ec_mS_m", "unit", "quality_flag", "observed_or_estimated", "dataset_code", "source_id", "source_locator", "source_sha256"];
    saveCSV(state.site.site_code + "_observations.csv", state.shown, keys);
  }
  $("stationSearch").addEventListener("input", renderStations);
  $("dateFilter").addEventListener("submit", (e) => {
    e.preventDefault();
    state.filterDirty = false;
    if (state.site) renderObservations();
  });
  for (const id of ['dateFrom', 'dateTo']) $(id).addEventListener('input', () => {
    state.filterDirty = true; state.shown = [];
    $('observationChart').replaceChildren(); $('observationRows').replaceChildren(); $('downloadRows').disabled = true;
    $('observationStatus').textContent = 'Khoảng ngày đã đổi. Áp dụng bộ lọc để xem và xuất số đo.';
  });
  $("allDates").addEventListener("click", () => {
    if (!state.site) return;
    $("dateFrom").value = state.site.first_observed_date;
    $("dateTo").value = state.site.last_observed_date;
    state.filterDirty = false;
    renderObservations();
  });
  $("downloadRows").addEventListener("click", exportRows);
  $("openStationForecast").addEventListener("click", () => {
    if (!state.site || getCurrentRole() === ROLE_PUBLIC) return;
    onForecast?.(state.site.site_code);
    location.hash = "forecasts";
  });
  $("showUnconfirmed").addEventListener("change", () => {
    const count = map.setUnconfirmed($("showUnconfirmed").checked);
    $("mapCount").textContent = `Lớp MRC và RIA2: ${count}/${state.collection.features.length} điểm`;
    $("coordinateNotice").textContent = $("showUnconfirmed").checked
      ? "Một số điểm đo bổ sung có viền đứt sử dụng tọa độ ước lượng gần đúng chỉ để tham khảo vị trí trên bản đồ."
      : "Đang ẩn các điểm đo bổ sung có tọa độ ước lượng gần đúng.";
  });
  $("showBoundaries").addEventListener("change", () => map.setBoundaryVisible($("showBoundaries").checked));
  function renderStationComparison() {
    const scenario = ecComparison(), value = state.site?.latest_ec_mS_m;
    $("stationComparisonStatus").textContent = scenario && Number.isFinite(value)
      ? `Mẫu ${dateOnly(state.site.last_observed_date)}: ${num(value)} mS/m ${value >= scenario.threshold ? "đạt / vượt" : "thấp hơn"} ngưỡng tự nhập ${num(scenario.threshold)} mS/m. Cơ sở nhiệt độ và mức phù hợp của ngưỡng cần đối chiếu riêng.`
      : "";
  }
  function refreshComparison() {
    const value = ecComparison();
    $("ecComparisonValue").value = value?.threshold ?? "";
    $("ecComparisonPurpose").value = value?.purpose ?? "";
    $("ecComparisonReference").value = value?.reference ?? "";
    $("ecComparisonStatus").textContent = value ? `${value.purpose} · ${num(value.threshold)} mS/m · ${value.reference}. Đây là đối chiếu kịch bản; chưa xác lập mức an toàn cho cây trồng hay cấp nước.` : "Chưa áp dụng ngưỡng. Điền giá trị và nguồn để đối chiếu.";
    $("mapComparisonLegend").textContent = value
      ? `Đang áp dụng ngưỡng đối chiếu ${num(value.threshold)} mS/m: trạm màu đỏ là đạt hoặc vượt ngưỡng, màu xanh là thấp hơn ngưỡng.`
      : "Có thể mở mục Đối chiếu ngưỡng ở bên dưới để tự nhập mức độ mặn cần cảnh báo riêng.";
    map.refreshComparison();
    renderStationComparison();
    if (state.site && !state.filterDirty) renderObservations();
  }
  let comparisonPresets = [];
  if ($("ecComparisonPreset")) loadThresholdPresets().then(items => {
    comparisonPresets = items;
    populateThresholdPresets($("ecComparisonPreset"), items, "comparison");
    if ($("ecPresetStatus")) $("ecPresetStatus").textContent = items.length ? "Mẫu đối chiếu tham khảo từ danh mục; chưa xác lập mức an toàn hay quy chuẩn áp dụng." : "Chưa có mẫu ngưỡng trong danh mục. Có thể tự nhập ngưỡng đối chiếu.";
  }).catch(error => {
    ($("ecPresetStatus") || $("ecComparisonStatus")).textContent = `Chưa tải được mẫu ngưỡng: ${error.message} Vẫn có thể tự nhập ngưỡng đối chiếu.`;
  });
  $("ecComparisonPreset")?.addEventListener("change", event => {
    const preset = comparisonPresets.find(item => item.preset_code === event.target.value);
    if (!preset) return;
    $("ecComparisonValue").value = preset.threshold_ms_m;
    $("ecComparisonPurpose").value = preset.usage_purpose || preset.preset_code;
    $("ecComparisonReference").value = presetReference(preset);
    if ($("ecPresetStatus")) $("ecPresetStatus").textContent = presetReference(preset);
    try {
      setECComparison({ threshold: preset.threshold_ms_m, purpose: preset.usage_purpose || preset.preset_code, reference: presetReference(preset) });
    } catch (error) { $("ecComparisonStatus").textContent = error.message; }
  });
  for (const id of ["ecComparisonValue", "ecComparisonPurpose", "ecComparisonReference"]) $(id).addEventListener("input", () => {
    if ($("ecComparisonPreset")) $("ecComparisonPreset").value = "";
  });
  $("ecComparisonForm").addEventListener("submit", (event) => {
    event.preventDefault();
    try { setECComparison({ threshold: Number($("ecComparisonValue").value), purpose: $("ecComparisonPurpose").value.trim(), reference: $("ecComparisonReference").value.trim() }); }
    catch (error) { $("ecComparisonStatus").textContent = error.message; }
  });
  $("clearECComparison").addEventListener("click", () => {
    if ($("ecComparisonPreset")) $("ecComparisonPreset").value = "";
    setECComparison(null);
  });
  window.addEventListener("workspace:ec-comparison", refreshComparison);
  refreshComparison();
  $("showBase").addEventListener("change", () => {
    map.setBase($("showBase").checked);
    $("tileError").hidden = true;
  });
  $("fitMap").addEventListener("click", () => map.fit());
  $("retryObservations").addEventListener("click", () => selectStation(state.site?.site_code));
  async function load(summary, collection) {
    const req = loadRequests.next();
    state.summary = summary;
    state.collection = collection;
    if (!collection.features.length) {
      showError("Chưa có điểm quan trắc trong bộ dữ liệu.");
      return;
    }
    map.setUnconfirmed($("showUnconfirmed").checked);
    $("mapCount").textContent = `Lớp MRC và RIA2: ${map.setStations(collection)}/${collection.features.length} điểm`;
    refreshMap();
    state.site = null;
    state.selectedKey = null;
    clearObservations();
    renderStations();
    if (!req.isCurrent()) return;
    api("/boundaries", req).then((data) => {
      if (!req.isCurrent()) return;
      map.setBoundaries(data);
      refreshMap();
    }).catch(() => {
      if (!req.isCurrent()) return;
      $("coordinateNotice").textContent = "Chưa tải được lớp ranh giới hành chính.";
    });
  }

  return { map, load, showError, selectStation };
}
