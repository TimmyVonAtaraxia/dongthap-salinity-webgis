import assert from 'node:assert/strict';
import test from 'node:test';
import GeoJSON from '../frontend/node_modules/ol/format/GeoJSON.js';
import VectorSource from '../frontend/node_modules/ol/source/Vector.js';
import { databaseGateFeatureCollection, defaultMrcLayerVisible, pointInspectionStations } from '../frontend/src/features/observations-map.js';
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

test('MRC/RIA2 layer is hidden by default in day mode and shown only in month mode when stations are enabled', () => {
  assert.equal(defaultMrcLayerVisible('day', true), false);
  assert.equal(defaultMrcLayerVisible('day', false), false);
  assert.equal(defaultMrcLayerVisible('month', true), true);
  assert.equal(defaultMrcLayerVisible('month', false), false);
});

test('point inspection uses daily station observations in Day mode and legacy collection only in Month mode', () => {
  const legacyCollection = {
    type: 'FeatureCollection',
    features: [{
      type: 'Feature',
      geometry: { type: 'Point', coordinates: [106.35, 10.35] },
      properties: { site_code: 'MRC_VN_019805', site_name: 'Mỹ Tho - MRC', latest_ec_mS_m: 15.4, last_observed_date: '2023-12-15' },
    }],
  };
  const dailyFrame = {
    mode: 'DAILY_STRICT',
    observation_date: '2026-12-16',
    daily_station_observations: [{
      station: 'MY_THO',
      name: 'Mỹ Tho',
      coordinate: [106.36, 10.35],
      ec_mS_m: 18.75,
      value_basis: 'MODEL',
    }],
  };
  const dayStations = pointInspectionStations(dailyFrame, legacyCollection, true);
  assert.equal(dayStations.length, 1);
  assert.equal(dayStations[0].properties.site_code, 'MY_THO');
  assert.equal(dayStations[0].properties.site_name, 'Mỹ Tho');
  assert.equal(dayStations[0].properties.last_observed_date, '2026-12-16');
  assert.equal(dayStations[0].properties.latest_ec_mS_m, 18.75);
  assert.equal(dayStations[0].properties.daily_row, true);

  const monthStations = pointInspectionStations({ mode: 'MONTHLY_CONTEXT', year_month: '2023-12' }, legacyCollection, true);
  assert.equal(monthStations.length, 1);
  assert.equal(monthStations[0].properties.site_name, 'Mỹ Tho - MRC');
});
