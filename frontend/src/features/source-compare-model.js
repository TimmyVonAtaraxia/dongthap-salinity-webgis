// Pure helpers for the station source comparison (no DOM, testable in Node).
export const PRECISION = { DAY: 'theo ngày', DAY_ONLY: 'chỉ biết ngày', PERIOD: 'cực đại kỳ', TIME: 'giờ đo' };

/** Query string for the compare endpoints. */
export function compareQuery({ from, to, resolution, series }) {
  const q = new URLSearchParams({ date_from: from, date_to: to, resolution });
  if (series?.length) q.set('series', series.join(','));
  return q.toString();
}

/** When one value was measured: real clock time, the measuring window, or day precision. */
export function whenText(p) {
  if (p.time_local) return `${p.date} ${p.time_local.slice(0, 5)}`;
  if (p.period_start && p.period_end && p.period_start.slice(0, 10) !== p.period_end.slice(0, 10)) {
    return `${p.period_start.slice(0, 10)} → ${p.period_end.slice(0, 10)}`;
  }
  return `${p.date} (${PRECISION[p.time_precision] || 'theo ngày'})`;
}

/** Plot time (ms, UTC+7 read as wall clock) of one point; monthly maxima sit on the day of the maximum. */
export function pointTime(p, resolution) {
  if (resolution === 'month') return Date.parse(`${p.max_day}T12:00:00Z`);
  const clock = p.time_local ? p.time_local.slice(0, 5) : '12:00';
  return Date.parse(`${p.date}T${clock}:00Z`);
}

/** 4–5 rounded gridline values covering [low, high]. */
export function niceTicks(low, high, count = 4) {
  const span = high - low || Math.abs(high) || 1;
  const raw = span / count;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => s >= raw) || raw;
  const start = Math.floor(low / step) * step;
  const ticks = [];
  for (let v = start; v <= high + step * 1e-9 && ticks.length < 7; v += step) ticks.push(Number(v.toFixed(6)));
  if (ticks[ticks.length - 1] < high) ticks.push(Number((ticks[ticks.length - 1] + step).toFixed(6)));
  return ticks;
}

/** About `count` evenly spaced x labels (ms) between t0 and t1, snapped to day starts. */
export function timeTicks(t0, t1, count = 6) {
  const day = 86_400_000;
  const step = Math.max(day, Math.ceil((t1 - t0) / count / day) * day);
  const out = [];
  for (let t = Math.ceil(t0 / day) * day; t <= t1; t += step) out.push(t);
  return out;
}

