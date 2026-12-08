import test from 'node:test';
import assert from 'node:assert/strict';
import { explorerFilename, explorerQueryParams, visibleColumns } from '../frontend/src/features/data-explorer-model.js';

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

test('visibleColumns respects active groups and hides staff-only columns for guests', () => {
  const cols = [
    { key: 'bucket_date', group: 'basic', public: true },
    { key: 'salinity_obs_avg_g_l', group: 'salinity', public: true },
    { key: 'q_kratie_m3_s', group: 'hydro_internal', public: false },
  ];
  const guest = visibleColumns(cols, ['salinity', 'hydro_internal'], false);
  assert.deepEqual(guest.map(c => c.key), ['bucket_date', 'salinity_obs_avg_g_l']);
  const staff = visibleColumns(cols, ['salinity', 'hydro_internal'], true);
  assert.deepEqual(staff.map(c => c.key), ['bucket_date', 'salinity_obs_avg_g_l', 'q_kratie_m3_s']);
});
