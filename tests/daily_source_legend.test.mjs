import assert from 'node:assert/strict';
import test from 'node:test';
import { strictLegendItems, dataSourceText } from '../frontend/src/features/daily-strict-layer.js';

const frame = (data_source, label_rule = 'LEGACY') => ({
  mode: 'DAILY_STRICT', observation_date: '2026-01-15', observation_type: 'daily_max_2peaks', anchor_policy: 'RESEARCH',
  routes: [], label_rule, data_source, interpolation_method: 'LINEAR', max_anchor_spacing_km: 20,
});

test('legend names the CSV source and the label rule', () => {
  const text = dataSourceText(frame({ kind: 'CSV', observations: { path: 'data/derived/ec_unified_20261129/ec_unified.csv' } }));
  assert.match(text, /CSV/);
  assert.match(text, /ec_unified\.csv/);
  assert.match(text, /LEGACY/);
  assert.ok(strictLegendItems(frame({ kind: 'CSV', observations: { path: 'x.csv' } })).some(item => item === dataSourceText(frame({ kind: 'CSV', observations: { path: 'x.csv' } }))));
});

test('legend names the acceptance database, dataset versions and the corrected rule', () => {
  const text = dataSourceText(frame({
    kind: 'POSTGRES_ACCEPTANCE', database: { name: 'dongthap_gis_acc', port: 55432 },
    labels: { dataset_versions: [{ dataset_code: 'EC_PEAK_EVENTS_20261201' }] },
  }, 'CORRECTED'));
  assert.match(text, /PostgreSQL nghiệm thu/);
  assert.match(text, /dongthap_gis_acc/);
  assert.match(text, /EC_PEAK_EVENTS_20261201/);
  assert.match(text, /CORRECTED/);
});

test('a frame without data_source says the source is not stated', () => {
  assert.match(dataSourceText(frame(undefined)), /chưa nêu nguồn/);
});
