import { node } from '../../shared/ui.js';

const BANNER = 'Chế độ nghiên cứu hồi cứu · chỉ đọc · nguồn: Hull (CC BY-NC-SA 4.0), PANGAEA (CC BY), GTSM, FES2022b (CNES/AVISO), GRIT (CC BY-NC) · không phải dự báo vận hành, không phải mô hình thủy động lực hay vận chuyển muối.';

/** One analysis workspace with sub-panels. Panels are created on first open and keep their state. */
export function createHydroExplorer(host, panelDefs, { initial } = {}) {
  host.replaceChildren();
  const banner = node('p', BANNER, 'hydro-banner');
  banner.setAttribute('role', 'note');
  const tabs = node('div', undefined, 'hydro-tabs');
  tabs.setAttribute('role', 'tablist');
  const body = node('div', undefined, 'hydro-body');
  host.append(banner, tabs, body);
  const mounted = new Map();
  let active = null;
  const buttons = new Map();
  for (const def of panelDefs) {
    const button = node('button', def.label);
    button.type = 'button';
    button.setAttribute('role', 'tab');
    button.id = `hydroTab-${def.id}`;
    button.setAttribute('aria-controls', `hydroPanel-${def.id}`);
    button.addEventListener('click', () => open(def.id));
    button.addEventListener('keydown', event => {
      if (!['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
      const ids = panelDefs.map(d => d.id), i = ids.indexOf(def.id);
      const next = ids[(i + (event.key === 'ArrowRight' ? 1 : -1) + ids.length) % ids.length];
      open(next); buttons.get(next).focus();
    });
    buttons.set(def.id, button);
    tabs.append(button);
    const panel = node('section', undefined, 'hydro-panel');
    panel.id = `hydroPanel-${def.id}`;
    panel.setAttribute('role', 'tabpanel');
    panel.setAttribute('aria-labelledby', button.id);
    panel.hidden = true;
    if (def.description) panel.append(node('p', def.description, 'hydro-panel-intro'));
    const slot = node('div', undefined, 'hydro-panel-slot');
    panel.append(slot);
    body.append(panel);
    mounted.set(def.id, { def, panel, slot, instance: null });
  }
  function open(id, args) {
    const entry = mounted.get(id);
    if (!entry) return;
    for (const [key, e] of mounted) {
      const on = key === id;
      e.panel.hidden = !on;
      buttons.get(key).setAttribute('aria-selected', String(on));
      buttons.get(key).tabIndex = on ? 0 : -1;
    }
    active = id;
    if (!entry.instance) entry.instance = entry.def.create(entry.slot, { open });
    entry.instance.show?.(args);
    entry.instance.load?.();
    entry.instance.resize?.();
  }
  open(initial || panelDefs[0].id);
  return {
    open,
    get active() { return active; },
    resize() { mounted.get(active)?.instance?.resize?.(); },
    destroy() { for (const e of mounted.values()) e.instance?.destroy?.(); host.replaceChildren(); },
  };
}
