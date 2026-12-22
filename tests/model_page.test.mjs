import test from 'node:test';
import assert from 'node:assert/strict';
import { parameterRows, trialRows, trialOverlayChart, testErrorRows } from '../frontend/src/features/model-page.js';

test('parameters come from the manifest with Vietnamese labels and no raw run_id', () => {
  const rows = parameterRows({ parameters: { trees: 500, max_depth: 10, min_leaf: 5, max_features: 1 / 3, seed: 42 },
    fit_rows: 88761, trained_at: '2026-12-11T15:11:51+00:00', run_id: 'RAW_RUN_XYZ' });
  assert.deepEqual(rows[3].slice(0, 2), ['Tỷ lệ biến mỗi nhánh', '1/3']);
  assert.deepEqual(rows.at(-1), ['Ngày huấn luyện', '11/12/2026', 'Bản đang phục vụ']);
  assert.ok(!rows.flat().some(cell => String(cell).includes('RAW_RUN_XYZ')));
});

test('a missing trial number stays empty, never zero', () => {
  const rows = trialRows(null);
  assert.deepEqual(rows[0], ['Bản chạy thử', '—', '—', '—', '—']);
  assert.equal(rows.length, 3);
});

test('trialOverlayChart draws observed, serving, and trial lines', () => {
  class FakeEl {
    children = []; attrs = {}; textContent = '';
    constructor(tag) { this.tagName = tag; }
    setAttribute(k, v) { this.attrs[k] = String(v); }
    append(...kids) { this.children.push(...kids); }
  }
  const fakeDoc = { createElementNS: (_, tag) => new FakeEl(tag) };
  const svg = trialOverlayChart(fakeDoc, [
    { date: '2025-05-01', observed: 1.5, serving: 1.6, trial: 1.9 },
    { date: '2025-05-02', observed: 2.0, serving: 1.8, trial: 2.3 },
  ]);
  const polylines = svg.children.filter(c => c.tagName === 'polyline');
  assert.equal(polylines.length, 3);
  assert.equal(polylines[2].attrs['stroke-dasharray'], '6 3');
});

test('testErrorRows formats model and persistence miss rates alongside MAE', () => {
  const rows = testErrorRows({
    test_errors: [
      {
        h: 1,
        n: 2952,
        stations: 21,
        model_mae: 0.72,
        persistence_mae: 0.56,
        model_fnr1_pct: 2.1,
        persistence_fnr1_pct: 7.0,
        model_fnr4_pct: 13.3,
        persistence_fnr4_pct: 12.7,
      },
      { h: 2, n: 2919, stations: 21, model_mae: 0.91, persistence_mae: 0.85 },
    ],
  });
  assert.equal(rows.length, 2);
  assert.equal(rows[0][5], '2,1% / 7,0%');
  assert.equal(rows[0][6], '13,3% / 12,7%');
  assert.equal(rows[1][5], '—');
  assert.equal(rows[1][6], '—');
});
