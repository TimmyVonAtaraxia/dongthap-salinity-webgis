import test from 'node:test';
import assert from 'node:assert/strict';
import { salinityItems, headline, conclusion, measuredText } from '../frontend/src/features/station-drawer.js';
import { tideLabel } from '../frontend/src/features/tide-layer.js';

const series = { variables: [{ id: 'salinity', points: [{ time: '2026-12-10', value: 9.8, status: 'OK' }, { time: '2026-12-11', value: 10.2, status: 'OK' }] }] };
const forecast = { origin: '2026-12-11', days: [{ date: '2026-12-12', value: 8.2, source: 'MODEL' }, { date: '2026-12-13', value: 10.2, source: 'PERSISTENCE' }, { date: '2026-12-15', value: 8, source: 'MODEL' }] };

test('drawer joins measured days with forecast days and marks held readings', () => {
  const items = salinityItems(series, forecast, '2026-12-11');
  assert.deepEqual(items.map(i => [i.x.slice(8), i.style]), [['10', 'solid'], ['11', 'solid'], ['12', 'dashed'], ['13', 'held'], ['15', 'dashed']]);
});

test('viewing a forecast day keeps every forecast day after the issue date', () => {
  const items = salinityItems(series, forecast, '2026-12-13');
  assert.deepEqual(items.slice(-3).map(i => i.x.slice(8)), ['12', '13', '15']);
});

test('a day before the forecast origin gets no forecast', () => {
  assert.ok(salinityItems(series, forecast, '2026-12-10').every(i => i.style === 'solid'));
});

test('tide label shows direction for staff and only the daily high for guests', () => {
  assert.equal(tideLabel({ name: 'Cửa Tiểu', value_m: 1.85, rising: true }, true), 'Cửa Tiểu ↑ 1,85 m');
  assert.equal(tideLabel({ name: 'Cửa Đại', value_m: -0.4, rising: false }, true), 'Cửa Đại ↓ -0,40 m');
  assert.equal(tideLabel({ name: 'Hàm Luông', max_m: 1.2 }, false), 'Hàm Luông · cao 1,20 m');
});

test('headline pairs the newest measurement with the forecast for the viewed day', () => {
  const now = headline(series, forecast, '2026-12-13');
  assert.ok(now.measured.day <= forecast.origin);
  assert.ok(now.forecast.day >= '2026-12-13');
  assert.equal(headline(series, forecast, '2026-12-10').forecast, null);
});

test('the card says one conclusion for the level and when it was measured', () => {
  assert.equal(conclusion('safe'), 'Chưa mặn');
  assert.equal(conclusion('caution'), 'Đã nhiễm mặn');
  assert.equal(conclusion('risk'), 'Mặn cao');
  assert.equal(measuredText('2026-12-16', 'at_07h', '2026-12-16'), 'Đo lúc 07h hôm nay');
  assert.equal(measuredText('2026-12-14', 'daily_max_2peaks', '2026-12-16'), 'Đo ngày 14/12');
});
