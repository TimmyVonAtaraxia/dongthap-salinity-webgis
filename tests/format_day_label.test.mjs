import test from 'node:test';
import assert from 'node:assert/strict';
import { fmtSalinity, fmtEc, fmtTideMetres, fmtKm, fmtWind } from '../frontend/src/shared/format.js';
import { dayLabel, todayIso } from '../frontend/src/shared/day-label.js';

test('salinity keeps two decimals below 10 g/L and one from 10 g/L', () => {
  assert.equal(fmtSalinity(0.704), '0,70');
  assert.equal(fmtSalinity(9.994), '9,99');
  assert.equal(fmtSalinity(9.996), '10,0');
  assert.equal(fmtSalinity(13.632), '13,6');
  assert.equal(fmtSalinity(null), '—');
  assert.equal(fmtSalinity(NaN), '—');
});

test('EC, tide, distance and wind', () => {
  assert.equal(fmtEc(1421.875), '1.422');
  assert.equal(fmtTideMetres(256.576), '2,57');
  assert.equal(fmtKm(1.850856), '1,9');
  assert.equal(fmtWind(5.34), '5,3');
});

test('day labels name today in parentheses and then weekday + date', () => {
  const today = '2026-12-14';
  assert.equal(dayLabel('2026-12-14', today), 'Hôm nay (14/12)');
  assert.equal(dayLabel('2026-12-15', today), 'T3 15/12');
  assert.equal(dayLabel('2026-12-16', today), 'T4 16/12');
  assert.equal(dayLabel('2026-12-20', today), 'CN 20/12');
  assert.equal(dayLabel('2026-12-11', today), 'T6 11/12');
  assert.equal(dayLabel('', today), '—');
});

test('today follows Vietnam time', () => {
  assert.equal(todayIso(new Date('2026-12-13T18:00:00Z')), '2026-12-14');
});

test('system codes and catalogue locators read as words', async () => {
  const { systemLabel } = await import('../frontend/src/shared/system-label.js');
  const { sourceLocatorText } = await import('../frontend/src/shared/source-locator.js');
  assert.equal(systemLabel('CUA_TIEU_SONG_TIEN'), 'Cửa Tiểu (sông Tiền)');
  assert.equal(systemLabel(null), '—');
  assert.equal(sourceLocatorText('PDF page 2, Phụ lục III, row 1'), 'Nguồn: Danh mục cống, trang 2');
  assert.equal(sourceLocatorText('data/raw/supplied/salinity_gate_compilation/03_sluice_gates_190_and_27_verified_gis.csv:row 2'), 'Nguồn: Danh mục cống tổng hợp');
  assert.equal(sourceLocatorText('mrc_mytho_ec.csv:row 15'), 'Dữ liệu nguồn gốc');
  assert.equal(sourceLocatorText('Sổ tay trang 3'), 'Sổ tay trang 3');
});
