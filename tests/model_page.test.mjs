import test from 'node:test';
import assert from 'node:assert/strict';
import { parameterRows, trialRows } from '../frontend/src/features/model-page.js';

test('parameters come from the manifest with their meaning', () => {
  const rows = parameterRows({ parameters: { trees: 500, max_depth: 10, min_leaf: 5, max_features: 1 / 3, seed: 42 },
    fit_rows: 88761, trained_at: '2026-12-11T15:11:51+00:00', run_id: 'X' });
  assert.deepEqual(rows[3].slice(0, 2), ['max_features', '1/3']);
  assert.deepEqual(rows.at(-1), ['Ngày huấn luyện', '11/12/2026', 'Bản X']);
});

test('a missing trial number stays empty, never zero', () => {
  const rows = trialRows(null);
  assert.deepEqual(rows[0], ['Bản chạy thử', '—', '—', '—', '—']);
  assert.equal(rows.length, 3);
});
