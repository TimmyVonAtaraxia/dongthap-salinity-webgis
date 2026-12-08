// Observed-versus-forecast line chart: y axis in g/L with light gridlines, a dashed 4 g/L reference line, legend,
// shaded gaps where the station has no observation, and a hover tooltip. Points are [target_date, observed, predicted, ...].
// Dates are TARGET dates (issue date + horizon); nothing here shifts them.
export const THRESHOLD = 4;
const DAY_MS = 86_400_000;
const W = 760, H = 300, M = { l: 54, r: 18, t: 40, b: 38 };
const NS = 'http://www.w3.org/2000/svg';
const stamp = date => Date.parse(`${date}T00:00:00Z`);
const num = (v, digits = 2) => (Number.isFinite(v) ? v.toLocaleString('vi-VN', { minimumFractionDigits: digits, maximumFractionDigits: digits }) : '—');

/** At most `count` round tick values from 0 up to a round maximum >= max. */
export function niceTicks(max, count = 5) {
  const top = Math.max(max, 1e-9), raw = top / Math.max(count - 1, 1);
  const power = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map(m => m * power).find(s => s >= raw) || 10 * power;
  const ticks = [];
  for (let v = 0; v < top + step * 0.999; v += step) { ticks.push(Number(v.toFixed(10))); if (v >= top - 1e-12) break; }
  return ticks;
}

/** `count` evenly spaced timestamps from t0 to t1 (inclusive), fewer when the span is a single day. */
export function timeTicks(t0, t1, count = 6) {
  if (t1 <= t0) return [t0];
  return Array.from({ length: count }, (_, i) => Math.round(t0 + (t1 - t0) * i / (count - 1)));
}

/** Index pairs [i, i+1] whose time distance exceeds maxGapMs. */
export function findGaps(times, maxGapMs = 1.5 * DAY_MS) {
  const out = [];
  for (let i = 1; i < times.length; i++) if (times[i] - times[i - 1] > maxGapMs) out.push([i - 1, i]);
  return out;
}

export function nearestIndex(times, t) {
  let best = 0;
  for (let i = 1; i < times.length; i++) if (Math.abs(times[i] - t) < Math.abs(times[best] - t)) best = i;
  return best;
}

/** Plot geometry for a set of points; null when there is nothing to draw. */
export function chartModel(points) {
  const rows = (points || []).filter(p => p && p[0]);
  if (!rows.length) return null;
  const times = rows.map(p => stamp(p[0]));
  const t0 = Math.min(...times), t1 = Math.max(...times);
  const values = rows.flatMap(p => [p[1], p[2]]).filter(Number.isFinite);
  const ticks = niceTicks(Math.max(...values, THRESHOLD) * 1.04, 5);
  const top = ticks.at(-1);
  const x = t => M.l + (t1 === t0 ? 0.5 : (t - t0) / (t1 - t0)) * (W - M.l - M.r);
  const y = v => H - M.b - v / top * (H - M.t - M.b);
  return { rows, times, t0, t1, ticks, top, x, y, xTicks: timeTicks(t0, t1, Math.min(6, Math.max(2, Math.ceil((t1 - t0) / DAY_MS) + 1))) };
}

export function forecastChart(doc, points, { unit = 'g/L', observedLabel = 'Thực đo (Quan trắc)', forecastLabel = 'Dự báo hồi cứu' } = {}) {
  const model = chartModel(points);
  if (!model) return null;
  const { rows, times, x, y } = model;
  const wrap = doc.createElement('div'); wrap.className = 'fc-chart';
  const svg = doc.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.setAttribute('class', 'fc-svg'); svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', `${observedLabel} và ${forecastLabel}, ${rows.length} ngày từ ${rows[0][0]} đến ${rows.at(-1)[0]}, trục dọc 0 đến ${num(model.top, 1)} ${unit}`);
  const add = (tag, attrs, text, parent = svg) => {
    const el = doc.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
    if (text !== undefined) el.textContent = text;
    parent.append(el); return el;
  };
  // gaps in observation: light band, so a break in the line is not read as a drawing fault
  const obsTimes = rows.filter(p => Number.isFinite(p[1])).map(p => stamp(p[0]));
  for (const [a, b] of findGaps(obsTimes)) {
    const x0 = x(obsTimes[a]), x1 = x(obsTimes[b]);
    add('rect', { x: x0, y: M.t, width: x1 - x0, height: H - M.t - M.b, fill: '#eef2f6' });
    if (x1 - x0 > 90) add('text', { x: (x0 + x1) / 2, y: M.t + 14, 'text-anchor': 'middle', 'font-size': 11, fill: '#64748b' }, 'Khuyết số liệu quan trắc');
  }
  for (const tick of model.ticks) {
    add('line', { x1: M.l, x2: W - M.r, y1: y(tick), y2: y(tick), stroke: '#e2e8f0', 'stroke-width': 1 });
    add('text', { x: M.l - 8, y: y(tick) + 4, 'text-anchor': 'end', 'font-size': 11, fill: '#475569' }, num(tick, tick % 1 ? 1 : 0));
  }
  add('text', { x: 6, y: M.t - 12, 'font-size': 11, fill: '#475569' }, unit);
  add('line', { x1: M.l, x2: W - M.r, y1: H - M.b, y2: H - M.b, stroke: '#94a3b8' });
  for (const t of model.xTicks) {
    add('line', { x1: x(t), x2: x(t), y1: H - M.b, y2: H - M.b + 4, stroke: '#94a3b8' });
    const label = new Date(t).toISOString().slice(0, 10).split('-').reverse().join('/');
    add('text', { x: Math.min(Math.max(x(t), M.l + 24), W - M.r - 24), y: H - M.b + 18, 'text-anchor': 'middle', 'font-size': 11, fill: '#475569' }, label);
  }
  // 4 g/L reference
  add('line', { x1: M.l, x2: W - M.r, y1: y(THRESHOLD), y2: y(THRESHOLD), stroke: '#dc2626', 'stroke-width': 1.2, 'stroke-dasharray': '6 4' });
  add('text', { x: W - M.r - 4, y: y(THRESHOLD) - 5, 'text-anchor': 'end', 'font-size': 11, fill: '#b91c1c' }, `Ngưỡng cảnh báo ${THRESHOLD} g/L`);
  const draw = (index, color, width, dash) => {
    let run = [];
    const flush = () => {
      if (run.length > 1) add('polyline', { fill: 'none', stroke: color, 'stroke-width': width, 'stroke-linejoin': 'round', ...(dash ? { 'stroke-dasharray': dash } : {}), points: run.map(r => r.join(',')).join(' ') });
      else if (run.length) add('circle', { cx: run[0][0], cy: run[0][1], r: 2, fill: color });
      run = [];
    };
    let last = null;
    rows.forEach((p, i) => {
      if (!Number.isFinite(p[index])) { flush(); last = null; return; }
      if (last !== null && times[i] - last > 1.5 * DAY_MS) flush();
      run.push([x(times[i]).toFixed(1), y(p[index]).toFixed(1)]); last = times[i];
    });
    flush();
  };
  draw(2, '#0d9488', 1.8, '5 3');
  draw(1, '#0f172a', 2.2, null);
  // legend, top left
  add('line', { x1: M.l, x2: M.l + 26, y1: 14, y2: 14, stroke: '#0f172a', 'stroke-width': 2.2 });
  add('text', { x: M.l + 32, y: 18, 'font-size': 12, fill: '#0f172a' }, observedLabel);
  add('line', { x1: M.l + 190, x2: M.l + 216, y1: 14, y2: 14, stroke: '#0d9488', 'stroke-width': 1.8, 'stroke-dasharray': '5 3' });
  add('text', { x: M.l + 222, y: 18, 'font-size': 12, fill: '#0f172a' }, forecastLabel);
  add('rect', { x: M.l + 350, y: 8, width: 14, height: 11, fill: '#eef2f6', stroke: '#cbd5e1' });
  add('text', { x: M.l + 370, y: 18, 'font-size': 12, fill: '#475569' }, 'Khuyết quan trắc');
  // hover
  const guide = add('line', { y1: M.t, y2: H - M.b, stroke: '#64748b', 'stroke-width': 1, visibility: 'hidden' });
  const dotObs = add('circle', { r: 3.5, fill: '#0f172a', visibility: 'hidden' });
  const dotFc = add('circle', { r: 3.5, fill: '#0d9488', visibility: 'hidden' });
  const tip = doc.createElement('div'); tip.className = 'fc-tip'; tip.hidden = true; tip.setAttribute('role', 'status');
  const hide = () => { tip.hidden = true; for (const el of [guide, dotObs, dotFc]) el.setAttribute('visibility', 'hidden'); };
  const show = event => {
    const box = svg.getBoundingClientRect();
    const px = (event.clientX - box.left) / box.width * W;
    const i = nearestIndex(times, model.t0 + (px - M.l) / (W - M.l - M.r) * (model.t1 - model.t0));
    const [date, observed, predicted] = rows[i];
    guide.setAttribute('x1', x(times[i])); guide.setAttribute('x2', x(times[i])); guide.setAttribute('visibility', 'visible');
    for (const [dot, v] of [[dotObs, observed], [dotFc, predicted]]) {
      if (Number.isFinite(v)) { dot.setAttribute('cx', x(times[i])); dot.setAttribute('cy', y(v)); dot.setAttribute('visibility', 'visible'); } else dot.setAttribute('visibility', 'hidden');
    }
    const error = Number.isFinite(observed) && Number.isFinite(predicted) ? Math.abs(predicted - observed) : null;
    tip.replaceChildren();
    for (const [text, strong] of [[date, true], [`${observedLabel}: ${Number.isFinite(observed) ? `${num(observed)} ${unit}` : 'không có số đo'}`], [`${forecastLabel}: ${Number.isFinite(predicted) ? `${num(predicted)} ${unit}` : '—'}`], [`Sai số tuyệt đối: ${error === null ? '—' : `${num(error)} ${unit}`}`]]) {
      const line = doc.createElement(strong ? 'strong' : 'span'); line.textContent = text; tip.append(line);
    }
    tip.hidden = false;
    const left = x(times[i]) / W * box.width;
    tip.style.left = `${left > box.width * 0.62 ? left - tip.offsetWidth - 12 : left + 12}px`;
    tip.style.top = '36px';
  };
  svg.addEventListener('mousemove', show); svg.addEventListener('mouseleave', hide);
  svg.addEventListener('touchstart', e => show(e.touches[0]), { passive: true });
  wrap.append(svg, tip);
  return wrap;
}
