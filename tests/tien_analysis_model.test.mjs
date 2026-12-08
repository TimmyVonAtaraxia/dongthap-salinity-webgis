import test from 'node:test';
import assert from 'node:assert/strict';
import { monthlyChartSeries, profileChartSeries, THRESHOLDS_G_L } from '../frontend/src/features/tien-analysis-model.js';

test('monthlyChartSeries preserves missing months as null gaps and keeps 1 & 4 g/L thresholds', () => {
  const sample = {
    stations: [
      {
        station_id: 'VAM_KENH',
        name: 'Vàm Kênh',
        chainage_km: 1.85,
        has_rf: true,
        months: [
          { month: 1, label: 'T1', obs_max_g_l: 6.2, obs_avg_g_l: 4.1, obs_days: 10, rf_max_g_l: 5.5, rf_avg_g_l: 4.0, rf_days: 10 },
          { month: 8, label: 'T8', obs_max_g_l: null, obs_avg_g_l: null, obs_days: 0, rf_max_g_l: null, rf_avg_g_l: null, rf_days: 0 },
        ],
      },
    ],
  };
  const out = monthlyChartSeries(sample, ['VAM_KENH'], 'max', true);
  assert.deepEqual(out.thresholds, THRESHOLDS_G_L);
  assert.equal(out.series.length, 2);
  assert.equal(out.series[0].points[0].value, 6.2);
  assert.equal(out.series[0].points[1].value, null);
  assert.equal(out.series[1].kind, 'rf');
  assert.equal(out.series[1].points[0].value, 5.5);
});

test('profileChartSeries sorts stations by mouth chainage_km and keeps 4 g/L threshold inside scale', () => {
  const sample = {
    stations: [
      { station_id: 'HOADINH', name: 'Hòa Định', chainage_km: 35.9, obs_max_g_l: 2.1, obs_avg_g_l: 1.5, rf_max_g_l: null, rf_avg_g_l: null },
      { station_id: 'VAM_KENH', name: 'Vàm Kênh', chainage_km: 1.85, obs_max_g_l: 12.0, obs_avg_g_l: 8.5, rf_max_g_l: 10.2, rf_avg_g_l: 8.0 },
    ],
    simulation_reference_curve: [
      { chainage_km: 40, salinity_g_l: 1.0 },
      { chainage_km: 0, salinity_g_l: 14.0 },
    ],
  };
  const out = profileChartSeries(sample, 'max');
  assert.deepEqual(out.observed.map(s => s.station_id), ['VAM_KENH', 'HOADINH']);
  assert.deepEqual(out.simCurve.map(p => p.chainage_km), [0, 40]);
  assert.ok(out.maxY >= 14.0);
});
