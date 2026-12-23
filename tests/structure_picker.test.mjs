import assert from 'node:assert/strict';
import test from 'node:test';
import { createStructurePicker, hasPosition, matchStructures } from '../frontend/src/features/field-measurements/structure-picker.js';
import { registerAuthorizationHeaderProvider, sharedJSON } from '../frontend/src/api.js';
import { bothUnits } from '../frontend/src/features/gate-salinity-unit.js';

const gates = [
  { gate_id: 'C3', name: 'Cống Đồng', locality: 'Vĩnh Hựu', lat: null, lon: null, group: 'REVIEW' },
  { gate_id: 'DTG001', name: 'Cống Vàm Giồng', locality: 'Vĩnh Hựu', lat: 10.302, lon: 106.547, group: 'REVIEW' },
  { gate_id: 'X', name: 'Cống Vàm Cũ', locality: 'Vĩnh Hựu', lat: 10, lon: 106, group: 'REJECTED' },
];

test('structures are found without accents, located ones first, rejected ones never', () => {
  assert.deepEqual(matchStructures(gates).map(g => g.gate_id), ['DTG001', 'C3']);
  assert.deepEqual(matchStructures(gates, 'vam vinh huu').map(g => g.gate_id), ['DTG001']);
  assert.deepEqual(matchStructures(gates, 'dong').map(g => g.gate_id), ['C3']);
  assert.equal(hasPosition({ lat: 10, lon: 106, placeholder: true }), false);
});

test('a shared download is made once per account and retried after a failure', async t => {
  let calls = 0, ok = true, token = '';
  registerAuthorizationHeaderProvider(() => (token ? { Authorization: token } : {}));
  t.after(() => registerAuthorizationHeaderProvider(() => ({})));
  t.mock.method(globalThis, 'fetch', async () => { calls += 1; return { ok, status: ok ? 200 : 503, json: async () => ({ calls }) }; });
  const [a, b] = await Promise.all([sharedJSON('/x'), sharedJSON('/x')]);
  assert.equal(a, b); assert.equal(calls, 1);
  token = 'Bearer staff'; await sharedJSON('/x'); assert.equal(calls, 2);
  ok = false; await assert.rejects(sharedJSON('/y')); ok = true;
  await sharedJSON('/y'); assert.equal(calls, 4);
});

test('salinity is written first with its EC in brackets', () => {
  assert.equal(bothUnits(129.22), '0,83 g/L (EC 129,22 mS/m)');
  assert.equal(bothUnits(null), '—');
});

test('createStructurePicker renders a single searchable combobox without a separate select', async t => {
  class FakeEl extends EventTarget {
    children = []; attrs = {}; hidden = false; value = ''; className = ''; textContent = '';
    classList = { toggle() {} };
    constructor(tag) { super(); this.tagName = String(tag).toLowerCase(); }
    setAttribute(k, v) { this.attrs[k] = String(v); }
    append(...nodes) { this.children.push(...nodes); }
    replaceChildren(...nodes) { this.children = [...nodes]; }
    contains() { return false; }
  }
  const prevDoc = globalThis.document;
  globalThis.document = Object.assign(new EventTarget(), {
    createElement: tag => new FakeEl(tag),
    createTextNode: txt => Object.assign(new FakeEl('#text'), { textContent: txt }),
  });
  t.after(() => { globalThis.document = prevDoc; });

  const picked = [];
  const picker = createStructurePicker({
    onSelect: gate => picked.push(gate?.gate_id || null),
    load: async () => ({ gates }),
  });
  t.after(() => picker.destroy());

  const all = el => [el, ...(el.children || []).flatMap(all)];
  assert.equal(all(picker.element).filter(el => el.tagName === 'select').length, 0);
  const input = all(picker.element).find(el => el.attrs?.role === 'combobox');
  const clearBtn = all(picker.element).find(el => el.className === 'structure-clear');
  const menu = all(picker.element).find(el => el.className === 'structure-menu');
  assert.ok(input && clearBtn && menu);
  assert.equal(menu.hidden, true);

  input.dispatchEvent(new Event('focus'));
  await picker.load();
  assert.equal(menu.hidden, false);
  const options = () => all(menu).filter(el => el.attrs?.role === 'option');
  // Empty query shows only located structures (DTG001), hiding unlocated C3
  assert.equal(options().length, 1);
  assert.match(options()[0].children[0].textContent, /Vàm Giồng/);

  // Typing finds unlocated structures too, without "chưa có tọa độ" text
  input.value = 'dong';
  input.dispatchEvent(new Event('input'));
  assert.equal(options().length, 1);
  assert.match(options()[0].children[0].textContent, /Cống Đồng/);
  assert.doesNotMatch(options()[0].children[1].textContent, /chưa có tọa độ/);

  input.value = 'vam';
  input.dispatchEvent(new Event('input'));
  assert.equal(options().length, 1);

  options()[0].dispatchEvent(new Event('click'));
  assert.equal(picker.value(), 'DTG001');
  assert.equal(menu.hidden, true);
  assert.equal(clearBtn.hidden, false);
  assert.equal(picked.at(-1), 'DTG001');

  clearBtn.dispatchEvent(new Event('click'));
  assert.equal(picker.value(), null);
  assert.equal(input.value, '');
  assert.equal(clearBtn.hidden, true);
  assert.equal(picked.at(-1), null);
});
