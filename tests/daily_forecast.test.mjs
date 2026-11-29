import assert from 'node:assert/strict';
import test from 'node:test';
import { requestJSON } from '../frontend/src/api.js';
import { fetchDailyPrediction, predictionSummary, predictionError } from '../frontend/src/features/daily-forecast.js';

test('daily forecast sends the selected station, issue date and horizon', async () => {
  const api = path => requestJSON(path, { fetcher: async url => {
    assert.equal(url, '/api/v1/daily/predict?station=RACH_MUONG&issue_date=2026-02-04&h=3');
    return new Response(JSON.stringify({ ec_mS_m: 625, target_date: '2026-02-07', model: 'persistence', gate_status: 'NOT_APPLICABLE' }));
  } });
  const result = await fetchDailyPrediction({ station: 'RACH_MUONG', issue_date: '2026-02-04', h: 3 }, api);
  assert.match(predictionSummary(result), /4,00 g\/L/);
  assert.match(predictionSummary(result), /Persistence/);
  assert.match(predictionSummary(result), /Thử nghiệm thăm dò/);
});

test('daily forecast lists features from a 422 response', async () => {
  const api = path => requestJSON(path, { fetcher: async () => new Response(JSON.stringify({
    detail: { message: 'Thiếu dữ liệu đầu vào', missing_features: ['ec_t', 'msl_t'] },
  }), { status: 422 }) });
  await assert.rejects(fetchDailyPrediction({ station: 'VAM_KENH', issue_date: '2026-02-04', h: 1 }, api),
    error => /ec_t, msl_t/.test(predictionError(error)));
});

test('daily summary shows fallback and optimistic holdout limitation', () => {
  const summary = predictionSummary({ target_date: '2026-02-26', ec_mS_m: 150,
    model: 'persistence', gate_status: 'NOT_APPLICABLE',
    fallback_reason: 'Thiếu vamkenh_wl_t1; dùng persistence.',
    selection_limitation: 'Chọn trên holdout nên chỉ số holdout lạc quan.' });
  assert.match(summary, /Persistence/);
  assert.match(summary, /Thiếu vamkenh_wl_t1/);
  assert.match(summary, /holdout lạc quan/);
});

test('daily forecast displays stale EC 422 message', async () => {
  const api = path => requestJSON(path, { fetcher: async () => new Response(JSON.stringify({
    detail: 'EC công bố gần nhất đã cũ 174 ngày',
  }), { status: 422 }) });
  await assert.rejects(fetchDailyPrediction({ station: 'RACH_MUONG', issue_date: '2026-11-20', h: 1 }, api),
    error => predictionError(error) === 'EC công bố gần nhất đã cũ 174 ngày');
});
