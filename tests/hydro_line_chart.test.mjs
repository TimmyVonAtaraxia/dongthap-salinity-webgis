import test from 'node:test';
import assert from 'node:assert/strict';
import { demean, linearFit, nearestIndex, niceTicks, pathSegments } from '../frontend/src/features/hydro/line-chart.js';
import { seriesForChart } from '../frontend/src/features/hydro/coastal-panel.js';
import { harmonicItems } from '../frontend/src/features/hydro/propagation-panel.js';

test('line paths break at missing values: gaps are never bridged', () => {
  const segs = pathSegments([0, 1, 2, 3, 4], [1, 2, null, 4, 5], x => x * 10, y => y);
  assert.equal(segs.length, 2);
  assert.ok(segs[0].startsWith('M0.0,1.0') && segs[1].startsWith('M30.0,4.0'));
  assert.deepEqual(pathSegments([0, 1], [null, undefined], x => x, y => y), []);
});
test('demean ignores nulls and keeps them null', () => {
  assert.deepEqual(demean([1, null, 3]), [-1, null, 1]);
  assert.deepEqual(demean([null, null]), [null, null]);
});
test('ticks, nearest index and linear fit', () => {
  assert.deepEqual(niceTicks(0, 10, 5), [0, 2, 4, 6, 8, 10]);
  assert.equal(nearestIndex([0, 10, 20, 30], 14), 1);
  assert.equal(nearestIndex([0, 10, 20, 30], 26), 3);
  const fit = linearFit([0, 1, 2, 3], [1, 3, 5, 7]);
  assert.ok(Math.abs(fit.a - 1) < 1e-9 && Math.abs(fit.b - 2) < 1e-9);
});
test('coastal chart: anomaly mode demeans every series; observed overlay is always anomaly; FES only when paired', () => {
  const data = { total_water_level_m: [1, 2, 3], tide_only_m: [1, 2, 3], fes_tide_m: [0, 1, 2], observed_hull_vungtau_m: [5, 6, 7], observed_distance_km: 19.1 };
  const anomaly = seriesForChart(data, { anomaly: true, show: { twl: true, tide: true, fes: true, obs: true } });
  assert.equal(anomaly.length, 4);
  assert.deepEqual(anomaly[0].values, [-1, 0, 1]);
  const raw = seriesForChart(data, { anomaly: false, show: { twl: true, tide: false, fes: true, obs: true } });
  assert.deepEqual(raw[0].values, [1, 2, 3]);
  assert.deepEqual(raw.at(-1).values, [-1, 0, 1]);      // observed datum is unknown: never shown raw
  const noFes = seriesForChart({ ...data, fes_tide_m: null, observed_hull_vungtau_m: null }, { anomaly: true, show: { twl: true, tide: true, fes: true, obs: true } });
  assert.equal(noFes.length, 2);
  assert.ok(raw.every(s => s.name && s.color));
});
test('harmonic items skip the reference station and label ratio CI as amplitude CI over a fixed reference', () => {
  const rows = [
    { station: 'Vungtau', label: 'Vũng Tàu', constituent: 'M2', amp_ratio_to_ref: 1, amp_ci_lo: .8, amp_ci_hi: .8, ref_amplitude_m: .8 },
    { station: 'Mythuan', label: 'Mỹ Thuận', constituent: 'M2', amp_ratio_to_ref: .9, amp_ci_lo: .70, amp_ci_hi: .74, ref_amplitude_m: .8, phase_lag_h_vs_ref: 2.7, lag_ci_lo: 2.6, lag_ci_hi: 2.8, _y: 2016 },
    { station: 'Mythuan', label: 'Mỹ Thuận', constituent: 'S2', amp_ratio_to_ref: .7, amp_ci_lo: 0, amp_ci_hi: 0, ref_amplitude_m: .3, _y: 2016 },
    { station: null, label: 'GTSM', constituent: 'M2' },
  ];
  const ratio = harmonicItems(rows, { constituent: 'M2', measure: 'ratio', groupOf: r => String(r._y), colorOf: () => '#000' });
  assert.equal(ratio.length, 1);
  assert.equal(ratio[0].value, .9);
  assert.ok(Math.abs(ratio[0].lo - .875) < 1e-9 && Math.abs(ratio[0].hi - .925) < 1e-9);
  const lag = harmonicItems(rows, { constituent: 'M2', measure: 'lag', groupOf: r => String(r._y), colorOf: () => '#000' });
  assert.deepEqual([lag[0].value, lag[0].lo, lag[0].hi], [2.7, 2.6, 2.8]);
});
