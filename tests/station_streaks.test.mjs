import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { streakPieces, STREAK_LEGEND } from '../frontend/src/features/station-streaks.js';

// about 2 km of line along a parallel, station in the middle
const line = [[105.80, 10.30], [105.81, 10.30], [105.82, 10.30]];

test('streak is opaque at the station and fades to both ends', () => {
  const pieces = streakPieces(line, 0.5, { pieces: 10 });
  assert.equal(pieces.length, 10);
  const alphas = pieces.map(p => p.alpha);
  assert.ok(alphas[4] > 0.85 && alphas[5] > 0.85);
  assert.ok(alphas[0] < 0.15 && alphas[9] < 0.15);
  for (let i = 1; i < 5; i++) assert.ok(alphas[i] > alphas[i - 1]);
  for (let i = 6; i < 10; i++) assert.ok(alphas[i] < alphas[i - 1]);
});

test('pieces join end to end and keep the original vertices', () => {
  const pieces = streakPieces(line, 0.5, { pieces: 4 });
  for (let i = 1; i < pieces.length; i++) assert.deepEqual(pieces[i][`coordinates`][0], pieces[i - 1].coordinates.at(-1));
  assert.deepEqual(pieces[0].coordinates[0], line[0]);
  assert.deepEqual(pieces.at(-1).coordinates.at(-1), line.at(-1));
  assert.ok(pieces.some(p => p.coordinates.some(c => c[0] === 105.81 && c[1] === 10.30)));
});

test('station at a line end still fades away from the station', () => {
  const pieces = streakPieces(line, 0, { pieces: 5 });
  assert.ok(pieces[0].alpha > pieces[4].alpha);
});

test('degenerate input draws nothing', () => {
  assert.deepEqual(streakPieces([], 0.5), []);
  assert.deepEqual(streakPieces([[105.8, 10.3], [105.8, 10.3]], 0.5), []);
});

test('streak is drawn only with a value at the station and says it is not interpolation', () => {
  const source = readFileSync(new URL('../frontend/src/features/station-research.js', import.meta.url), 'utf8');
  assert.match(source, /!station\.location \|\| !station\.streak \|\| !Number\.isFinite\(reading\?\.ec_mS_m\) \|\| reading\?\.value_withheld/);
  assert.match(STREAK_LEGEND, /không phải nội suy/);
});
