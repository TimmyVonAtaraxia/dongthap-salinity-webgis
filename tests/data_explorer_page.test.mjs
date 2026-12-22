import test from 'node:test';
import assert from 'node:assert/strict';
import { createDataExplorer } from '../frontend/src/features/data-explorer.js';

// Runs the whole page once: a leftover call to a removed function must not reach the user as "catalogue failed to load".
class Element extends EventTarget {
  children = []; dataset = {}; attributes = {}; style = {}; _text = ''; _value = ''; className = '';
  classList = { add() {}, remove() {}, toggle() {} };
  constructor(tag) { super(); this.tagName = tag; }
  set value(v) { this._value = String(v); } get value() { return this._value; }
  set textContent(v) { this._text = String(v); this.children = []; }
  get textContent() { return this._text + this.children.map(c => c.textContent ?? String(c)).join(' '); }
  setAttribute(k, v) { this.attributes[k] = v; }
  append(...c) { this.children.push(...c); }
  replaceChildren(...c) { this._text = ''; this.children = [...c]; }
}

const catalog = { internal_access: true, default_station_ids: ['VAM_KENH'], default_date_from: '2026-01-01', default_date_to: '2026-01-31',
  policy_note: 'ghi chú', limits: { max_stations: 15 }, presets: [{ id: 'song_tien_key', label: '8 trạm', station_ids: ['VAM_KENH'] }],
  columns: [{ key: 'bucket_date', group: 'basic', public: true, label_vi: 'Ngày', unit: '—', source: 's', licence: 'l', description: 'd' },
    { key: 'temp_avg_c', group: 'meteo', public: true, label_vi: 'Nhiệt độ (TB)', unit: '°C', source: 's', licence: 'l', description: 'd' }],
  stations: [{ station_id: 'VAM_KENH', name: 'Vàm Kênh', branch: 'b', days: 900, rows: 900, chainage_km: 1 }] };
const query = { internal_access: true, columns: catalog.columns, rows: [{ bucket_date: '2026-01-01', temp_avg_c: 27.5 }], total_rows: 1, offset: 0, summary: {} };

test('data explorer loads its catalogue and first page', async t => {
  const before = { document: globalThis.document, fetch: globalThis.fetch };
  t.after(() => Object.assign(globalThis, before));
  globalThis.document = { createElement: tag => new Element(tag), createTextNode: text => ({ textContent: text }) };
  globalThis.fetch = async path => new Response(JSON.stringify(String(path).includes('/catalog') ? catalog : query),
    { headers: { 'content-type': 'application/json' } });
  const host = new Element('section');
  const app = createDataExplorer(host);
  app.load();
  await new Promise(resolve => setTimeout(resolve, 100));
  const text = host.textContent;
  const all = el => [el, ...(el.children || []).flatMap(all)];
  const headings = () => all(host).filter(el => el.tagName === 'th').map(el => el.textContent);
  assert.ok(!headings().includes('Nhiệt độ (°C)'));
  const tick = all(host).find(el => el.tagName === 'label' && el.textContent.includes('Nhiệt độ')).children[0];
  tick.checked = true;
  tick.dispatchEvent(new Event('change'));
  assert.ok(headings().includes('Nhiệt độ (°C)'), 'ticking a group adds its columns to the preview table');
  app.destroy();
  assert.doesNotMatch(text, /Không tải được|is not defined/);
  assert.doesNotMatch(text, /1 km|1,0 km|900 ngày|Gom theo/);
  assert.match(text, /Xem theo/);
  assert.match(text, /Từng ngày/);
  assert.match(text, /Theo tuần/);
  assert.match(text, /Theo tháng/);
  assert.match(text, /Vàm Kênh/);
  assert.match(text, /2026-01-01/);
});

test('focusStation selects only the clicked station while direct load keeps the 3 default stations', async t => {
  const before = { document: globalThis.document, fetch: globalThis.fetch };
  t.after(() => Object.assign(globalThis, before));
  const multiCatalog = {
    ...catalog,
    default_station_ids: ['VAM_KENH', 'VAM_GIONG', 'HOADINH'],
    stations: [
      { station_id: 'VAM_KENH', name: 'Vàm Kênh', branch: 'b', days: 900, rows: 900, chainage_km: 1 },
      { station_id: 'VAM_GIONG', name: 'Vàm Giồng', branch: 'b', days: 900, rows: 900, chainage_km: 5 },
      { station_id: 'HOADINH', name: 'Hòa Định', branch: 'b', days: 900, rows: 900, chainage_km: 10 },
      { station_id: 'MYTHO', name: 'Mỹ Tho', branch: 'b', days: 900, rows: 900, chainage_km: 40 },
    ],
  };
  const requestedStations = [];
  globalThis.document = { createElement: tag => new Element(tag), createTextNode: text => ({ textContent: text }) };
  globalThis.fetch = async path => {
    const url = String(path);
    if (url.includes('/query?')) {
      requestedStations.push(new URL(`http://localhost${url}`).searchParams.get('stations'));
    }
    return new Response(JSON.stringify(url.includes('/catalog') ? multiCatalog : query),
      { headers: { 'content-type': 'application/json' } });
  };

  const directHost = new Element('section');
  const directApp = createDataExplorer(directHost);
  directApp.load();
  await new Promise(resolve => setTimeout(resolve, 60));
  assert.ok(requestedStations.length >= 1);
  assert.ok(requestedStations.every(s => s === 'VAM_KENH,VAM_GIONG,HOADINH'), `expected 3 defaults, got ${requestedStations}`);
  directApp.destroy();

  requestedStations.length = 0;
  const linkedHost = new Element('section');
  const linkedApp = createDataExplorer(linkedHost);
  linkedApp.focusStation('MYTHO');
  await new Promise(resolve => setTimeout(resolve, 60));
  assert.ok(requestedStations.length >= 1);
  assert.ok(requestedStations.every(s => s === 'MYTHO'), `expected only MYTHO, got ${requestedStations}`);
  linkedApp.destroy();
});
