import assert from 'node:assert/strict';
import test from 'node:test';
import { prospectiveSummary, issueCells } from '../frontend/src/features/daily-forecast.js';

test('prospective summary shows sample size, paired MAE and low-sample limitation', () => {
  const text=prospectiveSummary({ n: 2, mae_mS_m: 10, persistence_mae_mS_m: 20 });
  assert.match(text,/2 đã chấm/);
  assert.match(text,/10/); assert.match(text,/20/);
  assert.match(text,/chưa đủ mẫu để kết luận/);
  assert.doesNotMatch(prospectiveSummary({ n:30, mae_mS_m:10, persistence_mae_mS_m:20 }),/chưa đủ/);
});

test('issue row exposes actual prediction, observed label and error', () => {
  const cells=issueCells({ issue_date:'2026-12-01', h:7, status:'ISSUED', model:'ridge',
    ec_mS_m:100, observed_ec_mS_m:110, abs_error:10, eligible:true });
  assert.equal(cells[0],'2026-12-01'); assert.equal(cells[1],'7');
  assert.ok(cells.some(s=>s.includes('100'))); assert.ok(cells.some(s=>s.includes('110')));
});
