import assert from 'node:assert/strict';
import test from 'node:test';
import { createDailyStationsLayer } from '../frontend/src/features/daily-stations-layer.js';
import { createSimulationFrameLoader } from '../frontend/src/features/timeline-scrubber.js';

const thresholds = { open_below_ec: 120, close_above_ec: 150 };
const responseThresholds = { open_below_ec_ms_m: 120, close_at_or_above_ec_ms_m: 150 };

test('daily stations layer uses scenario thresholds and clears on month changes', () => {
  const map = { addLayer() {} };
  const stationLayer = createDailyStationsLayer(map);
  const rows = [119, 120, 150].map((ec_mS_m, i) => ({ station: String(i), ec_mS_m, coordinate: [106, 10] }));
  stationLayer.setFrame({ observation_date: '2026-02-04', thresholds: responseThresholds, daily_station_observations: rows });
  const features = stationLayer.layer.getSource().getFeatures();
  assert.equal(features.length, 3);
  assert.deepEqual(features.map(feature => feature.getStyle().getImage().getFill().getColor()), ['#10b981', '#f59e0b', '#ef4444']);
  stationLayer.setFrame({ year_month: '2026-02' });
  assert.equal(stationLayer.layer.getSource().getFeatures().length, 0);
});

test('loading a day and returning to monthly mode use the corresponding API routes', async () => {
  const seen = [];
  const loader = createSimulationFrameLoader({ api: async path => {
    seen.push(path);
    return { year_month: '2026-02', ...(path.includes('daily-frame') ? { observation_date: '2026-02-04', daily_station_observations: [] } : {}),
      simulation_layer: true, gates: [], river_segments: [], thresholds: responseThresholds };
  } });
  assert.equal((await loader.load('2026-02-04', thresholds, { daily: true })).observation_date, '2026-02-04');
  assert.equal((await loader.load('2026-02', thresholds)).year_month, '2026-02');
  assert.match(seen[0], /\/simulation\/daily-frame\?date=2026-02-04&/);
  assert.match(seen[1], /\/simulation\/frame\?year_month=2026-02&/);
});
