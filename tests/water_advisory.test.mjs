import test from 'node:test';
import assert from 'node:assert/strict';
import { cropAdvisories, presetFor } from '../frontend/src/shared/water-advisory.js';

test('crop scenario comparisons handle boundaries without claiming suitability', () => {
  for (const row of cropAdvisories(0)) {
    assert.equal(row.status, 'below');
    assert.match(row.text, /đo kiểm/);
    assert.equal(cropAdvisories(row.openBelowEc).find(item => item.id === row.id).status, 'transition');
    assert.equal(cropAdvisories(row.closeAboveEc).find(item => item.id === row.id).status, 'above');
  }
});

test('missing, non-numeric and physically invalid EC stay unknown', () => {
  for (const value of [null, undefined, '', '50', NaN, Infinity, -1]) {
    assert.ok(cropAdvisories(value).every(row => row.status === 'missing'));
  }
});

test('marks at 0.5, 1, 2 and 4 g/L switch exactly at the mark, and the default pair is 1 and 4', () => {
  const at = (id, g_l) => cropAdvisories(g_l / 0.0064).find(row => row.id === id).status;
  for (const [id, mark, below, from] of [['fruit', 0.5, 'below', 'transition'], ['fruit', 1, 'transition', 'above'], ['common', 1, 'below', 'transition'],
    ['common', 4, 'transition', 'above'], ['rice', 1, 'below', 'transition'], ['rice', 2, 'transition', 'above']]) {
    assert.equal(at(id, mark - 0.001), below, `${id} below ${mark}`);
    assert.equal(at(id, mark), from, `${id} at ${mark}`);
  }
  assert.equal(presetFor(156.25, 625), 'common');
  assert.equal(presetFor(100, 150), null);
});
