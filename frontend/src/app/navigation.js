import { getCurrentRole } from '../auth/auth-service.js';
import { applyRoleVisibility } from '../auth/role-visibility.js';
import { readAccessToken } from '../auth/auth-session-storage.js';

export function bindNavigation(canViewSection = () => true) {
  const aliases = { forecast: "forecasts", "future-forecast": "forecasts", intake: "data-quality", main: "overview", "tien-analysis": "observations" };
  const views = new Set(["overview", "observations", "field-intake", "data-explorer", "model", "forecasts", "hydro", "data-quality", "gates"]);
  function navigate() {
    const hash = location.hash.slice(1), fallback = canViewSection("overview") ? "overview" : "observations";
    const requested = aliases[hash] || (views.has(hash) ? hash : fallback);
    // a signed-in user opening a staff screen directly: wait for the session to be restored instead of bouncing to Bản đồ mặn
    const restoring = !canViewSection(requested) && getCurrentRole() === 'PUBLIC' && Boolean(globalThis.sessionStorage && readAccessToken());
    const view = canViewSection(requested) || restoring ? requested : 'observations';
    if (view !== requested) location.hash = '#observations';
    applyRoleVisibility(getCurrentRole());
    for (const panel of document.querySelectorAll("[data-view]:not(body)")) {   // body[data-view] only carries the current screen for CSS; it is never a screen
      const allowed = !panel.dataset.visibleForRoles || panel.dataset.visibleForRoles.split(/\s+/).includes(getCurrentRole());
      panel.hidden = panel.dataset.view !== view || !allowed;
    }
    for (const link of document.querySelectorAll("nav a")) {
      link.hidden = !canViewSection(aliases[link.hash.slice(1)] || link.hash.slice(1));
      if (link.hash === "#" + view) link.setAttribute("aria-current", "page");
      else link.removeAttribute("aria-current");
    }
    document.title = `Con nước sông Tiền · ${document.querySelector("nav a[aria-current]")?.textContent.trim() || "Bản đồ mặn"}`;
    window.dispatchEvent(new CustomEvent("workspace:viewchange", { detail: { view } }));
    if (document.body) document.body.dataset.view = view;
    const title = document.getElementById('screenTitle');
    if (title) title.textContent = document.querySelector('nav a[aria-current]')?.textContent.trim() || 'Bản đồ mặn';
    window.scrollTo?.(0, 0);   // a new screen always opens at its top; it is never left at an inherited scroll position
    document.getElementById?.('main')?.scrollTo?.(0, 0);
  }
  window.addEventListener("hashchange", navigate);
  window.addEventListener('workspace:auth-changed', navigate);
  navigate();
}
