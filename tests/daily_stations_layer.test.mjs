import assert from 'node:assert/strict';
import test from 'node:test';
import { createDailyStationsLayer, formatStationLabel } from '../frontend/src/features/daily-stations-layer.js';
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

test('formatStationLabel formats Vietnamese station names with salinity g/L or EC mS/m and handles withheld', () => {
  const names = new Map([['VAM_KENH', 'Vàm Kênh']]);
  const row = { station: 'VAM_KENH', ec_mS_m: 312.5, coordinate: [106.7, 10.2] };
  assert.equal(formatStationLabel(row, 'salinity', names), 'Vàm Kênh · 2 g/L');
  assert.equal(formatStationLabel(row, 'ec', names), 'Vàm Kênh · 312,5 mS/m');
  assert.equal(formatStationLabel({ station: 'VAM_KENH', value_withheld: true }, 'salinity', names), 'Vàm Kênh');
  // a station with no recent reading gets a spread estimate: the label must not print it as a number
  assert.equal(formatStationLabel({ ...row, ec_mS_m: 0, value_source: 'SPATIAL' }, 'salinity', names), 'Vàm Kênh · ước tính, chưa có số đo mới');
  assert.equal(formatStationLabel({ ...row, value_source: 'MODEL' }, 'salinity', names), 'Vàm Kênh · 2 g/L');
});

test('daily stations layer updates label unit and custom station names cleanly', () => {
  const map = { addLayer() {} };
  const stationLayer = createDailyStationsLayer(map);
  stationLayer.setStationNames([['VAM_KENH', 'Vàm Kênh']]);
  stationLayer.setFrame({
    observation_date: '2026-12-06',
    thresholds: responseThresholds,
    daily_station_observations: [{ station: 'VAM_KENH', ec_mS_m: 312.5, coordinate: [106.7, 10.2] }],
  });
  let feature = stationLayer.layer.getSource().getFeatures()[0];
  assert.equal(feature.getStyle().getText().getText(), 'Vàm Kênh · 2 g/L');
  stationLayer.setUnit('ec');
  feature = stationLayer.layer.getSource().getFeatures()[0];
  assert.equal(feature.getStyle().getText().getText(), 'Vàm Kênh · 312,5 mS/m');
  stationLayer.setTheme('dark');
  feature = stationLayer.layer.getSource().getFeatures()[0];
  assert.equal(feature.getStyle().getText().getFill().getColor(), '#f8fafc');
  assert.equal(feature.getStyle().getImage().getFill().getColor(), '#ef4444');
});
