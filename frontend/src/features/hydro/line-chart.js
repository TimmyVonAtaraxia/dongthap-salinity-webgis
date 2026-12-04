/** Multi-series SVG line chart for hydrology time series. Missing values (null) break the line; nothing is
 *  interpolated or smoothed. Colours follow one colour-blind-safe palette and one meaning per colour. */
export const PALETTE = {
  model: '#0072B2', derived: '#56B4E9', surge: '#D55E00', fes: '#CC79A7', observed: '#009E73', other: '#E69F00', grey: '#6b7785',
};
const SVG = 'http://www.w3.org/2000/svg';
const nf = (d = 2) => new Intl.NumberFormat('vi-VN', { maximumFractionDigits: d, minimumFractionDigits: d });

export function niceTicks(lo, hi, target = 5) {
  if (!(hi > lo)) { lo -= 0.5; hi += 0.5; }
  const raw = (hi - lo) / target, mag = 10 ** Math.floor(Math.log10(raw)), norm = raw / mag;
  const step = (norm >= 5 ? 5 : norm >= 2 ? 2 : 1) * mag;
  const start = Math.floor(lo / step) * step, out = [];
  for (let v = start; v <= hi + step * 0.001; v += step) out.push(Number(v.toFixed(10)));
  return out;
}

/** Path segments broken at null values. Pure and tested. */
export function pathSegments(xs, ys, xOf, yOf) {
  const segs = [];
  let cur = [];
  for (let i = 0; i < xs.length; i++) {
    const y = ys[i];
    if (y === null || y === undefined || Number.isNaN(y)) { if (cur.length) segs.push(cur); cur = []; continue; }
    cur.push([xOf(xs[i]), yOf(y)]);
  }
  if (cur.length) segs.push(cur);
  return segs.map(s => s.map((p, i) => `${i ? 'L' : 'M'}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(''));
}

export function nearestIndex(xs, x) {
  let lo = 0, hi = xs.length - 1;
  while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (xs[mid] < x) lo = mid; else hi = mid; }
  return Math.abs(xs[lo] - x) <= Math.abs(xs[hi] - x) ? lo : hi;
}

function el(tag, attrs = {}, text) {
  const n = document.createElementNS(SVG, tag);
  for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, String(v));
  if (text !== undefined) n.textContent = text;
  return n;
}

/** series: [{name, color, dash?, width?, values: number|null[], unit, note?}]; xs: epoch ms. */
export function drawLines(container, { xs, series, yLabel, title, height = 260, width = Math.max(480, Math.round(container.clientWidth || 900)), xFormat, gaps = [], zeroLine = true, onPick }) {
  container.replaceChildren();
  const m = { left: 54, right: 14, top: 32, bottom: 30 };
  const vals = series.flatMap(s => s.values.filter(v => v !== null && v !== undefined && !Number.isNaN(v)));
  if (!xs.length || !vals.length) {
    const p = document.createElement('p'); p.className = 'hydro-empty'; p.textContent = 'Không có số liệu trong khoảng đã chọn. Không có giá trị nào được suy ra.'; container.append(p); return null;
  }
  const ticks = niceTicks(Math.min(...vals), Math.max(...vals));
  const yLo = ticks[0], yHi = ticks.at(-1), x0 = xs[0], x1 = xs.at(-1);
  const xOf = x => m.left + (x - x0) / (x1 - x0 || 1) * (width - m.left - m.right);
  const yOf = y => m.top + (yHi - y) / (yHi - yLo || 1) * (height - m.top - m.bottom);
  const svg = el('svg', { viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': title || yLabel });
  svg.classList.add('hydro-chart', 'line');
  svg.append(el('title', {}, title || yLabel));
  for (const g of gaps) {
    const a = Math.max(g.x0, x0), b = Math.min(g.x1, x1);
    if (b > a) svg.append(el('rect', { x: xOf(a), y: m.top, width: Math.max(xOf(b) - xOf(a), 1), height: height - m.top - m.bottom, class: 'gap' }));
  }
  for (const t of ticks) {
    svg.append(el('line', { x1: m.left, x2: width - m.right, y1: yOf(t), y2: yOf(t), class: t === 0 && zeroLine ? 'grid zero' : 'grid' }));
    svg.append(el('text', { x: m.left - 6, y: yOf(t) + 4, 'text-anchor': 'end', class: 'tick' }, nf(Math.abs(t) < 10 ? 1 : 0).format(t)));
  }
  svg.append(el('text', { x: 4, y: 12, class: 'axis-title' }, yLabel));
  const xt = niceTicks(0, 1, 6).map(f => x0 + f * (x1 - x0));
  for (const t of xt) {
    svg.append(el('line', { x1: xOf(t), x2: xOf(t), y1: m.top, y2: height - m.bottom, class: 'grid light' }));
    svg.append(el('text', { x: xOf(t), y: height - 10, 'text-anchor': 'middle', class: 'tick' }, (xFormat || (v => new Date(v).toISOString().slice(5, 13).replace('T', ' ') + 'h'))(t)));
  }
  for (const s of series) {
    for (const d of pathSegments(xs, s.values, xOf, yOf)) {
      svg.append(el('path', { d, fill: 'none', stroke: s.color, 'stroke-width': s.width || 1.6, 'stroke-dasharray': s.dash || 'none', 'stroke-linejoin': 'round' }));
    }
  }
  const cursor = el('line', { x1: 0, x2: 0, y1: m.top, y2: height - m.bottom, class: 'cursor', visibility: 'hidden' });
  const hit = el('rect', { x: m.left, y: m.top, width: width - m.left - m.right, height: height - m.top - m.bottom, fill: 'transparent' });
  svg.append(cursor, hit);
  const tip = document.createElement('div'); tip.className = 'hydro-tip'; tip.hidden = true;
  const wrap = document.createElement('div'); wrap.className = 'hydro-chart-host'; wrap.append(svg, tip);
  const legend = document.createElement('ul'); legend.className = 'hydro-legend';
  for (const s of series) {
    const li = document.createElement('li');
    const sw = document.createElement('i'); sw.className = 'line-sw'; sw.style.borderTop = `${s.width ? 3 : 2}px ${s.dash ? 'dashed' : 'solid'} ${s.color}`;
    li.append(sw, document.createTextNode(s.name + (s.note ? ` — ${s.note}` : '')));
    legend.append(li);
  }
  function show(event) {
    const box = svg.getBoundingClientRect();
    const px = (event.clientX - box.left) / box.width * width;
    const xv = x0 + (px - m.left) / (width - m.left - m.right) * (x1 - x0);
    const i = nearestIndex(xs, xv);
    cursor.setAttribute('x1', xOf(xs[i])); cursor.setAttribute('x2', xOf(xs[i])); cursor.setAttribute('visibility', 'visible');
    tip.hidden = false;
    tip.replaceChildren();
    const h = document.createElement('b'); h.textContent = new Date(xs[i]).toISOString().replace('T', ' ').slice(0, 16) + ' UTC'; tip.append(h);
    for (const s of series) {
      const v = s.values[i];
      const row = document.createElement('div');
      row.textContent = `${s.name}: ${v === null || v === undefined || Number.isNaN(v) ? 'không có dữ liệu' : nf(3).format(v) + ' ' + (s.unit || 'm')}`;
      row.style.color = s.color;
      tip.append(row);
    }
    const left = Math.min((event.clientX - box.left) + 12, box.width - 230);
    tip.style.left = `${Math.max(left, 4)}px`; tip.style.top = `${Math.max(event.clientY - box.top - 10, 4)}px`;
  }
  hit.addEventListener('pointermove', show);
  hit.addEventListener('pointerleave', () => { tip.hidden = true; cursor.setAttribute('visibility', 'hidden'); });
  if (onPick) hit.addEventListener('click', event => {
    const box = svg.getBoundingClientRect();
    const px = (event.clientX - box.left) / box.width * width;
    onPick(xs[nearestIndex(xs, x0 + (px - m.left) / (width - m.left - m.right) * (x1 - x0))]);
  });
  container.append(wrap, legend);
  return { xOf, yOf };
}

export function demean(values) {
  const ok = values.filter(v => v !== null && v !== undefined && !Number.isNaN(v));
  if (!ok.length) return values.slice();
  const mean = ok.reduce((a, b) => a + b, 0) / ok.length;
  return values.map(v => (v === null || v === undefined || Number.isNaN(v) ? null : v - mean));
}

/** Dot-and-whisker chart: items [{label, group, value, lo, hi, color, shape}] drawn as columns grouped by `group`. */
export function drawDots(container, { items, yLabel, title, refLine = null, height = 240, width = 900 }) {
  container.replaceChildren();
  const ok = items.filter(i => i.value !== null && i.value !== undefined);
  if (!ok.length) { const p = document.createElement('p'); p.className = 'hydro-empty'; p.textContent = 'Không có số liệu cho lựa chọn này.'; container.append(p); return; }
  const m = { left: 54, right: 14, top: 26, bottom: 46 };
  const all = ok.flatMap(i => [i.value, i.lo, i.hi].filter(v => v !== null && v !== undefined)).concat(refLine === null ? [] : [refLine]);
  const ticks = niceTicks(Math.min(0, ...all), Math.max(...all));
  const yLo = ticks[0], yHi = ticks.at(-1);
  const labels = [...new Set(items.map(i => i.label))];
  const colW = (width - m.left - m.right) / labels.length;
  const yOf = v => m.top + (yHi - v) / (yHi - yLo) * (height - m.top - m.bottom);
  const svg = el('svg', { viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': title || yLabel }); svg.classList.add('hydro-chart', 'dots');
  svg.append(el('title', {}, title || yLabel));
  for (const t of ticks) { svg.append(el('line', { x1: m.left, x2: width - m.right, y1: yOf(t), y2: yOf(t), class: 'grid' })); svg.append(el('text', { x: m.left - 6, y: yOf(t) + 4, 'text-anchor': 'end', class: 'tick' }, nf(1).format(t))); }
  if (refLine !== null) svg.append(el('line', { x1: m.left, x2: width - m.right, y1: yOf(refLine), y2: yOf(refLine), class: 'grid zero' }));
  svg.append(el('text', { x: 4, y: 10, class: 'axis-title' }, yLabel));
  labels.forEach((lab, k) => svg.append(el('text', { x: m.left + colW * (k + .5), y: height - 22, 'text-anchor': 'middle', class: 'tick' }, lab)));
  const groups = [...new Set(items.map(i => i.group))];
  items.forEach(i => {
    if (i.value === null || i.value === undefined) return;
    const k = labels.indexOf(i.label), gi = groups.indexOf(i.group);
    const x = m.left + colW * (k + .5) + (gi - (groups.length - 1) / 2) * Math.min(26, colW / (groups.length + 1));
    if (i.lo !== null && i.lo !== undefined && i.hi !== null && i.hi !== undefined) svg.append(el('line', { x1: x, x2: x, y1: yOf(i.lo), y2: yOf(i.hi), stroke: i.color, 'stroke-width': 2 }));
    const dot = i.shape === 'square' ? el('rect', { x: x - 5, y: yOf(i.value) - 5, width: 10, height: 10, fill: i.color }) : el('circle', { cx: x, cy: yOf(i.value), r: 5, fill: i.color });
    dot.append(el('title', {}, `${i.label} · ${i.group}: ${nf(3).format(i.value)}${i.lo !== null && i.lo !== undefined ? ` (${nf(3).format(i.lo)} – ${nf(3).format(i.hi)})` : ''}`));
    svg.append(dot);
  });
  const legend = document.createElement('ul'); legend.className = 'hydro-legend';
  groups.forEach(g => { const it = items.find(i => i.group === g); const li = document.createElement('li'); const sw = document.createElement('i'); sw.className = 'sw'; sw.style.background = it.color; sw.style.borderColor = it.color; li.append(sw, document.createTextNode(g)); legend.append(li); });
  container.append(svg, legend);
}

/** Scatter of {x, y, color} points with an optional straight line y = a + b x (least squares drawn by the caller). */
export function drawScatter(container, { points, xLabel, yLabel, title, line = null, height = 280, width = 520, legend = [] }) {
  container.replaceChildren();
  if (!points.length) { const p = document.createElement('p'); p.className = 'hydro-empty'; p.textContent = 'Không có số liệu.'; container.append(p); return; }
  const m = { left: 54, right: 14, top: 14, bottom: 40 };
  const xt = niceTicks(Math.min(...points.map(p => p.x)), Math.max(...points.map(p => p.x))), yt = niceTicks(Math.min(0, ...points.map(p => p.y)), Math.max(...points.map(p => p.y)));
  const xOf = v => m.left + (v - xt[0]) / (xt.at(-1) - xt[0]) * (width - m.left - m.right), yOf = v => m.top + (yt.at(-1) - v) / (yt.at(-1) - yt[0]) * (height - m.top - m.bottom);
  const svg = el('svg', { viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': title }); svg.classList.add('hydro-chart', 'scatter'); svg.append(el('title', {}, title));
  for (const t of yt) { svg.append(el('line', { x1: m.left, x2: width - m.right, y1: yOf(t), y2: yOf(t), class: 'grid' })); svg.append(el('text', { x: m.left - 6, y: yOf(t) + 4, 'text-anchor': 'end', class: 'tick' }, nf(1).format(t))); }
  for (const t of xt) { svg.append(el('line', { x1: xOf(t), x2: xOf(t), y1: m.top, y2: height - m.bottom, class: 'grid light' })); svg.append(el('text', { x: xOf(t), y: height - 22, 'text-anchor': 'middle', class: 'tick' }, nf(1).format(t))); }
  svg.append(el('text', { x: 4, y: 10, class: 'axis-title' }, yLabel)); svg.append(el('text', { x: (width + m.left) / 2, y: height - 4, 'text-anchor': 'middle', class: 'axis-title' }, xLabel));
  for (const p of points) { const c = el('circle', { cx: xOf(p.x), cy: yOf(p.y), r: 3, fill: p.color, 'fill-opacity': .7 }); if (p.title) c.append(el('title', {}, p.title)); svg.append(c); }
  if (line) svg.append(el('line', { x1: xOf(xt[0]), x2: xOf(xt.at(-1)), y1: yOf(line.a + line.b * xt[0]), y2: yOf(line.a + line.b * xt.at(-1)), stroke: '#354b53', 'stroke-width': 1.5, 'stroke-dasharray': '5 3' }));
  const ul = document.createElement('ul'); ul.className = 'hydro-legend';
  for (const l of legend) { const li = document.createElement('li'); const sw = document.createElement('i'); sw.className = 'sw'; sw.style.background = l.color; sw.style.borderColor = l.color; li.append(sw, document.createTextNode(l.text)); ul.append(li); }
  container.append(svg, ul);
}

export function linearFit(xs, ys) {
  const n = xs.length, mx = xs.reduce((a, b) => a + b, 0) / n, my = ys.reduce((a, b) => a + b, 0) / n;
  let sxy = 0, sxx = 0;
  for (let i = 0; i < n; i++) { sxy += (xs[i] - mx) * (ys[i] - my); sxx += (xs[i] - mx) ** 2; }
  const b = sxx ? sxy / sxx : 0;
  return { a: my - b * mx, b };
}
