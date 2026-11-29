import test from 'node:test';
import assert from 'node:assert/strict';
import { estuaryFitNote } from '../frontend/src/shared/simulation-display.js';

test('water map cards explain the sample count, ODM maxima, and absent wet season pairs', () => {
  const assumptions = { estuary_boundary_applied: true, estuary_calibration_source: 'ODM_PERIOD_MAX',
    estuary_fit_pairs: 6, estuary_fit_wet_pairs: 0 };
  const note = estuaryFitNote({ assumptions });
  assert.match(note, /6 cặp tháng/);
  assert.match(note, /max kỳ ODM/);
  assert.match(note, /Không có cặp mùa mưa/);
  assert.equal(estuaryFitNote({ assumptions: { ...assumptions, estuary_boundary_applied: false } }), null);
  assert.equal(estuaryFitNote({ assumptions, overlayMetadata: {} }), null);
});
