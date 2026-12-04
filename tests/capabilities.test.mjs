import test from 'node:test';
import assert from 'node:assert/strict';
import { setStorageMode, whenDatabase, DATABASE_UNAVAILABLE_MESSAGE } from '../frontend/src/shared/capabilities.js';

test('snapshot mode: database-backed call is not sent and the reason is stated', async () => {
  let sent = 0;
  setStorageMode('snapshot');
  await assert.rejects(() => whenDatabase(async () => { sent++; }), { message: DATABASE_UNAVAILABLE_MESSAGE });
  assert.equal(sent, 0);
});
test('postgres or unknown mode: the call goes through and real errors are not hidden', async () => {
  setStorageMode('postgres');
  assert.equal(await whenDatabase(async () => 'ok'), 'ok');
  await assert.rejects(() => whenDatabase(async () => { throw new Error('503 từ máy chủ'); }), { message: '503 từ máy chủ' });
});
