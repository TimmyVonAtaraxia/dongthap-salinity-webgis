/** Application shell behaviour: collapsible sidebar, sub-tab groups, map layer panel and station drawer.
 *  Nothing here changes data or rules; it moves existing controls (keeping their listeners) into a calmer layout. */

import { getCurrentRole } from '../auth/auth-service.js';

const store = {
  get(key) { try { return globalThis.localStorage?.getItem(key); } catch { return null; } },
  set(key, value) { try { globalThis.localStorage?.setItem(key, value); } catch { /* storage may be blocked */ } },
};

export function initSidebar() {
  const app = document.getElementById('app'), toggle = document.getElementById('sideToggle');
  if (!app || !toggle) return;
  let resizeTimer = null;
  const notifyResize = () => window.dispatchEvent(new Event('resize'));
  app.addEventListener('transitionend', event => {
    if (event.target === app && event.propertyName === 'grid-template-columns') notifyResize();
  });
  const apply = collapsed => {
    app.classList.toggle('side-collapsed', collapsed);
    toggle.setAttribute('aria-expanded', String(!collapsed));
    toggle.setAttribute('aria-label', collapsed ? 'Mở rộng menu' : 'Thu gọn menu');
    notifyResize();
    globalThis.requestAnimationFrame?.(notifyResize);
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(notifyResize, 220);
  };
  apply(store.get('webgis.side') === 'collapsed' || (store.get('webgis.side') === null && window.innerWidth < 1100));
  toggle.addEventListener('click', () => { const next = !app.classList.contains('side-collapsed'); store.set('webgis.side', next ? 'collapsed' : 'open'); apply(next); });
  document.querySelectorAll('#sidebar a').forEach(a => { a.title = a.textContent.trim(); });
  const syncAppendix = view => {
    const appendix = document.getElementById('sidebarAppendix');
    if (appendix && (view === 'hydro' || view === 'data-quality')) appendix.open = true;
  };
  syncAppendix((location.hash || '').replace(/^#/, ''));
  window.addEventListener('workspace:viewchange', event => syncAppendix(event.detail?.view));
}

/** Segmented tabs that show exactly one of several sections of the current view. */
export function initSubtabs(barId, view, fallback, onShow) {
  const bar = document.getElementById(barId);
  if (!bar) return { show() {} };
  const buttons = [...bar.querySelectorAll('[data-target]')];
  const key = `webgis.sub.${barId}`;
  let current = (globalThis.sessionStorage?.getItem(key)) || fallback;
  if (!buttons.some(b => b.dataset.target === current)) current = fallback;
  function apply() {
    const allowed = b => { const roles = b && document.getElementById(b.dataset.target)?.dataset.visibleForRoles; return !roles || roles.split(/\s+/).includes(getCurrentRole()); };
    const shown = allowed(buttons.find(b => b.dataset.target === current)) ? current : fallback;   // a remembered staff tab never leaves a visitor on a blank screen
    for (const b of buttons) {
      const on = b.dataset.target === shown;
      b.setAttribute('aria-selected', String(on)); b.tabIndex = on ? 0 : -1;
      const section = document.getElementById(b.dataset.target);
      if (!section) continue;
      const roles = section.dataset.visibleForRoles;
      section.hidden = !on || (roles ? !roles.split(/\s+/).includes(getCurrentRole()) : false);
    }
    onShow?.(current);
  }
  bar.addEventListener('click', event => {
    const b = event.target.closest('[data-target]'); if (!b) return;
    current = b.dataset.target; try { globalThis.sessionStorage?.setItem(key, current); } catch { /* ignore */ }
    window.dispatchEvent(new CustomEvent('workspace:subtab', { detail: { bar: barId, view, target: current } }));
    window.dispatchEvent(new CustomEvent('workspace:viewchange', { detail: { view, internal: true } }));
  });
  bar.addEventListener('keydown', event => {
    if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
    const i = buttons.findIndex(b => b.dataset.target === current);
    const next = buttons[(i + (event.key === 'ArrowRight' ? 1 : -1) + buttons.length) % buttons.length];
    next.click(); next.focus();
  });
  window.addEventListener('workspace:viewchange', event => { if (event.detail?.view === view) { if (!event.detail?.internal) { /* navigate() just un-hid every section: re-apply */ } apply(); } });
  return { show(target) { current = target; apply(); }, get current() { return current; } };
}

/** Observations: move saved observation history into #stationDetails and turn station detail into a side drawer. */
export function initObservationsShell() {
  const actions = document.querySelector('#observations .map-header-actions');
  if (!actions) return;
  const history = [...document.querySelectorAll('#observations > details.compact-details')].find(d => d.querySelector('#databaseHistoryHost'));
  if (history) { const sum = history.querySelector('summary'); if (sum) sum.textContent = 'Lịch sử quan trắc đã lưu'; document.getElementById('stationDetails')?.append(history); }
  // station drawer: only opens when user explicitly clicks the button
  const details = document.getElementById('stationDetails');
  const title = document.getElementById('siteTitle');
  if (details && title && !document.getElementById('stationDrawerToggle')) {
    details.classList.add('drawer');
    details.open = false;
    const close = document.createElement('button'); close.type = 'button'; close.className = 'drawer-close'; close.textContent = 'Đóng'; close.setAttribute('aria-label', 'Đóng chọn ngưỡng mặn');
    close.addEventListener('click', () => { details.open = false; });
    details.querySelector('summary')?.after(close);
    const summary = details.querySelector('summary'); if (summary) summary.textContent = 'Chọn ngưỡng mặn nâng cao';
    const open = document.createElement('button'); open.type = 'button'; open.id = 'stationDrawerToggle'; open.className = 'layer-toggle'; open.textContent = 'Chọn ngưỡng mặn'; open.dataset.visibleForRoles = 'FIELD_STAFF INSPECTOR'; open.hidden = true; open.setAttribute('aria-controls', 'stationDetails');
    open.addEventListener('click', () => { details.open = !details.open; });
    actions.prepend(open);
  }
}

/** Gate dossier: a four-step guide (select → enter measurements → assess → view and save). It only scrolls to and focuses the existing controls;
 *  it never evaluates, saves or changes a rule. */
export function initGateSteps() {
  const bar = document.getElementById('gateSteps');
  if (!bar || bar.dataset.bound) return;
  bar.dataset.bound = '1';
  bar.addEventListener('click', event => {
    const button = event.target.closest('[data-goto]'); if (!button) return;
    const target = document.getElementById(button.dataset.goto)
      || document.querySelector(button.dataset.goto === 'gateIntakeForm' ? '.gate-intake-form' : '.gate-intake-conclusion');
    if (!target) return;
    target.scrollIntoView({ block: 'start', behavior: 'smooth' });
    const focusable = target.matches('input,select,button,textarea') ? target : target.querySelector('input,select,button,textarea');
    focusable?.focus({ preventScroll: true });
  });
}
