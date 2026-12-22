import test from 'node:test';
import assert from 'node:assert/strict';
import { summarySentence, servingSentence, segments, timeChart, scatterChart } from '../frontend/src/features/model-vs-observed.js';

function fakeDoc() {
  class FakeEl {
    children = []; attrs = {}; textContent = '';
    constructor(tag) { this.tagName = tag; }
    setAttribute(k, v) { this.attrs[k] = String(v); }
    append(...kids) { this.children.push(...kids); }
  }
  return { createElementNS: (_, tag) => new FakeEl(tag) };
}

test('the one-day sentence compares the model with holding today’s reading', () => {
  assert.equal(summarySentence({ h: 1, stats: { n: 258, mae: 0.901, persistence_mae: 0.852 } }),
    'Dự báo trước 1 ngày lệch trung bình 0,90 g/L; giữ số đo hôm nay lệch 0,85 g/L (258 ngày).');
  assert.match(summarySentence({ h: 3, stats: { n: 5, mae: 1, persistence_mae: 1 } }), /^Dự báo trước 3 ngày/);
  assert.match(summarySentence({ h: 1, stats: { n: 0 } }), /Chưa có ngày/);
});

test('the serving decision is stated in words', () => {
  assert.match(servingSentence({ serving: { use_model: false, reason: 'NOT_BETTER_THAN_PERSISTENCE' } }), /dùng số đo cuối, vì mô hình không tốt hơn/);
  assert.match(servingSentence({ serving: { use_model: true } }), /dùng mô hình/);
});

test('a long gap breaks the observed line', () => {
  const runs = segments([{ date: '2026-01-01', v: 1 }, { date: '2026-01-02', v: 2 }, { date: '2026-03-01', v: 3 }], 'v');
  assert.deepEqual(runs.map(r => r.length), [2, 1]);
});

test('timeChart draws two continuous polylines and transparent hover targets', () => {
  const svg = timeChart(fakeDoc(), [
    { date: '2026-01-01', observed: 1.0, predicted: 1.2 },
    { date: '2026-01-02', observed: 2.0, predicted: 1.8 },
    { date: '2026-01-03', observed: 1.5, predicted: 1.6 },
  ], false);
  const polylines = svg.children.filter(c => c.tagName === 'polyline');
  assert.equal(polylines.length, 2);
  assert.equal(polylines[0].attrs.stroke, '#0f766e');
  assert.equal(polylines[1].attrs.stroke, '#ea580c');
  const circles = svg.children.filter(c => c.tagName === 'circle');
  assert.ok(circles.every(c => c.attrs.fill === 'transparent'));
});

test('scatterChart draws axis ticks and the Dự báo = Thực đo reference label', () => {
  const svg = scatterChart(fakeDoc(), [
    { date: '2026-01-01', observed: 1.0, predicted: 1.2 },
    { date: '2026-01-02', observed: 3.0, predicted: 2.5 },
  ]);
  const texts = svg.children.filter(c => c.tagName === 'text').map(c => c.textContent);
  assert.ok(texts.includes('Dự báo = Thực đo'));
  assert.ok(texts.includes('Dự báo cao hơn thực đo'));
  assert.ok(texts.includes('Dự báo thấp hơn thực đo'));
  assert.ok(texts.includes('0,00'));
});
