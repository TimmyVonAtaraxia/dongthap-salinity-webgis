import "./workspace.css";
import "../styles/simulation.css";
import "../styles/hydro.css";
import "./refresh.css";
import "./shell.css";
import "../styles/tien-analysis.css";
import "../styles/data-explorer.css";
import { $ } from "../shared/ui.js";
import { workspaceAPI as api } from "../shared/workspace-api.js";
import { createRequestGate } from "../api.js";
import { createForecasts } from "../features/forecasts.js";
import { createDailyForecast } from "../features/daily-forecast.js";
import { createWeatherEstimates } from "../features/weather-estimates.js";
import { createGateDossiers } from "../features/gate-dossiers.js";
import { createGateSubmissions } from "../features/gate-submissions.js";
import { renderOverview, renderOverviewStations, bindDatabaseCheck, loadDataFreshness } from "../features/overview.js";
import { showIntake } from "../intake.js";
import { bindNavigation } from "./navigation.js";
import { createDatabaseHistory } from "../features/database-history.js";
import { createFieldMeasurements, createPublicApprovedFieldMeasurements } from "../features/field-measurements.js";
import { createMeteoEtlPanel } from "../features/meteo-etl-panel.js";
import { createLoginPanel } from '../auth/login-panel.js';
import { getCurrentRole, restoreSessionFromStorage } from '../auth/auth-service.js';
import { roleCanViewSection, ROLE_PUBLIC } from '../auth/auth-roles.js';
import { applyRoleVisibility } from '../auth/role-visibility.js';
import { setStorageMode } from "../shared/capabilities.js";
import { initGateSteps, initObservationsShell, initSidebar, initSubtabs } from "./shell.js";
import { renderResearchForecast, renderResearchOverview, renderSourceCatalog, resetResearchPublic } from "../features/research-public.js";
import { createTienAnalysis } from "../features/tien-analysis.js";
import { createDataExplorer } from "../features/data-explorer.js";

createLoginPanel($("authHost"));
applyRoleVisibility(ROLE_PUBLIC);
bindDatabaseCheck();
const forecasts = createForecasts();
const dailyForecast = createDailyForecast();
let hydro = null;
function ensureHydro() {
  if (hydro) { hydro.resize(); return Promise.resolve(); }
  return import('../features/hydro/hydro-workspace.js').then(({ createHydroWorkspace }) => { hydro = createHydroWorkspace($('hydroExplorerHost')); });
}
let multivariate = null;
let multivariatePromise = null;
function ensureMultivariate() {
  if (!multivariatePromise) multivariatePromise = import("../features/multivariate-forecast.js").then(({ createMultivariateForecast }) => {
    multivariate = createMultivariateForecast();
    if (getCurrentRole() !== ROLE_PUBLIC) return Promise.resolve(multivariate.load()).then(() => multivariate);
    return multivariate;
  }).catch(error => { multivariatePromise = null; throw error; });
  return multivariatePromise;
}
let pendingApprovedFieldMeasurements = null;
let latestSimulationFrame = null;
window.addEventListener("workspace:approved-field-measurements", event => {
  pendingApprovedFieldMeasurements = Array.isArray(event.detail) ? event.detail : [];
});
window.addEventListener("workspace:simulation-frame", event => {
  latestSimulationFrame = event.detail || null;
});
const approvedFieldMeasurements = createPublicApprovedFieldMeasurements($("publicApprovedFieldMeasurementsHost"));
let fieldMeasurements = createFieldMeasurements($("fieldMeasurementsHost"), ROLE_PUBLIC, {
  reloadApproved: () => approvedFieldMeasurements.reload(),
});
let meteoEtl = createMeteoEtlPanel($("meteoEtlHost"), { role: getCurrentRole });
let tienAnalysis = createTienAnalysis($("tienAnalysisHost"));
let dataExplorer = createDataExplorer($("dataExplorerHost"));
let observations = null;
let observationsPromise = null;
let stationPayload = null;
let currentPrediction = null;
let pendingGates = null;
let pendingCandidates = null;
function ensureObservations() {
  if (!observationsPromise) observationsPromise = import("../features/observations.js").then(async ({ createObservations }) => {
    observations = createObservations({ onForecast: async (code) => {
      if (getCurrentRole() === ROLE_PUBLIC) return;
      forecasts.selectStation(code);
      try {
        await (await ensureMultivariate()).selectStation(code);
      } catch (error) {
        forecasts.showError(error.message);
      }
    } });
    if (pendingGates) observations.map.setGates(...pendingGates);
    if (pendingCandidates) observations.map.setCandidates(...pendingCandidates);
    if (pendingApprovedFieldMeasurements) observations.map.setApprovedFieldMeasurements(pendingApprovedFieldMeasurements);
    if (stationPayload) await observations.load(...stationPayload);
    if (currentPrediction) showMapForecast(currentPrediction);
    return observations;
  }).catch(error => { observationsPromise = null; throw error; });
  return observationsPromise;
}
window.addEventListener("workspace:select-station", event => {
  if (event.detail?.site_code) ensureObservations()
    .then(feature => feature.selectStation(event.detail.site_code))
    .catch(error => { $('loadError').textContent = error.message; $('loadError').hidden = false; });
});
window.addEventListener("workspace:open-data-explorer", event => {
  location.hash = '#data-explorer';
  if (event.detail?.station_id) dataExplorer.focusStation(event.detail.station_id);
  else dataExplorer.load();
});
window.addEventListener("workspace:multivariate-catalog", event => {
  $("statExperiments").textContent = event.detail.stations.length;
});
function showMapForecast(prediction) {
  currentPrediction = prediction;
  if (!observations?.map.setForecast(prediction)) {
    $("mapForecastStatus").hidden = true;
    return;
  }
  $("mapForecastStatus").hidden = false;
  $("mapForecastStatus").textContent = `Vòng xanh dương: EC dự báo đa biến ${prediction.target_month} tại ${prediction.station}; các điểm quan trắc vẫn giữ giá trị và thời điểm đo riêng.`;
}
window.addEventListener("workspace:multivariate-prediction", event => {
  showMapForecast(event.detail);
});
window.addEventListener("workspace:multivariate-clear", () => {
  currentPrediction = null;
  observations?.map.setForecast(null);
  $("mapForecastStatus").hidden = true;
});
let databaseHistory = null;
let weather = null;
const mapBridge = {
  setCandidates(...args) { pendingCandidates = args; observations?.map.setCandidates(...args); },
  setGates(...args) { pendingGates = args; observations?.map.setGates(...args); },
};
let gates = createGateDossiers(mapBridge, ROLE_PUBLIC);
let gateSubmissions = createGateSubmissions($('gateSubmitHost'), { role: ROLE_PUBLIC });
window.addEventListener('workspace:viewchange', event => {
  if (['observations', 'gates'].includes(event.detail?.view)) ensureObservations().catch(error => {
    $('loadError').textContent = error.message; $('loadError').hidden = false;
  });
  if (event.detail?.view === 'tien-analysis') tienAnalysis.load();
  if (event.detail?.view === 'data-explorer') dataExplorer.load();
  if (event.detail?.view === 'hydro') ensureHydro();
  if (event.detail?.view === 'overview' && getCurrentRole() !== ROLE_PUBLIC) renderResearchOverview($('researchOverview'));
  if (event.detail?.view === 'forecasts') renderResearchForecast($('researchForecastHost'));
  if (event.detail?.view === 'data-quality') { renderSourceCatalog($('sourceCatalogHost')); ensureAvailability(); loadIntakeOnce(); loadMeteoOnce(); }
  if (event.detail?.view === 'forecasts' && getCurrentRole() !== ROLE_PUBLIC) ensureMultivariate().catch(error => {
    $('loadError').textContent = error.message; $('loadError').hidden = false;
  });
});
let availability = null;
function ensureAvailability() {
  if (availability) return Promise.resolve();
  return import('../features/hydro/hydro-workspace.js').then(({ createAvailabilityWorkspace }) => { availability = createAvailabilityWorkspace($('availabilityHost')); });
}
initSidebar();
initObservationsShell();
initGateSteps();
initSubtabs('forecastTabs', 'forecasts', 'research-forecast');
initSubtabs('dataTabs', 'data-quality', 'availabilityHost', target => { if (target === 'availabilityHost') ensureAvailability(); if (target === 'data-quality') loadMeteoOnce(); });
let intakeLoaded = false;
function loadIntakeOnce() { if (!intakeLoaded) { intakeLoaded = true; loadIntake(); } }
let meteoLoaded = false;
function loadMeteoOnce() { if (!meteoLoaded && getCurrentRole() !== ROLE_PUBLIC) { meteoLoaded = true; meteoEtl.load(); } }
bindNavigation(view => roleCanViewSection(getCurrentRole(), view));
let lastRole = null;
window.addEventListener('workspace:auth-changed', () => {
  const role = getCurrentRole();
  applyRoleVisibility(role);
  if (role === lastRole) return;
  lastRole = role;
  fieldMeasurements.destroy?.();
  fieldMeasurements = createFieldMeasurements($("fieldMeasurementsHost"), role, {
    reloadApproved: () => approvedFieldMeasurements.reload(),
  });
  gates.destroy();
  gates = createGateDossiers(mapBridge, role, { initialSimulationFrame: latestSimulationFrame });
  gateSubmissions?.destroy();
  gateSubmissions = createGateSubmissions($('gateSubmitHost'), { role });
  if (role !== ROLE_PUBLIC && !databaseHistory) databaseHistory = createDatabaseHistory();
  if (role !== ROLE_PUBLIC) { weather?.destroy(); weather = createWeatherEstimates(); weather.load(); dailyForecast.refresh(); }
  else {
    weather?.destroy(); weather = null;
    databaseHistory?.destroy(); databaseHistory = null;
    multivariate?.clearPrivate();
    dailyForecast.clearPrivate();
    meteoEtl.clearPrivate();
    window.dispatchEvent(new CustomEvent('workspace:multivariate-clear'));
  }
  hydro?.destroy(); hydro = null;             // panels differ by role (restricted values, downloads)
  availability?.destroy?.(); availability = null;
  intakeLoaded = false;
  meteoLoaded = false;
  resetResearchPublic();
  tienAnalysis.reload();
  dataExplorer.reload();
  for (const id of ['researchOverview', 'researchForecastHost', 'sourceCatalogHost']) $(id).dataset.ready = '';
  if (role !== ROLE_PUBLIC && multivariate) multivariate.load();
  loadWorkspace();
  window.dispatchEvent(new Event('hashchange'));          // re-open the current screen with the new role's data
});
const requests = createRequestGate();
async function loadWorkspace() {
  const req = requests.next();
  forecasts.showError('Đang tải danh sách thí nghiệm…');
  observations?.showError('Đang tải nguồn quan trắc…');
  gates.load([]);
  $("loadError").hidden = true;
  $("retryWorkspace").hidden = true;
  $("modeBadge").textContent = "Đang tải…";
  const results = await Promise.allSettled([api("/summary", req), api("/stations", req), api("/gates", req)]);
  if (!req.isCurrent()) return;
  const [summary, stations, catalogue] = results;
  const errors = results.filter((result) => result.status === "rejected").map((result) => result.reason.message);
  if (errors.length) {
    $("loadError").textContent = [...new Set(errors)].join(" ");
    $("loadError").hidden = false;
    $("retryWorkspace").hidden = false;
    $("modeBadge").textContent = "Một phần dữ liệu chưa tải được";
  }
  const jobs = [];
  setStorageMode(summary.status === "fulfilled" ? summary.value.storage_mode : null);
  if (summary.status === "fulfilled") {
    renderOverview(summary.value);
    if (getCurrentRole() !== ROLE_PUBLIC) jobs.push(loadDataFreshness(req));
    if (getCurrentRole() !== ROLE_PUBLIC) jobs.push(forecasts.load(summary.value.experiments || []));
  } else {
    forecasts.showError(summary.reason.message);
  }
  if (stations.status === "fulfilled") {
    const sources = summary.status === "fulfilled" ? summary.value : { sources: [] };
    stationPayload = [sources, stations.value];
    renderOverviewStations(stations.value);
    if (observations) jobs.push(observations.load(...stationPayload));
  } else {
    stationPayload = null;
    observations?.showError(stations.reason.message);
  }
  const loadCatalogAndDbGates = async () => {
    if (catalogue.status === "fulfilled") {
      await gates.load(catalogue.value.items);
    }
    if (summary.status === "fulfilled" && summary.value.storage_mode === "postgres") {
      await gates.loadDatabaseGates({ silent: true });
    }
  };
  if (catalogue.status === "fulfilled" || (summary.status === "fulfilled" && summary.value.storage_mode === "postgres")) {
    jobs.push(loadCatalogAndDbGates());
  }
  await Promise.allSettled(jobs);
}
async function loadIntake() {
  $("retryIntake").disabled = true;
  try {
    await showIntake();
  } finally {
    $("retryIntake").disabled = false;
  }
}
$("retryWorkspace").addEventListener("click", loadWorkspace);
$("retryIntake").addEventListener("click", loadIntake);
restoreSessionFromStorage();
