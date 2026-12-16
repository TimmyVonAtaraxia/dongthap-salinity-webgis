// Việc 9: conclusion first, and one entry per physical structure.
import test from 'node:test';
import assert from 'node:assert/strict';
import { gateVerdict, orderGates } from '../frontend/src/features/gate-public-card.js';

test('verdict names the level, the station and the time, and never orders the gate', () => {
  const v = gateVerdict({ day: '2026-12-16', value: 3 }, true, 'Long Hải', 0.4, '2026-12-16');
  assert.equal(v.level, 'caution');
  assert.equal(v.title, 'Đã nhiễm mặn, đo lại trước khi lấy nước');
  assert.equal(v.text, 'Trạm Long Hải gần cống (cách 0,4 km) đo 3,00 g/L lúc 07h ngày 16/12.');
  assert.equal(gateVerdict({ day: '2026-12-17', value: 0.5 }, false, 'A', 1, '2026-12-16').text,
    'Trạm A gần cống (cách 1,0 km) dự báo 0,50 g/L ngày 17/12.');
  assert.equal(gateVerdict({ day: '2026-12-16', value: 4 }, true, 'A', 1, '2026-12-16').level, 'risk');
  assert.equal(gateVerdict(null, false, null, null, '2026-12-16').level, 'unknown');
  for (const value of [0.2, 2, 9]) assert.doesNotMatch(gateVerdict({ day: '2026-12-16', value }, true, 'A', 1, '2026-12-16').title, /đóng|mở/i);
});

test('duplicate records of one structure merge, and those without coordinates go last', () => {
  const gates = [{ gate_code: 'X', gate_name: 'Cống X' }, { gate_code: 'DTG1', gate_name: 'Cống A' },
    { gate_code: 'GATE_1', gate_name: 'Cống A', geometry: { coordinates: [106, 10] } }, { gate_code: 'B', gate_name: 'Cống B', coordinates: [106.1, 10] }];
  const out = orderGates(gates, [{ members: ['DTG1', 'GATE_1'] }]);
  assert.deepEqual(out.map(g => g.gate_code), ['GATE_1', 'B', 'X']);
});
