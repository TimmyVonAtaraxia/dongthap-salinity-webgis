import assert from 'node:assert/strict';
import test from 'node:test';
import { convertedEc, ecToSalinity, approvedMapItems } from '../frontend/src/features/field-measurements.js';
import { parseMapLocation, googleMapsUrl } from '../frontend/src/shared/location-picker.js';
import { fieldMeasurementFeatureCollection } from '../frontend/src/features/observations-map.js';
import { loadApprovedFieldMeasurementsForMap } from '../frontend/src/features/field-measurements/approved-field-measurements-layer.js';

test('field salinity and EC units show exact converted values before submission', () => {
  assert.equal(convertedEc('1', 'g/L'), 156.25);
  assert.equal(convertedEc('2.5', 'g/L'), 390.625);
  assert.equal(ecToSalinity(156.25), 1);
  assert.equal(convertedEc('1500', 'µS/cm'), 150);
  assert.equal(convertedEc('1.5', 'dS/m'), 150);
  assert.equal(convertedEc('1.5', 'mS/cm'), 150);
  assert.equal(convertedEc('150', 'mS/m'), 150);
  assert.equal(convertedEc('', 'mS/m'), null);
});

test('parseMapLocation and googleMapsUrl handle Google Maps URLs and plain coordinates', () => {
  assert.deepEqual(parseMapLocation('10.312282, 106.69755'), { lat: 10.312282, lon: 106.69755 });
  assert.deepEqual(parseMapLocation('https://www.google.com/maps/@10.351234,106.352345,15z'), { lat: 10.351234, lon: 106.352345 });
  assert.deepEqual(parseMapLocation('https://maps.google.com/?q=10.4001,106.5002'), { lat: 10.4001, lon: 106.5002 });
  assert.deepEqual(parseMapLocation('https://www.google.com/maps/place/Test/!3d10.25!4d106.75!16s'), { lat: 10.25, lon: 106.75 });
  assert.equal(parseMapLocation('not a coordinate'), null);
  assert.equal(parseMapLocation('99.5, 106.5'), null);
  assert.equal(googleMapsUrl(10.312282, 106.69755), 'https://www.google.com/maps/search/?api=1&query=10.312282,106.697550');
});

test('pending and rejected measurements never reach the map layer', () => {
  const items = [
    { measurement_id: 'a', status: 'PENDING', longitude: 105.8, latitude: 10.5 },
    { measurement_id: 'b', status: 'REJECTED', longitude: 105.8, latitude: 10.5 },
    { measurement_id: 'c', status: 'APPROVED', longitude: 105.8, latitude: 10.5, ec_mS_m: 150 },
  ];
  assert.deepEqual(approvedMapItems(items).map(item => item.measurement_id), ['c']);
  assert.deepEqual(fieldMeasurementFeatureCollection(items).features.map(item => item.properties.measurement_id), ['c']);
  assert.equal('submitted_by' in fieldMeasurementFeatureCollection(items).features[0].properties, false);
});

test('approved map loader follows every page before publishing', async t => {
  const previous = { document: globalThis.document, window: globalThis.window,
    fetch: globalThis.fetch, CustomEvent: globalThis.CustomEvent };
  t.after(() => Object.assign(globalThis, previous));
  globalThis.document = { createElement: tag => ({ tag, children: [], append(...items) { this.children.push(...items); } }) };
  globalThis.window = new EventTarget();
  globalThis.CustomEvent = class extends Event { constructor(type, options) { super(type); this.detail = options.detail; } };
  const urls = [];
  globalThis.fetch = async url => {
    urls.push(url);
    const second = url.includes('before_measurement_id');
    return { ok: true, status: 200, json: async () => ({
      items: [second ? { measurement_id: 'b', status: 'APPROVED', longitude: 105.9, latitude: 10.6 }
        : { measurement_id: 'a', status: 'APPROVED', longitude: 105.8, latitude: 10.5 }],
      total: 2, has_more: !second,
      next_cursor: second ? null : { before_submitted_at: '2026-11-01T10:00:00+07:00',
        before_measurement_id: '00000000-0000-0000-0000-000000000001' },
    }) };
  };
  const host = { children: [], append(...items) { this.children.push(...items); } };
  const published = new Promise(resolve => window.addEventListener('workspace:approved-field-measurements',
    event => resolve(event.detail), { once: true }));
  const load = loadApprovedFieldMeasurementsForMap(host);
  const items = await published;
  load.cancel();
  assert.deepEqual(items.map(item => item.measurement_id), ['a', 'b']);
  assert.equal(urls.length, 2);
  assert.match(urls[1], /before_measurement_id=/);
});
