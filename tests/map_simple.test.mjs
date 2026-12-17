// Việc 6 and 7: freshness line, day buttons and the one-sentence reading of a place.
import test from 'node:test';
import assert from 'node:assert/strict';
import { dayChoices, freshnessText, placeSentence } from '../frontend/src/shared/map-simple-text.js';

const thresholds = { open_below_ec: 156.25, close_above_ec: 625 };
const station = (name, lon, lat, ec) => ({ name, coordinate: [lon, lat], ec_mS_m: ec });

test('day buttons start today in Vietnam time and cover seven days', () => {
  const days = dayChoices(new Date('2026-12-15T18:00:00Z'));   // already 16/12 in Vietnam
  assert.equal(days.length, 7);
  assert.deepEqual(days.slice(0, 3).map(d => [d.day, d.label]), [
    ['2026-12-16', 'Hôm nay 16/12'], ['2026-12-17', 'Ngày mai 17/12'], ['2026-12-18', '18/12']]);
});

test('freshness line names the time and station count, and appends collected time when present', () => {
  assert.equal(freshnessText({ date: '2026-12-16', time: '07:00', stations: 8 }), 'Số đo mới nhất: 07h ngày 16/12, 8 trạm');
  assert.equal(
    freshnessText({ date: '2026-12-16', time: '07:00', stations: 8, collected_at_utc: '2026-12-16T02:05:00Z' }),
    'Số đo mới nhất: 07h ngày 16/12, 8 trạm · Thu thập 09:05',
  );
  assert.equal(freshnessText({ date: null }), 'Chưa có số đo mới');
});

test('a place takes the level of the nearest station within 5 km, never a farther one', () => {
  const near = station('Gần', 106.70, 10.30, 328.125), far = station('Xa', 106.90, 10.30, 900);
  assert.equal(placeSentence([106.71, 10.30], [far, near], thresholds),
    'Ước tính độ mặn nước gần vị trí này: mặn nhẹ, 2,1 g/L (theo trạm Gần, cách 1,1 km).');
  assert.equal(placeSentence([106.20, 10.30], [near, far], thresholds), 'Chưa có trạm gần đây.');
  assert.equal(placeSentence([106.70, 10.30], [station('Trống', 106.70, 10.30, null)], thresholds), 'Chưa có trạm gần đây.');
});
