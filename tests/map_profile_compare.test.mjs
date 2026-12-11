import test from 'node:test';
import assert from 'node:assert/strict';
import { dailyProfileData } from '../frontend/src/features/river-profile.js';
import { compareScale, compareStats } from '../frontend/src/features/compare-chart.js';

test('the day profile keeps anchor basis and never invents a withheld value', () => {
  const frame = { observation_date: '2026-04-10', routes: [{ route_id: 'S', label: 'Cửa Tiểu', anchors: [
    { station: 'A', chainage_km: 2, ec_mS_m: 1000, value_basis: 'OBSERVED' }, { station: 'B', chainage_km: 9, ec_mS_m: null, value_basis: 'MODEL' }] }, { route_id: 'X', anchors: [] }],
  strict_segments: [{ properties: { system: 'S', chainage_km: 5, ec_mS_m: null, left_anchor: { station: 'A' }, right_anchor: { station: 'B' } } }] };
  const data = dailyProfileData(frame, 'salinity');
  assert.equal(data.systems.length, 1);
  assert.equal(data.unit, 'g/L');
  assert.equal(data.systems[0].anchors[0].value, 6.4);
  assert.equal(data.systems[0].anchors[1].value, null);
  assert.equal(data.systems[0].anchors[1].basis, 'MODEL');
  assert.equal(data.systems[0].pieces[0].value, null);
});

test('the comparison chart is absent when every series is withheld', () => {
  assert.equal(compareScale({ observed: [], model_on_observed_days: [], hindcast_on_missing_days: [] }), null);
  const scale = compareScale({ observed: [['2026-01-01', 2]], hindcast_on_missing_days: [['2026-01-03', 4]] });
  assert.equal(scale.top, 4);
  assert.ok(scale.x('2026-01-03') > scale.x('2026-01-01'));
});

test('compareStats summarizes peaks, threshold days, paired MAE and withheld model state', () => {
  const guest = compareStats({
    observed: [['2026-01-01', 0.5], ['2026-01-02', 1.5], ['2026-01-03', 4.6]],
    model_on_observed_days: [],
    hindcast_on_missing_days: [],
    counts: { observed: 3, model_on_observed_days: 3, hindcast_on_missing_days: 2 },
  });
  assert.equal(guest.obsCount, 3);
  assert.equal(guest.obsMax, 4.6);
  assert.equal(guest.obsMaxDate, '2026-01-03');
  assert.equal(guest.daysGe1, 2);
  assert.equal(guest.daysGe4, 1);
  assert.equal(guest.pairedN, 0);
  assert.equal(guest.modelWithheld, true);

  const internal = compareStats({
    observed: [['2026-01-01', 1.0], ['2026-01-02', 5.0]],
    model_on_observed_days: [['2026-01-01', 1.4], ['2026-01-02', 4.2]],
    hindcast_on_missing_days: [['2026-01-04', 2.0]],
    counts: { observed: 2, model_on_observed_days: 2, hindcast_on_missing_days: 1 },
  });
  assert.equal(internal.modelWithheld, false);
  assert.equal(internal.pairedN, 2);
  assert.ok(Math.abs(internal.mae - 0.6) < 1e-9);
  assert.ok(Math.abs(internal.bias - (-0.2)) < 1e-9);
});
