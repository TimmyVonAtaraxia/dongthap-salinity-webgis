import assert from 'node:assert/strict';
import test from 'node:test';
import { hasPosition, matchStructures } from '../frontend/src/features/field-measurements/structure-picker.js';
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
