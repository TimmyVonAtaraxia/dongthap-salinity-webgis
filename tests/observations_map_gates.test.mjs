import assert from 'node:assert/strict';
import test from 'node:test';
import GeoJSON from '../frontend/node_modules/ol/format/GeoJSON.js';
import VectorSource from '../frontend/node_modules/ol/source/Vector.js';
import { databaseGateFeatureCollection } from '../frontend/src/features/observations-map.js';
import { ecWarningLevel } from '../frontend/src/features/gated-waterways.js';

test('database gates keep GeoJSON geometry separate from display properties', () => {
  const rows = [{
    gate_code: 'DTG001', gate_name: 'Cống Vàm Giồng',
    geometry: { type: 'Point', coordinates: [106.547889, 10.302] },
  }];
  const collection = databaseGateFeatureCollection(rows);
  assert.equal(collection.features.length, 1);
  assert.equal(Object.hasOwn(collection.features[0].properties, 'geometry'), false);
  assert.deepEqual(collection.features[0].geometry, rows[0].geometry);

  const features = new GeoJSON().readFeatures(collection, {
    dataProjection: 'EPSG:4326', featureProjection: 'EPSG:3857',
  });
  const source = new VectorSource();
  source.addFeatures(features);
  assert.equal(typeof features[0].getGeometry().getExtent, 'function');
  assert.equal(source.getFeatures().length, 1);
});

test('placeholder gate coordinates stay off the map while every record is kept', () => {
  const rows = [
    { gate_code: 'DTG001', geometry: { type: 'Point', coordinates: [106.547889, 10.302] } },
    { gate_code: 'DTG013', map_coordinate_status: 'PLACEHOLDER', geometry: { type: 'Point', coordinates: [106.37, 10.36] } },
    { gate_code: 'DTG014', map_coordinate_status: 'PLACEHOLDER', geometry: { type: 'Point', coordinates: [106.37, 10.36] } },
  ];
  const collection = databaseGateFeatureCollection(rows);
  assert.deepEqual(collection.features.map(feature => feature.properties.gate_code), ['DTG001']);
  assert.equal(rows.length, 3);
});

test('gates without a verified river link are drawn in the no-estimate colour', () => {
  const gate = { gate_code: 'GATE_TG_005', simulated_outside_ec_mS_m: null, ec_status: 'NO_ESTIMATE' };
  assert.equal(ecWarningLevel(gate.simulated_outside_ec_mS_m, { open_below_ec_ms_m: 120, close_at_or_above_ec_ms_m: 150 }), 'unknown');
});
