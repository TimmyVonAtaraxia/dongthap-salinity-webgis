import test from 'node:test';
import assert from 'node:assert/strict';
import { explorerFilename, explorerQueryParams, previewColumns, cellText, sourceColumns, parseCsv, groupColumnKeys, DEFAULT_GROUPS, QUICK_STATION_EXPORT_COLUMNS, quickStationExportParams, quickStationFilename } from '../frontend/src/features/data-explorer-model.js';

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

const cols = ['bucket_date', 'station_name', 'salinity_obs_avg_g_l', 'salinity_obs_time', 'salinity_obs_source', 'salinity_rf_avg_g_l',
  'ec_obs_avg_mS_m', 'tide_max_peak_cm', 'precip_total_mm', 'temp_avg_c', 'wind_dir_deg', 'wind_speed_avg_ms']
  .map(key => ({ key, label_vi: key, unit: '—' }));

test('the default view is exactly the five columns, without forecast columns', () => {
  assert.deepEqual(previewColumns(cols, groupColumnKeys(cols)).map(c => c.label), ['Ngày', 'Trạm', 'Độ mặn đo (g/L)', 'Giờ đo', 'Nguồn']);
});

test('each added group brings only its own columns and the file request matches', () => {
  assert.deepEqual(groupColumnKeys(cols, ['ec']).slice(5), ['ec_obs_avg_mS_m']);
  assert.deepEqual(groupColumnKeys(cols, ['tide']).slice(5), ['tide_max_peak_cm']);
  assert.deepEqual(groupColumnKeys(cols, ['rain']).slice(5), ['precip_total_mm']);
  assert.deepEqual(groupColumnKeys(cols, ['temp']).slice(5), ['temp_avg_c']);
  const wind = groupColumnKeys(cols, ['wind']);
  assert.deepEqual(wind.slice(5), ['wind']);
  assert.deepEqual(sourceColumns(wind).slice(-2), ['wind_dir_deg', 'wind_speed_avg_ms']);
  assert.equal(cellText({ salinity_obs_time: '07:00' }, 'salinity_obs_time'), '07:00');
});

test('parseCsv reads BOM, quoted commas and doubled quotes', () => {
  assert.deepEqual(parseCsv('\uFEFFa,b\n"x, y","say ""hi"""\n1,\n'), [['a', 'b'], ['x, y', 'say "hi"'], ['1', '']]);
});

test('quickStationExportParams requests a single station with full salinity, tide and meteorology columns', () => {
  const q = quickStationExportParams({ stationId: 'MYTHO', dateFrom: '2026-11-23', dateTo: '2026-12-22', statistic: 'at_07h' });
  const params = new URLSearchParams(q);
  assert.equal(params.get('stations'), 'MYTHO');
  assert.equal(params.get('date_from'), '2026-11-23');
  assert.equal(params.get('date_to'), '2026-12-22');
  assert.equal(params.get('resolution'), 'day');
  assert.equal(params.get('statistic'), 'at_07h');
  assert.equal(params.has('offset'), false);
  const colsList = params.get('columns').split(',');
  for (const key of ['bucket_date', 'station_name', 'salinity_obs_avg_g_l', 'ec_obs_avg_mS_m', 'tide_max_peak_cm', 'precip_total_mm', 'temp_avg_c', 'rh_avg_pct', 'wind_speed_avg_ms', 'wind_dir_deg', 'onshore_wind_avg_ms', 'et0_total_mm', 'msl_avg_hpa']) {
    assert.ok(colsList.includes(key), `missing column ${key}`);
  }
  assert.ok(!colsList.includes('salinity_rf_avg_g_l'));
  assert.deepEqual(colsList, QUICK_STATION_EXPORT_COLUMNS);
  assert.equal(quickStationFilename('MYTHO', '2026-11-23', '2026-12-22'), 'tram_MYTHO_2026-11-23_2026-12-22.xlsx');
});
