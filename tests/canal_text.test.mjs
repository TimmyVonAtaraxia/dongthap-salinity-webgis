import test from 'node:test';
import assert from 'node:assert/strict';
import { canalSentence, cellColors } from '../frontend/src/shared/canal-text.js';

const thresholds = { open_below_ec_ms_m: 156.25, close_at_or_above_ec_ms_m: 625 };

test('a canal is described as an estimate, with the water distance and the gate caveat', () => {
  const text = canalSentence({ value: 2.1, km: 4, basis: 'OBSERVED', thresholds });
  assert.match(text, /^Ước tính độ mặn nước tại đoạn kênh gần vị trí này: mặn nhẹ, 2,10 g\/L\./);
  assert.match(text, /Trạm gần nhất cách 4,0 km theo đường nước/);
  assert.match(text, /cống đang đóng/);
  assert.match(canalSentence({ value: 0.2, km: 1, basis: 'FORECAST', thresholds }), /số dự báo/);
  assert.equal(canalSentence({ value: null, km: null, basis: 'OBSERVED', thresholds }), 'Chưa đủ dữ liệu để ước tính.');
});

test('cells take their segment colour, flipped so north is up; unknown segments stay empty', () => {
  const grid = { rows: 2, columns: 2 };
  const painted = cellColors(grid, [[0, 0, 0], [1, 1, 1]], [5, null], thresholds);
  assert.deepEqual(painted, [{ x: 0, y: 1, level: 'risk' }]);
});
