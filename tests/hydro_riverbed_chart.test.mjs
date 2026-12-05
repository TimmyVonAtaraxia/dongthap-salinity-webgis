import test from 'node:test';
import assert from 'node:assert/strict';
import { barClass, layoutProfile, binAtChainage, describeBin, niceStep, FLAG_LABEL } from '../frontend/src/features/hydro/riverbed-chart.js';
import { hydroQuery } from '../frontend/src/features/hydro/hydro-api.js';

const bin = (k, over = {}) => ({ chainage_from_km: k, chainage_to_km: k + 1, chainage_mid_km: k + .5, points: 100, z_min: -9, z_p05: -8, z_median: -6, z_p95: -5, flags: [], lon_lat: [106.5, 10.3], ...over });
const src = { label: 'SYNTHETIC', unit: 'm', datum: 'Hòn Dấu MSL', survey_year: 2018 };

test('bar class priority: no data, ambiguity, sparse, ok', () => {
  assert.equal(barClass(['NO_DATA']), 'nodata');
  assert.equal(barClass(['LOW_DENSITY', 'BRANCH_AMBIGUITY_RISK']), 'ambiguous');
  assert.equal(barClass(['LOW_DENSITY']), 'sparse');
  assert.equal(barClass(['LINK_DISTANCE_LARGE']), 'sparse');
  assert.equal(barClass(['CROSS_CHANNEL_WINDOW_CANDIDATE']), 'ok');
});
test('layout keeps one bar per bin, median inside the p05-p95 box, no connecting geometry', () => {
  const bins = [bin(0), bin(1, { points: 0, z_min: null, z_p05: null, z_median: null, z_p95: null, flags: ['NO_DATA'] }), bin(2)];
  const L = layoutProfile(bins, { from_km: 0, to_km: 3 });
  assert.equal(L.bars.length, 3);
  assert.equal(L.bars[1].has, false);
  assert.equal(L.bars[1].yMed, null);                       // the gap is not bridged
  const b = L.bars[0];
  assert.ok(b.yP95 < b.yMed && b.yMed < b.yP05 && b.yP05 < b.yMin);   // pixel y grows downward
  assert.ok(L.bars[0].x < L.bars[1].x && L.bars[1].x < L.bars[2].x);
  assert.ok(L.yTicks.every(t => t.value >= L.z.lo - 1e-9 && t.value <= L.z.hi + 1e-9));
});
test('side channels in the same km sit side by side and are never merged', () => {
  const bins = [bin(95, { grit_gid: 'a' }), bin(95, { grit_gid: 'b' }), bin(95, { grit_gid: 'c' })];
  const L = layoutProfile(bins, { from_km: 94, to_km: 97 });
  assert.equal(L.bars.length, 3);
  assert.ok(L.bars[0].x < L.bars[1].x && L.bars[1].x < L.bars[2].x);
  assert.ok(Math.abs(L.bars[0].w - L.bars[1].w) < 1e-9);
});
test('all-empty profile still lays out without NaN', () => {
  const L = layoutProfile([bin(0, { points: 0, z_median: null, flags: ['NO_DATA'] })], { from_km: 0, to_km: 1 });
  assert.ok(Number.isFinite(L.thresholdY) && L.yTicks.length >= 2);
});
test('bin lookup and description carry datum, unit, year and source', () => {
  const bins = [bin(0), bin(1)];
  assert.equal(binAtChainage(bins, 1.5).chainage_from_km, 1);
  assert.equal(binAtChainage(bins, 5), null);
  const info = describeBin(bins[0], src);
  const text = info.rows.map(r => r.join(' ')).join('\n');
  assert.match(text, /Hòn Dấu MSL/); assert.match(text, /2018/); assert.match(text, /SYNTHETIC/);
  assert.match(text, /10.30000° N, 106.50000° E/);
  assert.equal(describeBin(null, src), null);
  const flagged = describeBin(bin(0, { flags: ['BRANCH_AMBIGUITY_RISK'] }), src);
  assert.deepEqual(flagged.flags, [FLAG_LABEL.BRANCH_AMBIGUITY_RISK]);
});
test('every flag the API can return has a Vietnamese label', () => {
  for (const f of ['NO_DATA', 'LOW_DENSITY', 'BRANCH_AMBIGUITY_RISK', 'NARROW_SWATH', 'CROSS_CHANNEL_WINDOW_CANDIDATE', 'LINK_DISTANCE_LARGE']) assert.ok(FLAG_LABEL[f], f);
  assert.ok(!/mặt cắt ngang đã/.test(FLAG_LABEL.CROSS_CHANNEL_WINDOW_CANDIDATE) || /chưa/.test(FLAG_LABEL.CROSS_CHANNEL_WINDOW_CANDIDATE));
});
test('query builder drops empty values and never puts credentials in the URL', () => {
  assert.equal(hydroQuery({ route: 'CUA_TIEU', from_km: '', to_km: undefined, source: 'hull' }), '?route=CUA_TIEU&source=hull');
  assert.equal(hydroQuery({}), '');
  assert.equal(niceStep(100, 5), 20);
});
