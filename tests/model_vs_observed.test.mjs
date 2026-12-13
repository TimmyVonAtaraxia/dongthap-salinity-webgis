import test from 'node:test';
import assert from 'node:assert/strict';
import { summarySentence, servingSentence, segments } from '../frontend/src/features/model-vs-observed.js';

test('the one-day sentence compares the model with holding today’s reading', () => {
  assert.equal(summarySentence({ h: 1, stats: { n: 258, mae: 0.901, persistence_mae: 0.852 } }),
    'Dự báo ngày mai lệch trung bình 0,90 g/L; giữ số đo hôm nay lệch 0,85 g/L (258 ngày).');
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
