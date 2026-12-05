import test from 'node:test';
import assert from 'node:assert/strict';
import { dailyProfileData } from '../frontend/src/features/river-profile.js';
import { compareScale } from '../frontend/src/features/compare-chart.js';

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
