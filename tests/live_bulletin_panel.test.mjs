import assert from 'node:assert/strict';
import test from 'node:test';
import { createLiveBulletinPanel } from '../frontend/src/features/live-bulletin-panel.js';

class FakeElement extends EventTarget {
  children = [];
  dataset = {};
  checked = false;
  disabled = false;
  hidden = false;
  rows = 0;
  value = '';
  files = [];
  attributes = {};
  _text = '';
  constructor(tag) { super(); this.tagName = String(tag || 'div').toUpperCase(); }
  set textContent(v) { this._text = String(v ?? ''); this.children = []; }
  get textContent() { return `${this._text} ${this.children.map(c => c.textContent).join(' ')}`.trim(); }
  setAttribute(k, v) { this.attributes[k] = String(v); }
  append(...items) {
    for (const item of items) {
      if (item && typeof item === 'object') this.children.push(item);
    }
  }
  replaceChildren(...items) {
    this._text = '';
    this.children = [];
    this.append(...items);
  }
}

function makeHarness(t, role, api) {
  const prevDoc = globalThis.document;
  const doc = {
    createElement: tag => new FakeElement(tag),
    createTextNode: txt => {
      const node = new FakeElement('#text');
      node.textContent = txt;
      return node;
    },
  };
  globalThis.document = doc;
  const host = new FakeElement('div');
  const win = new EventTarget();
  const events = [];
  win.addEventListener('workspace:live-bulletins-updated', e => events.push(e.detail));
  const panel = createLiveBulletinPanel(host, role, { api, doc, win });
  t.after(() => { panel.destroy(); globalThis.document = prevDoc; });
  const all = (root = host) => [root, ...root.children.flatMap(c => all(c))];
  const byId = id => all().find(el => el.id === id);
  return { host, panel, win, events, byId };
}

test('live bulletin panel renders empty and makes zero API calls for PUBLIC and FIELD_STAFF roles', async t => {
  let called = 0;
  for (const role of ['PUBLIC', 'FIELD_STAFF']) {
    const h = makeHarness(t, role, async () => { called += 1; return {}; });
    await h.panel.ready;
    assert.equal(called, 0, `${role} should not call live-bulletins API`);
    assert.equal(h.host.children.length, 0, `${role} should not see bulletin sync panel`);
  }
});

test('inspector loads live status, triggers 1-click sync, and commits manual preview without old hints', async t => {
  const calls = [];
  const api = async (path, options = {}) => {
    calls.push([options.method || 'GET', path, options.body]);
    if (path.endsWith('/status')) {
      return { latest_observation_date: '2026-12-11', age_days: 4, station_count: 8, row_count: 860 };
    }
    if (path.endsWith('/sync')) {
      return {
        fetched_articles: 2,
        added_rows: 16,
        new_dates: ['2026-12-12', '2026-12-13'],
        status: { latest_observation_date: '2026-12-13', age_days: 2, station_count: 8, row_count: 876 },
      };
    }
    if (path.endsWith('/preview')) {
      return {
        report_date: '2026-12-15',
        count: 1,
        warnings: [],
        rows: [{ station: 'VAM_KENH', station_label: 'Vàm Kênh', observation_date: '2026-12-15', aggregation: 'spot_07h', value_g_l: 8.9, ec_mS_m: 1390.6, clock_text: '07h00' }],
      };
    }
    if (path.endsWith('/commit')) {
      return {
        added_rows: 1,
        total_rows: 877,
        new_dates: ['2026-12-15'],
        status: { latest_observation_date: '2026-12-15', age_days: 0, station_count: 8, row_count: 877 },
      };
    }
    throw new Error(`Unexpected path: ${path}`);
  };

  const h = makeHarness(t, 'INSPECTOR', api);
  await h.panel.ready;
  assert.match(h.byId('liveBulletinStatus').textContent, /11\/12\/2026/);
  assert.doesNotMatch(h.host.textContent, /Bấm bất kỳ lúc nào/);
  assert.doesNotMatch(h.host.textContent, /biến latest cho dự báo AI/);

  h.byId('liveBulletinSyncBtn').dispatchEvent(new Event('click'));
  await new Promise(resolve => setImmediate(resolve));
  assert.match(h.byId('liveBulletinStatus').textContent, /13\/12\/2026/);
  assert.match(h.byId('liveBulletinFeedback').textContent, /Đã thêm 16 dòng/);
  assert.doesNotMatch(h.byId('liveBulletinFeedback').textContent, /Dự báo 7 ngày và biểu đồ trạm đã tự dùng mốc mới/);
  assert.equal(h.events.length, 1);

  h.byId('liveBulletinPaste').value = 'Báo cáo ngày 15/12/2026...';
  h.byId('liveBulletinPreviewBtn').dispatchEvent(new Event('click'));
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(h.byId('liveBulletinCommitBtn').disabled, false);

  h.byId('liveBulletinCommitBtn').dispatchEvent(new Event('click'));
  await new Promise(resolve => setImmediate(resolve));
  assert.match(h.byId('liveBulletinStatus').textContent, /15\/12\/2026/);
  assert.equal(h.events.length, 2);
});
