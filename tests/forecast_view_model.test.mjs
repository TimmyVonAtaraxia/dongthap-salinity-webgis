import test from 'node:test';
import assert from 'node:assert/strict';
import { configStatus, horizonLabel, improvementOver, improvementTone, missingBadges, missingByConfigBadges } from '../frontend/src/features/forecast-view-model.js';
import { chartModel, findGaps, niceTicks, nearestIndex, timeTicks } from '../frontend/src/features/forecast-chart.js';

test('horizon is written D + x', () => { assert.equal(horizonLabel(1), 'D + 1'); assert.equal(horizonLabel(7), 'D + 7'); });
test('raw variable codes become business badges, in fixed order, none dropped', () => {
  const badges = missingBadges(['rain1', 'y0', 'q1', 'research_route_and_chainage', 'weird']);
  assert.deepEqual(badges.map(b => b.key), ['salinity', 'hydro', 'meteo', 'spatial', 'other']);
  assert.equal(badges[0].label, 'Thiếu số đo mặn hiện tại');
  assert.equal(badges[2].tone, 'wait');
});
test('configs with the same badges are merged and keep their raw codes for the detail button', () => {
  const merged = missingByConfigBadges({ M1: ['y0'], M2: ['y0', 'q1'], M3: ['y0', 'q1'] });
  assert.deepEqual(merged.map(m => m.configs), [['M1'], ['M2', 'M3']]);
  assert.deepEqual(merged[1].codes, ['y0', 'q1']);
});
test('configuration status: green only when nothing is missing, red when ERA5 is needed, yellow for daily data', () => {
  const rec = m => ({ missing_by_config: m });
  assert.equal(configStatus('M1', [rec({ M1: [] })]).tone, 'ok');
  assert.equal(configStatus('M1', [rec({ M1: ['y0'] })]).tone, 'wait');
  assert.equal(configStatus('M2', [rec({ M2: ['y0', 'q1'] })]).tone, 'wait');
  const red = configStatus('M3', [rec({ M3: ['y0', 'rain1'] })]);
  assert.equal(red.tone, 'bad'); assert.match(red.label, /ERA5/);
  assert.equal(configStatus('M3', []).tone, 'muted');
});
test('improvement tone: negative red, positive green, missing neutral; zero baseline gives null', () => {
  assert.equal(improvementTone(-18.33), 'bad'); assert.equal(improvementTone(4), 'ok'); assert.equal(improvementTone(null), 'muted');
  assert.equal(improvementOver(0.5, 0.4) < 0, true); assert.equal(improvementOver(0.3, 0.4) > 0, true); assert.equal(improvementOver(1, 0), null);
});
test('chart scale: at most 5 round ticks, the 4 g/L reference is always inside, dates are not shifted', () => {
  const ticks = niceTicks(7.4, 5); assert.ok(ticks.length <= 5 && ticks[0] === 0 && ticks.at(-1) >= 7.4);
  const m = chartModel([['2026-01-01', 1, 1.5], ['2026-01-03', 2, 2.5]]);
  assert.ok(m.top >= 4); assert.equal(m.rows[0][0], '2026-01-01');
  assert.ok(m.x(m.t1) > m.x(m.t0));
  assert.equal(chartModel([]), null);
});
test('gaps longer than 1.5 days are found; x ticks are few; nearest index picks the closest day', () => {
  const day = 86_400_000;
  assert.deepEqual(findGaps([0, day, 5 * day, 6 * day]), [[1, 2]]);
  assert.ok(timeTicks(0, 400 * day, 6).length === 6);
  assert.equal(nearestIndex([0, day, 5 * day], 4 * day), 2);
});
