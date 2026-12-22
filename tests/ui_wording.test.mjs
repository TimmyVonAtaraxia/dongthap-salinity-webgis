import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import { HELP } from '../frontend/src/content/help-vi.js';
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

test('citizen map help guide has 3 illustrated steps and zero technical jargon', () => {
  const guide = HELP.observations;
  assert.equal(guide.steps.length, 3);
  for (const step of guide.steps) assert.match(step.svg, /<svg/);
  const text = [guide.title, guide.lead, guide.note, ...guide.steps.map(s => `${s.title} ${s.text}`), ...guide.legend.map(([, l]) => l)].join(' ');
  for (const jargon of [/\bEC\b/, /mS\/m/, /\bRF\b/, /Kho dữ liệu/, /Mô hình/, /chainage/i]) {
    assert.doesNotMatch(text, jargon);
  }
});

test('raw EC table and gate JSON templates stay hidden for guests', () => {
  const html = read('workspace.html');
  assert.match(html, /id="approvedFieldMeasurementsPanel"[^>]*data-visible-for-roles="FIELD_STAFF INSPECTOR"/);
  assert.match(html, /id="gateTemplatesHost"[^>]*data-visible-for-roles="FIELD_STAFF INSPECTOR"/);
});

test('simple-panel collapse toggle and horizontal raster checkbox styles are present', () => {
  const css = read('src/styles/simulation.css');
  assert.match(css, /\.simple-panel\.is-collapsed\b/);
  assert.match(css, /\.simple-panel\s+\.simple-raster-toggle\s*\{[^}]*flex-direction:\s*row\b/);
});

test('requested clean-up: no SIWRR disclaimer, no header DB check button, separate greeting, complete overview', () => {
  const mapSimple = read('src/features/map-simple.js');
  assert.doesNotMatch(mapSimple, /SIWRR/);
  assert.doesNotMatch(mapSimple, /Màu trong kênh là số ước tính/);

  const workspaceJs = read('src/app/workspace.js');
  assert.doesNotMatch(workspaceJs, /bindDatabaseCheck/);

  const loginPanel = read('src/auth/login-panel.js');
  assert.match(loginPanel, /Chào mừng,/);
  assert.match(loginPanel, /trigger\.textContent = user \? 'Đăng xuất' : 'Đăng nhập'/);

  const html = read('workspace.html');
  const overviewMatch = html.match(/<section id="overview"[\s\S]*?<\/section>/);
  assert.ok(overviewMatch);
  const overview = overviewMatch[0];
  for (const link of ['#observations', '#gates', '#data-explorer', '#model']) {
    assert.ok(overview.includes(`href="${link}"`), `overview should link to ${link}`);
  }
});

test('brand name uses exact casing "Con nước sông Tiền" across entry pages and navigation', () => {
  for (const file of ['workspace.html', 'station.html', 'index.html', 'research.html', 'src/app/navigation.js']) {
    const content = read(file);
    assert.match(content, /Con nước sông Tiền/, `${file} should use "Con nước sông Tiền"`);
    assert.doesNotMatch(content, /Con Nước Sông Tiền/, `${file} should not use old casing`);
  }
});

test('field intake and inspector-only bulletin sync live in the new tab and gate drafts are removed', () => {
  const html = read('workspace.html');
  assert.match(html, /href="#field-intake"[^>]*data-visible-for-roles="FIELD_STAFF INSPECTOR"/);
  assert.match(html, /id="field-intake"[^>]*data-visible-for-roles="FIELD_STAFF INSPECTOR"/);
  assert.match(html, /id="liveBulletinPanel"[^>]*data-visible-for-roles="INSPECTOR"/);
  assert.doesNotMatch(html, /id="openLiveBulletinBtn"/);
  assert.doesNotMatch(html, /id="gateDraftsHost"/);
  assert.doesNotMatch(html, /Phiếu đo EC thực địa|Phiếu EC thực địa/);
});
