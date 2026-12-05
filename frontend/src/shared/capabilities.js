/** Which server capabilities exist. In snapshot mode the database-backed endpoints are known to be absent:
 *  the interface says so instead of sending requests that can only answer 503. A real PostgreSQL error is never hidden. */
let mode = null, settle;
const ready = new Promise(resolve => { settle = resolve; });

export function setStorageMode(value) { mode = value || null; settle(); }

export async function databaseUnavailable() {
  await Promise.race([ready, new Promise(resolve => setTimeout(resolve, 5000))]);
  return mode === 'snapshot';
}

export const DATABASE_UNAVAILABLE_MESSAGE = 'Chức năng này cần cơ sở dữ liệu; chưa khả dụng ở chế độ bản chụp.';

/** Runs `call` only when the database capability is not known to be absent. */
export async function whenDatabase(call) {
  if (await databaseUnavailable()) throw new Error(DATABASE_UNAVAILABLE_MESSAGE);
  return call();
}
