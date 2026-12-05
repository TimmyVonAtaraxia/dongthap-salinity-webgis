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
  const apply = collapsed => {
    app.classList.toggle('side-collapsed', collapsed);
    toggle.setAttribute('aria-expanded', String(!collapsed));
    toggle.setAttribute('aria-label', collapsed ? 'Mở rộng menu' : 'Thu gọn menu');
    window.dispatchEvent(new Event('resize'));        // maps and charts re-measure their container
  };
  apply(store.get('webgis.side') === 'collapsed' || (store.get('webgis.side') === null && window.innerWidth < 1100));
  toggle.addEventListener('click', () => { const next = !app.classList.contains('side-collapsed'); store.set('webgis.side', next ? 'collapsed' : 'open'); apply(next); });
  document.querySelectorAll('#sidebar a').forEach(a => { a.title = a.textContent.trim(); });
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

/** Observations: fold the secondary map controls into one "Lớp bản đồ" panel and turn station detail into a side drawer. */
export function initObservationsShell() {
  const hud = document.querySelector('#observations .simulation-hud');
  const actions = document.querySelector('#observations .map-header-actions');
  if (!hud || !actions || document.getElementById('layerPanel')) return;
  const panel = document.createElement('div');
  panel.id = 'layerPanel'; panel.className = 'layer-panel'; panel.hidden = true; panel.setAttribute('role', 'group'); panel.setAttribute('aria-label', 'Lớp bản đồ');
  const heading = document.createElement('strong'); heading.textContent = 'Lớp bản đồ';
  const col = document.createElement('div'); col.className = 'layer-col';
  panel.append(heading, col);
  const move = id => { const el = document.getElementById(id); if (el) col.append(el); return el; };
  const pills = ['simulationRiverToggle', 'simulationWindToggle', 'simulationRasterToggle', 'simulationMotionToggle'].map(move);
  const wrapLabel = id => document.getElementById(id)?.closest('label');
  for (const id of ['showUnconfirmed', 'showBase', 'showBoundaries']) { const l = wrapLabel(id); if (l) col.append(l); }
  const base = document.getElementById('mapBaseTheme')?.closest('label'); if (base) col.append(base);
  const waterway = actions.querySelector('.map-waterway-picker'); if (waterway) col.append(waterway);
  const toggle = document.createElement('button');
  toggle.type = 'button'; toggle.id = 'layerPanelToggle'; toggle.className = 'layer-toggle'; toggle.textContent = 'Lớp bản đồ'; toggle.setAttribute('aria-expanded', 'false'); toggle.setAttribute('aria-controls', 'layerPanel');
  toggle.addEventListener('click', () => { panel.hidden = !panel.hidden; toggle.setAttribute('aria-expanded', String(!panel.hidden)); });
  document.addEventListener('keydown', e => { if (e.key === 'Escape' && !panel.hidden) { panel.hidden = true; toggle.setAttribute('aria-expanded', 'false'); toggle.focus(); } });
  actions.prepend(toggle);
  document.querySelector('#observations .map-scene')?.append(panel);
  void pills;
  const history = [...document.querySelectorAll('#observations > details.compact-details')].find(d => d.querySelector('#databaseHistoryHost'));
  if (history) { const sum = history.querySelector('summary'); if (sum) sum.textContent = 'Lịch sử quan trắc đã lưu'; document.getElementById('stationDetails')?.append(history); }
  // station drawer: opens when a station is chosen
  const details = document.getElementById('stationDetails');
  const title = document.getElementById('siteTitle');
  if (details && title) {
    details.classList.add('drawer');
    const close = document.createElement('button'); close.type = 'button'; close.className = 'drawer-close'; close.textContent = 'Đóng'; close.setAttribute('aria-label', 'Đóng chi tiết trạm');
    close.addEventListener('click', () => { details.open = false; });
    details.querySelector('summary')?.after(close);
    const summary = details.querySelector('summary'); if (summary) summary.textContent = 'Chi tiết trạm và đối chiếu ngưỡng';
    let touched = false;      // the drawer opens only after the user picks something, never on first load
    document.getElementById('observations').addEventListener('pointerdown', () => { touched = true; }, true);
    new MutationObserver(() => { if (touched && !/^Chọn một điểm/.test(title.textContent)) details.open = true; }).observe(title, { childList: true, characterData: true, subtree: true });
    const open = document.createElement('button'); open.type = 'button'; open.id = 'stationDrawerToggle'; open.className = 'layer-toggle'; open.textContent = 'Chi tiết trạm'; open.setAttribute('aria-controls', 'stationDetails');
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
