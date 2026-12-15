import "./workspace.css";
import "../styles/simulation.css";
import "./refresh.css";
import "./shell.css";
import "../styles/tien-analysis.css";
import "../styles/data-explorer.css";
import { $ } from "../shared/ui.js";
import { workspaceAPI as api } from "../shared/workspace-api.js";
import { createRequestGate, requestJSON } from "../api.js";
import { createGateDossiers } from "../features/gate-dossiers.js";
import { createGateSubmissions } from "../features/gate-submissions.js";
import { renderOverview, bindDatabaseCheck } from "../features/overview.js";
import { bindNavigation } from "./navigation.js";
import { createDatabaseHistory } from "../features/database-history.js";
import { createFieldMeasurements, createPublicApprovedFieldMeasurements } from "../features/field-measurements.js";
import { createLiveBulletinPanel } from "../features/live-bulletin-panel.js";
import { createLoginPanel } from '../auth/login-panel.js';
import { getCurrentRole, restoreSessionFromStorage } from '../auth/auth-service.js';
import { roleCanViewSection, ROLE_PUBLIC } from '../auth/auth-roles.js';
import { applyRoleVisibility } from '../auth/role-visibility.js';
import { setStorageMode } from "../shared/capabilities.js";
import { initGateSteps, initObservationsShell, initSidebar } from "./shell.js";
import { createTienAnalysis } from "../features/tien-analysis.js";
import { createDataExplorer } from "../features/data-explorer.js";

createLoginPanel($("authHost"));
applyRoleVisibility(ROLE_PUBLIC);
bindDatabaseCheck();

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
let liveBulletins = createLiveBulletinPanel($("liveBulletinHost"), ROLE_PUBLIC);
$("openLiveBulletinBtn")?.addEventListener("click", () => {
  const panel = $("liveBulletinPanel");
  if (!panel) return;
  panel.open = !panel.open;
  if (panel.open) panel.scrollIntoView?.({ behavior: "smooth", block: "nearest" });
});
const tienAnalysis = createTienAnalysis($("tienAnalysisHost"));
const dataExplorer = createDataExplorer($("dataExplorerHost"));

let observations = null;
let observationsPromise = null;
let stationPayload = null;
let pendingGates = null;
let pendingCandidates = null;
function ensureObservations() {
  if (!observationsPromise) observationsPromise = import("../features/observations.js").then(async ({ createObservations }) => {
    observations = createObservations();
    if (pendingGates) observations.map.setGates(...pendingGates);
    if (pendingCandidates) observations.map.setCandidates(...pendingCandidates);
    if (pendingApprovedFieldMeasurements) observations.map.setApprovedFieldMeasurements(pendingApprovedFieldMeasurements);
    if (stationPayload) await observations.load(...stationPayload);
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
  if (getCurrentRole() === ROLE_PUBLIC) return;
  location.hash = '#data-explorer';
  if (event.detail?.station_id) dataExplorer.focusStation(event.detail.station_id);
  else dataExplorer.load();
});
window.addEventListener("workspace:focus-station-on-map", event => {
  location.hash = '#observations';
  ensureObservations()
    .then(() => {
      if (event.detail?.station_id) {
        window.dispatchEvent(new CustomEvent('workspace:read-station', { detail: { station_id: event.detail.station_id } }));
      }
    })
    .catch(() => {});
});

let databaseHistory = null;
const mapBridge = {
  setCandidates(...args) { pendingCandidates = args; observations?.map.setCandidates(...args); },
  setGates(...args) { pendingGates = args; observations?.map.setGates(...args); },
};
function loadDailyGateContext({ gateCode, stationId, lat, lon, signal } = {}) {
  const params = new URLSearchParams();
  if (gateCode) params.set('gate_code', gateCode);
  if (stationId) params.set('station_id', stationId);
  if (Number.isFinite(lat) && Number.isFinite(lon)) {
    params.set('lat', String(lat));
    params.set('lon', String(lon));
  }
  const query = params.toString();
  return requestJSON(`/gate-screening/daily-context${query ? `?${query}` : ''}`, { signal, timeoutMs: 30_000 });
}

let gates = createGateDossiers(mapBridge, ROLE_PUBLIC, { loadDailyContext: loadDailyGateContext });
let gateSubmissions = createGateSubmissions($('gateSubmitHost'), { role: ROLE_PUBLIC });

window.addEventListener('workspace:viewchange', event => {
  if (['observations', 'gates'].includes(event.detail?.view)) ensureObservations().catch(error => {
    $('loadError').textContent = error.message; $('loadError').hidden = false;
  });
  if (event.detail?.view === 'tien-analysis') tienAnalysis.load();
  if (event.detail?.view === 'data-explorer') dataExplorer.load();
});

initSidebar();
initObservationsShell();
initGateSteps();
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
  liveBulletins.destroy?.();
  if ($("openLiveBulletinBtn")) $("openLiveBulletinBtn").textContent = "Cập nhật bản tin mặn";
  liveBulletins = createLiveBulletinPanel($("liveBulletinHost"), role, {
    onStatus(info) {
      const btn = $("openLiveBulletinBtn");
      const iso = info?.latest_observation_date;
      if (btn && iso && /^\d{4}-\d{2}-\d{2}$/.test(iso)) {
        const [, mm, dd] = iso.split("-");
        btn.textContent = `Cập nhật bản tin · ${dd}/${mm}`;
      }
    },
    onUpdated() {
      if (role !== ROLE_PUBLIC) {
        tienAnalysis.reload();
        dataExplorer.reload();
      }
    },
  });
  gates.destroy();
  gates = createGateDossiers(mapBridge, role, {
    initialSimulationFrame: latestSimulationFrame,
    loadDailyContext: loadDailyGateContext,
  });
  gateSubmissions?.destroy();
  gateSubmissions = createGateSubmissions($('gateSubmitHost'), { role });
  if (role !== ROLE_PUBLIC && !databaseHistory) databaseHistory = createDatabaseHistory();
  else if (role === ROLE_PUBLIC) {
    databaseHistory?.destroy();
    databaseHistory = null;
  }
  if (role !== ROLE_PUBLIC) {
    tienAnalysis.reload();
    dataExplorer.reload();
  }
  loadWorkspace();
  window.dispatchEvent(new Event('hashchange'));
});

const requests = createRequestGate();
async function loadWorkspace() {
  const req = requests.next();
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
  if (summary.status === "fulfilled") renderOverview(summary.value);
  if (stations.status === "fulfilled") {
    const sources = summary.status === "fulfilled" ? summary.value : { sources: [] };
    stationPayload = [sources, stations.value];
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
$("retryWorkspace").addEventListener("click", loadWorkspace);
restoreSessionFromStorage();
