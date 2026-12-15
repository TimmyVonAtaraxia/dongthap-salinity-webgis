import test from 'node:test';
import assert from 'node:assert/strict';
import {
  chooseResolution, spanDays, monthRange, csvName, continuousCsvName, continuousQuery,
  formatWindDir, bucketValueLabel, seriesQuery, unitFrames, segments, defaultRange, effectiveAnchorDate,
  PERIOD_PRESETS, periodRange, plotPointerRatio, shiftRange, paginateRows,
  addDaysIso, forecastChartEnd,
} from '../frontend/src/features/station-page-model.js';

test('auto resolution follows the span and whether any chosen variable has hourly data', () => {
  assert.equal(chooseResolution(2, true), 'hour');
  assert.equal(chooseResolution(2, false), 'day');
  assert.equal(chooseResolution(62, true), 'day');
  assert.equal(chooseResolution(63, true), 'week');
  assert.equal(spanDays('2026-03-01', '2026-03-31'), 31);
});

test('month shortcut covers the whole month including leap February', () => {
  assert.deepEqual(monthRange('2026-03'), { date_from: '2026-03-01', date_to: '2026-03-31' });
  assert.equal(monthRange('2028-02').date_to, '2028-02-29');
});

test('csv name carries station, range and the resolution the server applied', () => {
  assert.equal(csvName('VAM_KENH', '2026-03-01', '2026-03-31', 'day'), 'VAM_KENH_2026-03-01_2026-03-31_day.csv');
});

test('query keeps exactly the active filter so the table, chart and csv agree', () => {
  const q = seriesQuery({ vars: ['salinity', 'tide_max'], from: '2026-03-01', to: '2026-03-31', resolution: 'auto', statistic: 'at_07h' });
  assert.equal(q, 'date_from=2026-03-01&date_to=2026-03-31&vars=salinity%2Ctide_max&resolution=auto&statistic=at_07h');
});

test('one frame per unit; a withheld variable gets no frame and is listed instead', () => {
  const result = unitFrames([
    { id: 'salinity', unit: 'g/L', withheld: false }, { id: 'ec', unit: 'mS/m', withheld: false },
    { id: 'tide_max', unit: 'cm', withheld: false }, { id: 'tide_range', unit: 'cm', withheld: false },
    { id: 'q_kratie', unit: 'm³/s', withheld: true }]);
  assert.deepEqual(result.frames.map(f => [f.unit, f.variables.map(v => v.id)]), [['g/L', ['salinity']], ['mS/m', ['ec']], ['cm', ['tide_max', 'tide_range']]]);
  assert.deepEqual(result.withheld.map(v => v.id), ['q_kratie']);
});

test('a missing day breaks the line and is marked; zero stays a real value', () => {
  const out = segments([
    { time: '2026-03-01', value: 0, status: 'OK' }, { time: '2026-03-02', value: 2, status: 'OK' },
    { time: '2026-03-03', value: null, status: 'NO_DATA' }, { time: '2026-03-04', value: 3, status: 'OK' },
    { time: '2026-03-05', value: null, status: 'WITHHELD' }]);
  assert.deepEqual(out.segments.map(s => s.map(p => p.v)), [[0, 2], [3]]);
  assert.deepEqual(out.gaps.map(g => [g.time, g.status]), [['2026-03-03', 'NO_DATA'], ['2026-03-05', 'WITHHELD']]);
});

test('default range is the 30 days ending at the requested day', () => {
  assert.deepEqual(defaultRange('2026-03-31'), { date_from: '2026-03-02', date_to: '2026-03-31' });
});

test('effectiveAnchorDate anchors stale seasonal stations to stationLast unless requestedDay is set', () => {
  assert.equal(effectiveAnchorDate({ today: '2026-12-13', stationLast: '2026-12-07' }), '2026-12-13');
  assert.equal(effectiveAnchorDate({ today: '2026-12-13', stationLast: '2026-05-27' }), '2026-05-27');
  assert.equal(effectiveAnchorDate({ requestedDay: '2026-03-15', today: '2026-12-13', stationLast: '2026-05-27' }), '2026-03-15');
});

test('continuous dataset csv name, query, wind direction and bucket labels', () => {
  assert.equal(continuousCsvName('VAM_KENH', '2025-12-07', '2026-12-06', 'month'), 'VAM_KENH_2025-12-07_2026-12-06_month_continuous.csv');
  assert.equal(continuousQuery({ from: '2026-01-01', to: '2026-03-31', resolution: 'week', statistic: 'daily_max' }), 'resolution=week&statistic=daily_max&date_from=2026-01-01&date_to=2026-03-31');
  assert.equal(formatWindDir(115), '115° (ĐN)');
  assert.equal(formatWindDir(null), '—');
  assert.equal(bucketValueLabel('month'), 'Đỉnh (Max) & TB tháng');
});

test('periodRange, shiftRange with maxDate clamp, and paginateRows for 4-layer station panel', () => {
  assert.equal(PERIOD_PRESETS.year.resolution, 'month');
  assert.equal(PERIOD_PRESETS.week.resolution, 'week');
  const yr = periodRange('year', '2026-12-09');
  assert.equal(yr.resolution, 'month');
  assert.equal(yr.date_to, '2026-12-09');
  assert.equal(spanDays(yr.date_from, yr.date_to), 365);

  const back = shiftRange('2026-11-10', '2026-12-09', -1, 'month', '2026-12-09');
  assert.equal(back.date_to, '2026-11-09');
  assert.equal(spanDays(back.date_from, back.date_to), 30);

  const fwdClamped = shiftRange('2026-11-10', '2026-12-09', 1, 'month', '2026-12-09');
  assert.equal(fwdClamped.date_to, '2026-12-09');
  assert.equal(fwdClamped.date_from, '2026-11-10');

  const sample = Array.from({ length: 60 }, (_, i) => ({ id: i + 1 }));
  const p2 = paginateRows(sample, 2, 25);
  assert.equal(p2.totalPages, 3);
  assert.equal(p2.startIndex, 26);
  assert.equal(p2.endIndex, 50);
  assert.equal(p2.items[0].id, 26);
  const pOver = paginateRows(sample, 99, 25);
  assert.equal(pOver.page, 3);
  assert.equal(pOver.items.length, 10);
});

test('plotPointerRatio maps pointer on letterboxed SVG plot rect accurately to [0, 1]', () => {
  const plotRect = { left: 220, right: 1020, top: 40, bottom: 320, width: 800 };
  assert.equal(plotPointerRatio(620, 150, plotRect), 0.5);
  assert.equal(plotPointerRatio(1020, 150, plotRect), 1);
  assert.equal(plotPointerRatio(1030, 150, plotRect), 1);
  assert.equal(plotPointerRatio(210, 150, plotRect), 0);
  assert.equal(plotPointerRatio(1040, 150, plotRect), null);
});

test('forecastChartEnd extends live station range to today + 7d and keeps stale historical last day', () => {
  assert.equal(addDaysIso('2026-12-15', 7), '2026-12-22');
  assert.equal(forecastChartEnd({ anchorToday: '2026-12-15', liveToday: '2026-12-15' }), '2026-12-22');
  assert.equal(forecastChartEnd({ anchorToday: '2026-12-16', liveToday: '2026-12-15' }), '2026-12-22');
  assert.equal(forecastChartEnd({ anchorToday: '2026-05-27', liveToday: '2026-12-15' }), '2026-05-27');
});
