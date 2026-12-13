import test from 'node:test';
import assert from 'node:assert/strict';
import { bulletinSummary } from '../frontend/src/shared/gate-bulletin-view.js';

const DATA = {
  points: [{ point_name: 'Vàm Kênh', section: 'EAST', match_status: 'MATCHED', first: '2025-01-10', last: '2026-12-10', readings: 300 }],
  readings: [
    { observed_date: '2026-12-10', water_level_m: 0.41, gate_status: '', salinity_gate_g_l: 0.6, salinity_200m_g_l: 0.5, rain_mm: null },
    { observed_date: '2026-12-09', water_level_m: null, gate_status: 'DRAINING', salinity_gate_g_l: null, salinity_200m_g_l: null, rain_mm: 2 },
  ],
  operations: [{ operation_date: '2026-12-10', gate_name: 'Vàm Kênh', action: 'TAKING_WATER', planned: false }],
  total_readings: 300, ambiguous: false,
};

test('rows use dd/mm dates, g/L with comma, and status words for gates without a level', () => {
  const view = bulletinSummary(DATA);
  assert.deepEqual(view.rows[0], ['10/12/2026', '0,41 m', '0,60', '0,50', '–']);
  assert.deepEqual(view.rows[1], ['09/12/2026', 'đang xả', '–', '–', '2 mm']);
  assert.equal(view.operations[0], '10/12/2026: lấy nước (khác kế hoạch)');
  assert.match(view.points, /Vàm Kênh · phía Đông · 300 ngày · 10\/01\/2025 – 10\/12\/2026/);
});

test('no matched point says so instead of showing an empty table', () => {
  const view = bulletinSummary({ points: [], readings: [], operations: [], total_readings: 0 });
  assert.equal(view.rows.length, 0);
  assert.match(view.empty, /chưa có điểm đo/);
});

test('ambiguous name match is flagged', () => {
  assert.match(bulletinSummary({ ...DATA, ambiguous: true }).warning, /trùng tên/);
});
