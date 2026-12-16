import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import { stationOptionLabel } from '../frontend/src/features/map-reading.js';

const read = path => fs.readFileSync(new URL(`../frontend/${path}`, import.meta.url), 'utf8');

// Static guest markup: whatever is not gated to staff roles, with tags removed. mS/m is left to the map clean-up (việc 7).
function guestText(html) {
  return html
    .replace(/<style[\s\S]*?<\/style>/g, ' ')
    .replace(/<(section|aside|details|a|button)\b[^>]*data-visible-for-roles="FIELD_STAFF INSPECTOR"[\s\S]*?<\/\1>/g, ' ')
    .replace(/<[^>]+>/g, ' ');
}

test('guest markup carries no model or engineering jargon', () => {
  const text = guestText(read('workspace.html'));
  for (const word of [/\bRF\b/, /\bMLP\b/, /persistence/i, /chainage/i, /tái dựng/i]) assert.doesNotMatch(text, word);
});

test('menu and screen names are the plain ones', () => {
  const html = read('workspace.html');
  for (const name of ['Bản đồ mặn', 'Quản lý cống']) assert.match(html, new RegExp(`<span>${name}</span>`));
  assert.doesNotMatch(html, /<span>(Quan trắc|Hồ sơ cống)<\/span>/);
  assert.doesNotMatch(html, /cần đóng cống/);
});

test('station option shows the station name only', () => {
  assert.equal(stationOptionLabel({ station_id: 'VAM_KENH', name: 'Vàm Kênh', branch: 'Cửa Tiểu', has_rf: true, has_intraday_2h: true }), 'Vàm Kênh');
});
