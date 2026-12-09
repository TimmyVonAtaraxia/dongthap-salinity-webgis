import test from 'node:test';
import assert from 'node:assert/strict';
import { compareQuery, niceTicks, pointTime, timeTicks, whenText } from '../frontend/src/features/source-compare-model.js';

test('measuring time keeps the real clock, the window or day precision', () => {
  assert.equal(whenText({ date: '2026-11-30', time_local: '06:45', period_start: '', period_end: '' }), '2026-11-30 06:45');
  assert.equal(whenText({ date: '2025-03-10', time_local: '', period_start: '2025-03-01T00:00', period_end: '2025-03-10T23:59', time_precision: 'PERIOD' }), '2025-03-01 → 2025-03-10');
  assert.equal(whenText({ date: '2025-02-02', time_local: '', period_start: '', period_end: '', time_precision: 'DAY_ONLY' }), '2025-02-02 (chỉ biết ngày)');
});

test('points sit at their measuring time; monthly maxima on the day of the maximum', () => {
  assert.equal(pointTime({ date: '2026-12-07', time_local: '07:00' }, 'day'), Date.parse('2026-12-07T07:00:00Z'));
  assert.equal(pointTime({ month: '2025-03', max_day: '2025-03-16' }, 'month'), Date.parse('2025-03-16T12:00:00Z'));
});

test('axis helpers give few gridlines and spaced labels', () => {
  const ticks = niceTicks(0, 21.6, 4);
  assert.ok(ticks.length >= 4 && ticks.length <= 6);
  assert.ok(ticks[ticks.length - 1] >= 21.6);
  const t0 = Date.parse('2024-01-01T00:00:00Z'), t1 = Date.parse('2025-12-31T00:00:00Z');
  assert.ok(timeTicks(t0, t1, 6).length <= 7);
  assert.equal(compareQuery({ from: '2025-01-01', to: '2025-12-31', resolution: 'month', series: ['a|b', 'c|d'] }), 'date_from=2025-01-01&date_to=2025-12-31&resolution=month&series=a%7Cb%2Cc%7Cd');
});
