import test from 'node:test';
import assert from 'node:assert/strict';
import { splitSeries, stationMatches, splitByGap, seasonRange } from '../frontend/src/features/station-research-model.js';

const row = (day, time, value, statistic = 'instantaneous_2hourly') => ({ day, observation_time_local: time, value_native: value, value_ec_mS_m_in_ec_unified: null, unit_native: 'g/L', statistic });

test('a two-hourly series is cut at every gap and never bridges it', () => {
  const { segments, unit } = splitSeries([row('2000-02-01', '01:00', 1), row('2000-02-01', '03:00', 2), row('2000-02-01', '07:00', 3), row('2000-02-06', '01:00', 4)]);
  assert.deepEqual(segments.map(s => s.length), [2, 1, 1]);
  assert.equal(unit, 'g/L');
});

test('period maxima are separate points and statistics are not joined', () => {
  const rows = [row('2021-01-10', '', 1, 'period_max'), row('2021-01-20', '', 2, 'period_max'), row('2021-01-21', '', 3, 'tidal_peak_am')];
  assert.equal(splitSeries(rows).segments.length, 3);
});

test('Dong Thap scope keeps inside and neighbouring stations and search ignores accents', () => {
  const station = (province, branch = 'Sông Tiền') => ({ name: 'Hòa Định', station_id: 'HOADINH', branch, location: province ? { province } : null });
  assert.equal(stationMatches(station('INSIDE'), { scope: 'dongthap', text: 'hoa dinh' }), true);
  assert.equal(stationMatches(station('NEAR'), { scope: 'dongthap' }), true);
  assert.equal(stationMatches(station('OUTSIDE'), { scope: 'dongthap' }), false);
  assert.equal(stationMatches(station(null, 'Sông Hậu'), { scope: 'dongthap' }), false);
  assert.equal(stationMatches(station('OUTSIDE'), { scope: 'all', branch: 'Hàm Luông' }), false);
});

test('source times with seconds are read and an unreadable time does not break the chart', () => {
  const { segments } = splitSeries([row('1996-02-01', '01:00:00', 1), row('1996-02-01', '03:00:00', 2), row('1996-02-01', 'khong ro', 3)]);
  assert.equal(segments.flat().length, 3);
});

test('synchronised series are cut at gaps according to their own resolution', () => {
  const sizes = (points, resolution) => splitByGap(points, resolution).map(s => s.length);
  assert.deepEqual(sizes([['2000-02-01T01:00', 1], ['2000-02-01T03:00', 2], ['2000-02-01T07:00', 3]], '2h'), [2, 1]);
  assert.deepEqual(sizes([['2000-02-01T01:00', 1], ['2000-02-01T02:00', 2], ['2000-02-01T05:00', 3]], 'hourly'), [2, 1]);
  assert.deepEqual(sizes([['2000-02-01', 1], ['2000-02-02', 2], ['2000-02-04', 3]], 'daily'), [2, 1]);
});

test('a dry season spans January to July of one year', () => {
  assert.deepEqual(seasonRange(2016), { date_from: '2016-01-01', date_to: '2016-07-31' });
});

test('map counter is computed from the catalogue, the current scope and the selected date', async () => {
  const { mapCounts } = await import('../frontend/src/features/station-research-model.js');
  const all = [{ location: {} }, { location: {} }, { location: null }];
  assert.equal(mapCounts(all, all.slice(1), null), '1 trạm hiển thị · chế độ tháng (chọn "Ngày" để xem neo)');
  const frame = { observation_date: '2026-03-10', daily_station_observations: [{}, {}], routes: [{ n_anchors: 2 }] };
  assert.equal(mapCounts(all, all, frame), '2 trạm hiển thị · 2 neo thực đo · 0 neo mô hình · 2 neo nội suy · 2 trạm có thực đo, 0 có giá trị mô hình');
  const counts = { observed_anchors: 6, model_anchors: 8, total_anchors: 14, observed_stations: 9, model_stations: 20 };
  assert.ok(mapCounts(all, all, { ...frame, counts }).includes('6 neo thực đo · 8 neo mô hình · 14 neo nội suy'));
});
