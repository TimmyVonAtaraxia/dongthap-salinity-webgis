import test from 'node:test';
import assert from 'node:assert/strict';
import { cellClass, filterYears } from '../frontend/src/features/hydro/availability-panel.js';
import { layerRows } from '../frontend/src/features/hydro/salinity-link-panel.js';

test('availability cell colour encodes presence by kind only, never magnitude across units', () => {
  assert.equal(cellClass('HullQ_unique_hours_all_stations', 43800), cellClass('HullQ_unique_hours_all_stations', 1));
  assert.equal(cellClass('GTSM_v3_point_hours(14 pts x 2 vars)', 5), 'has-model');
  assert.equal(cellClass('Bathymetry_Hull_2018_single_beam', 1), 'has-surv');
  assert.equal(cellClass('HullWL_hours_all_stations', 0), 'none');
  assert.equal(cellClass('HullWL_hours_all_stations', null), 'none');
});
test('year filter keeps range and the hydrology-only switch', () => {
  const rows = [{ year: 2015, HullQ_unique_hours_all_stations: 0 }, { year: 2016, HullQ_unique_hours_all_stations: 5 }, { year: 2025, HullQ_unique_hours_all_stations: 0 }];
  assert.deepEqual(filterYears(rows, { from: 2010, to: 2026, onlyHydro: false }).map(r => r.year), [2015, 2016, 2025]);
  assert.deepEqual(filterYears(rows, { from: 2010, to: 2026, onlyHydro: true }).map(r => r.year), [2016]);
  assert.deepEqual(filterYears(rows, { from: 2016, to: 2016, onlyHydro: false }).map(r => r.year), [2016]);
});
test('a layer without data produces no value rows (the card shows the reason instead)', () => {
  assert.deepEqual(layerRows('tide', { status: 'NO_DATA', reason: 'x' }), []);
  assert.deepEqual(layerRows('bed_2018', { status: 'NO_DATA' }), []);
});
test('layer rows carry units, limits and the fixed wording about discharge sign and spacing limit', () => {
  const q = layerRows('upstream_discharge', { status: 'OK', station: 'Tân Châu', mean_m3s: 8000, min_m3s: -100, max_m3s: 9000, negative_hours: 5, hours: 24 });
  assert.ok(q.some(([k, v]) => /Số giờ âm/.test(k) && /không diễn giải là dòng ngược/.test(v)));
  const a = layerRows('anchors', { status: 'OK', policy_label: 'RESEARCH', n_anchors: 2, anchor_spacing_km: [0.65], max_anchor_spacing_km: 20 });
  assert.ok(a.some(([k, v]) => /Giới hạn/.test(k) && /chưa hiệu chuẩn/.test(v)));
  const t = layerRows('tide', { status: 'OK', source: 'FES2022b', tide_range_m: 2.1, spring_neap_class: 'TRUNG_GIAN', year_spring_mean_m: 4, year_neap_mean_m: 2, surge_mean_m: null, time_basis: 'UTC+7', point: 'FES_CUA_TIEU', point_note: 'không phải quan trắc' });
  assert.ok(t.some(([k, v]) => /Nước dâng/.test(k) && v === '—'));
});
