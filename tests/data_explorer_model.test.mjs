import test from 'node:test';
import assert from 'node:assert/strict';
import { explorerFilename, explorerQueryParams, parseCsv, previewColumns, cellText, sourceColumns, groupColumnKeys, DEFAULT_GROUPS } from '../frontend/src/features/data-explorer-model.js';

test('explorerQueryParams and explorerFilename serialize multi-station filter state', () => {
  const state = {
    stations: ['VAM_KENH', 'VAM_GIONG'],
    dateFrom: '2026-01-01',
    dateTo: '2026-03-31',
    resolution: 'week',
    statistic: 'daily_max',
    rowFilter: 'ge_4gl',
    limit: 100,
    offset: 200,
  };
  const q = explorerQueryParams(state);
  assert.ok(q.includes('stations=VAM_KENH%2CVAM_GIONG'));
  assert.ok(q.includes('row_filter=ge_4gl'));
  assert.ok(q.includes('offset=200'));
  const qExp = explorerQueryParams(state, { forExport: true });
  assert.ok(!qExp.includes('offset='));
  assert.equal(explorerFilename(state, 'xlsx'), 'webgis_kho_du_lieu_2026-01-01_2026-03-31_week.xlsx');
});

test('preview follows the ticked columns in catalogue order and export sends them', () => {
  const cols = ['station_id', 'salinity_rf_avg_g_l', 'bucket_date', 'lat', 'station_name'].map(key => ({ key }));
  assert.deepEqual(previewColumns(cols).map(c => c.key), ['salinity_rf_avg_g_l', 'bucket_date', 'station_name']);
  assert.deepEqual(previewColumns(cols, ['lat', 'bucket_date']).map(c => c.key), ['bucket_date', 'lat']);
  assert.match(explorerQueryParams({ columns: ['bucket_date', 'lat'] }, { forExport: true }), /columns=bucket_date%2Clat/);
  assert.doesNotMatch(explorerQueryParams({ columns: ['lat'] }), /columns=/);
});

test('parseCsv reads BOM, quoted commas and doubled quotes', () => {
  assert.deepEqual(parseCsv('\uFEFFa,b\n"x, y","say ""hi"""\n1,\n'), [['a', 'b'], ['x, y', 'say "hi"'], ['1', '']]);
});

test('merged columns, friendly units and EC switch', () => {
  assert.deepEqual(previewColumns([{ key: 'bucket_date' }, { key: 'branch' }, { key: 'chainage_km' }]).map(c => c.key), ['bucket_date', 'position']);
  assert.deepEqual(sourceColumns(['bucket_date', 'position', 'wind']), ['bucket_date', 'branch', 'chainage_km', 'wind_dir_deg', 'wind_speed_avg_ms']);
  const row = { branch: 'Sông Tiền', chainage_km: '24.46', tide_max_peak_cm: 120.05, salinity_obs_avg_g_l: 1, wind_dir_deg: 135, wind_speed_avg_ms: 4.2 };
  assert.equal(cellText(row, 'position'), 'Sông Tiền · 24,5 km');
  assert.equal(cellText(row, 'tide_max_peak_cm'), '1,2');
  assert.equal(cellText(row, 'salinity_obs_avg_g_l'), '1');
  assert.equal(cellText(row, 'salinity_obs_avg_g_l', 'ec'), '156');
  assert.equal(cellText(row, 'wind'), '↖ Đông Nam · 4,2 m/s');
  assert.equal(cellText(row, 'precip_total_mm'), '—');
});

test('ticking a group shows all of its columns; select all shows everything', () => {
  const cols = [['bucket_date', 'basic'], ['station_id', 'basic'], ['station_name', 'basic'], ['salinity_obs_avg_g_l', 'salinity'],
    ['salinity_obs_days', 'salinity'], ['tide_max_avg_cm', 'tide'], ['tide_range_avg_cm', 'tide']].map(([key, group]) => ({ key, group }));
  assert.deepEqual(groupColumnKeys(cols, DEFAULT_GROUPS), ['bucket_date', 'station_name', 'salinity_obs_avg_g_l']);
  assert.deepEqual(groupColumnKeys(cols, ['tide']), ['bucket_date', 'station_name', 'tide_max_avg_cm', 'tide_range_avg_cm']);
  assert.ok(groupColumnKeys(cols, ['salinity'], { resolution: 'month' }).includes('salinity_obs_days'));
  assert.equal(groupColumnKeys(cols, [], { all: true }).length, cols.length);
});
