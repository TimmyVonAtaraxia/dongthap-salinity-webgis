import test from 'node:test';
import assert from 'node:assert/strict';

import {
  formatMissingByConfig,
  summarizeMissingByStation,
} from '../frontend/src/features/research-public.js';

test('summarizeMissingByStation collapses D+1, D+3, D+7 rows with identical status and missing variables', () => {
  const sharedMissing = {
    M1: ['y0'],
    M2: ['y0', 'q1', 'q7'],
    M3: ['y0', 'q1', 'rain1'],
    M4: ['y0', 'q1', 'rain1'],
    M5: ['q1', 'rain1'],
  };
  const records = [
    {
      station_id: 'CAU_XOAI_HOT',
      target_type: 'morning',
      model_name: 'RF',
      forecast_horizon: 1,
      valid_date: '2026-12-05',
      data_age: 639,
      forecast_status: 'BLOCKED',
      missing_by_config: sharedMissing,
    },
    {
      station_id: 'CAU_XOAI_HOT',
      target_type: 'morning',
      model_name: 'RF',
      forecast_horizon: 3,
      valid_date: '2026-12-07',
      data_age: 639,
      forecast_status: 'BLOCKED',
      missing_by_config: sharedMissing,
    },
    {
      station_id: 'CAU_XOAI_HOT',
      target_type: 'morning',
      model_name: 'RF',
      forecast_horizon: 7,
      valid_date: '2026-12-11',
      data_age: 639,
      forecast_status: 'BLOCKED',
      missing_by_config: sharedMissing,
    },
    {
      station_id: 'CAU_XOAI_HOT',
      target_type: 'morning',
      model_name: 'MLP',
      forecast_horizon: 1,
      valid_date: '2026-12-05',
      data_age: 639,
      forecast_status: 'BLOCKED',
      missing_by_config: sharedMissing,
    },
  ];

  const rows = summarizeMissingByStation(records);
  assert.equal(rows.length, 1);
  assert.deepEqual(rows[0].horizons, [1, 3, 7]);
  assert.deepEqual(rows[0].dates, ['2026-12-05', '2026-12-07', '2026-12-11']);
  assert.equal(rows[0].data_age, 639);
  assert.equal(rows[0].forecast_status, 'BLOCKED');
});

test('summarizeMissingByStation keeps rows separate when status or missing variables differ', () => {
  const records = [
    {
      station_id: 'VAM_KENH',
      target_type: 'h07',
      model_name: 'RF',
      forecast_horizon: 1,
      valid_date: '2026-12-05',
      data_age: 1,
      forecast_status: 'ISSUED_RESEARCH',
      missing_by_config: { M1: [], M2: ['q1'] },
    },
    {
      station_id: 'VAM_KENH',
      target_type: 'h07',
      model_name: 'RF',
      forecast_horizon: 3,
      valid_date: '2026-12-07',
      data_age: 1,
      forecast_status: 'BLOCKED',
      missing_by_config: { M1: [], M2: ['q1', 'tide_range'] },
    },
  ];

  const rows = summarizeMissingByStation(records);
  assert.equal(rows.length, 2);
  assert.deepEqual(rows[0].horizons, [1]);
  assert.deepEqual(rows[1].horizons, [3]);
});

test('formatMissingByConfig groups identical config lists and formats đủ biến', () => {
  const text = formatMissingByConfig({
    M1: ['y0'],
    M2: ['y0', 'q1'],
    M3: ['y0', 'q1', 'rain1'],
    M4: ['y0', 'q1', 'rain1'],
    M5: ['q1', 'rain1'],
  });
  assert.equal(
    text,
    'M1: y0 · M2: y0, q1 · M3/M4: y0, q1, rain1 · M5: q1, rain1',
  );

  const readyText = formatMissingByConfig({
    M1: [],
    M2: [],
    M3: ['msl1'],
  });
  assert.equal(readyText, 'M1/M2: đủ biến · M3: msl1');
  assert.equal(formatMissingByConfig(null), '—');
});
