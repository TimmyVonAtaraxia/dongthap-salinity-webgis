import { sharedJSON } from '../../api.js';
import { node } from '../../shared/ui.js';

const LIMIT = 80;
const plain = text => String(text || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/đ/gi, 'd').toLowerCase();

/** A placeholder or rejected point is not the position of the structure. */
export const hasPosition = gate => Number.isFinite(gate?.lat) && Number.isFinite(gate?.lon) && !gate.placeholder && !gate.location_rejected;

/** Structures matching every typed word (accents optional), those with a position first. Pure. */
export function matchStructures(gates, text = '') {
  const words = plain(text).split(/\s+/).filter(Boolean);
  return gates.filter(gate => gate.group !== 'REJECTED')
    .filter(gate => { const hay = plain(`${gate.name} ${gate.locality} ${gate.gate_id}`); return words.every(word => hay.includes(word)); })
    .sort((a, b) => Number(hasPosition(b)) - Number(hasPosition(a)) || a.name.localeCompare(b.name, 'vi'));
}

const gateLabel = gate => `${gate.name} · ${gate.locality || 'chưa rõ địa bàn'}`;

/** Optional searchable combobox linking a field sheet to a structure of the catalogue. */
export function createStructurePicker({ onSelect = () => {}, load: read = () => sharedJSON('/gate-review') } = {}) {
  const element = node('div', undefined, 'structure-picker');
  const label = node('label', 'Cống hoặc công trình (nếu có)');
  const combo = node('div', undefined, 'structure-combo');
  const input = node('input', undefined, 'structure-input');
  input.type = 'text';
  input.setAttribute('role', 'combobox');
  input.setAttribute('autocomplete', 'off');
  input.setAttribute('aria-expanded', 'false');
  input.setAttribute('aria-autocomplete', 'list');
  input.placeholder = 'Gõ tên cống, xã hoặc bấm để chọn…';

  const clearBtn = node('button', '×', 'structure-clear');
  clearBtn.type = 'button';
  clearBtn.setAttribute('aria-label', 'Bỏ chọn công trình');
  clearBtn.hidden = true;

  const toggleBtn = node('button', '▾', 'structure-toggle');
  toggleBtn.type = 'button';
  toggleBtn.setAttribute('aria-label', 'Mở danh sách công trình');

  const menu = node('div', undefined, 'structure-menu');
  menu.setAttribute('role', 'listbox');
  menu.hidden = true;

  const errNote = node('p', '', 'subtle structure-error');
  errNote.setAttribute('role', 'status');
  errNote.hidden = true;

  combo.append(input, clearBtn, toggleBtn);
  label.append(combo);
  element.append(label, menu, errNote);

  let gates = [];
  let chosen = null;
  let pending = null;
  let open = false;
  let activeIndex = -1;
  let currentOptions = [];

  function syncClearBtn() {
    clearBtn.hidden = !chosen && !input.value;
  }

  function setOpen(next) {
    open = Boolean(next);
    menu.hidden = !open;
    input.setAttribute('aria-expanded', String(open));
    if (!open) activeIndex = -1;
  }

  function setActive(index) {
    activeIndex = index;
    currentOptions.forEach((opt, i) => {
      opt.classList?.toggle?.('is-active', i === activeIndex);
    });
    const active = currentOptions[activeIndex];
    active?.scrollIntoView?.({ block: 'nearest' });
  }

  function pick(gate) {
    chosen = gate || null;
    input.value = chosen ? gateLabel(chosen) : '';
    syncClearBtn();
    setOpen(false);
    onSelect(chosen);
  }

  function render(queryText = input.value) {
    const query = (chosen && queryText === gateLabel(chosen) ? '' : queryText).trim();
    const allMatches = matchStructures(gates, query);
    const found = query ? allMatches : allMatches.filter(hasPosition);
    const hasMoreUnlocated = !query && allMatches.length > found.length;
    const shown = found.slice(0, LIMIT);
    currentOptions = [];
    const items = [];

    if (chosen) {
      const clearOpt = node('button', 'Không gắn với công trình', 'structure-option structure-option-clear');
      clearOpt.type = 'button';
      clearOpt.setAttribute('role', 'option');
      clearOpt.setAttribute('aria-selected', 'false');
      clearOpt.addEventListener('click', () => pick(null));
      items.push(clearOpt);
      currentOptions.push(clearOpt);
    }

    if (!gates.length && pending) {
      items.push(node('p', 'Đang tải danh sách công trình…', 'structure-empty'));
    } else if (!found.length) {
      items.push(node('p', 'Không tìm thấy công trình phù hợp.', 'structure-empty'));
    } else {
      for (const gate of shown) {
        const opt = node('button', undefined, 'structure-option');
        opt.type = 'button';
        opt.setAttribute('role', 'option');
        opt.setAttribute('aria-selected', String(chosen?.gate_id === gate.gate_id));
        const sub = gate.locality || 'chưa rõ địa bàn';
        opt.append(node('strong', gate.name), node('small', sub));
        opt.addEventListener('click', () => pick(gate));
        items.push(opt);
        currentOptions.push(opt);
      }
      if (found.length > LIMIT) {
        items.push(node('p', `Còn ${found.length - LIMIT} công trình khác — gõ thêm để thu hẹp.`, 'structure-more'));
      } else if (hasMoreUnlocated) {
        items.push(node('p', 'Gõ tên công trình hoặc xã để tìm thêm.', 'structure-more'));
      }
    }

    menu.replaceChildren(...items);
    activeIndex = -1;
  }

  function load() {
    errNote.hidden = true;
    errNote.textContent = '';
    pending ||= Promise.resolve().then(read).then(data => {
      gates = data.gates || [];
      if (open) render(input.value);
    }).catch(error => {
      pending = null;
      errNote.textContent = `Chưa đọc được danh mục công trình: ${error.message}. Vẫn gửi phiếu được bằng tọa độ.`;
      errNote.hidden = false;
      if (open) render(input.value);
    });
    return pending;
  }

  function openMenu() {
    render(input.value);
    setOpen(true);
    load();
  }

  input.addEventListener('focus', openMenu);
  input.addEventListener('click', () => {
    if (!open) openMenu();
  });
  input.addEventListener('input', () => {
    if (chosen && input.value !== gateLabel(chosen)) {
      chosen = null;
      onSelect(null);
    }
    syncClearBtn();
    render(input.value);
    setOpen(true);
    load();
  });
  input.addEventListener('keydown', event => {
    if (event.key === 'Enter') {
      event.preventDefault();
      if (open && currentOptions.length) {
        const target = activeIndex >= 0 ? currentOptions[activeIndex] : currentOptions[0];
        target.click?.() ?? target.dispatchEvent(new Event('click'));
      }
    } else if (event.key === 'ArrowDown') {
      event.preventDefault();
      if (!open) openMenu();
      else if (currentOptions.length) setActive((activeIndex + 1) % currentOptions.length);
    } else if (event.key === 'ArrowUp') {
      event.preventDefault();
      if (open && currentOptions.length) setActive((activeIndex - 1 + currentOptions.length) % currentOptions.length);
    } else if (event.key === 'Escape') {
      setOpen(false);
      input.value = chosen ? gateLabel(chosen) : '';
      syncClearBtn();
    }
  });

  clearBtn.addEventListener('click', () => {
    pick(null);
    input.focus?.();
  });
  toggleBtn.addEventListener('click', () => {
    if (open) setOpen(false);
    else {
      openMenu();
      input.focus?.();
    }
  });

  const onOutsidePointerDown = event => {
    if (!open) return;
    if (element.contains?.(event.target)) return;
    setOpen(false);
    input.value = chosen ? gateLabel(chosen) : '';
    syncClearBtn();
  };
  const doc = element.ownerDocument || globalThis.document;
  doc?.addEventListener?.('pointerdown', onOutsidePointerDown);

  return {
    element,
    load,
    value: () => chosen?.gate_id || null,
    destroy() {
      doc?.removeEventListener?.('pointerdown', onOutsidePointerDown);
    },
  };
}
