// Small inline chart. Items share one x axis; style is 'solid' (measured), 'dashed' (forecast) or 'held' (last reading kept).
const NS = 'http://www.w3.org/2000/svg';
const W = 260, H = 84, L = 8, R = 8, T = 14, B = 16;

export function sparkline(doc, items, { label, format = v => String(v), tickLabel = x => x, className = '' } = {}) {
  const el = (name, attrs = {}, text) => {
    const n = doc.createElementNS(NS, name);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    if (text != null) n.textContent = text;
    return n;
  };
  const svg = el('svg', { viewBox: `0 0 ${W} ${H}`, class: `spark ${className}`.trim(), role: 'img', 'aria-label': label });
  const values = items.map(i => i.value).filter(Number.isFinite);
  if (!values.length) return null;
  const low = Math.min(...values), high = Math.max(...values), span = high - low || 1;
  const x = i => L + (items.length > 1 ? i * (W - L - R) / (items.length - 1) : (W - L - R) / 2);
  const y = v => T + (high - v) * (H - T - B) / span;
  for (let i = 1; i < items.length; i++) {
    const a = items[i - 1], b = items[i];
    if (!Number.isFinite(a.value) || !Number.isFinite(b.value)) continue;
    svg.append(el('line', { x1: x(i - 1), y1: y(a.value), x2: x(i), y2: y(b.value), class: `spark-${b.style || 'solid'}` }));
  }
  items.forEach((item, i) => {
    if (!Number.isFinite(item.value)) return;
    const dot = el('circle', { cx: x(i), cy: y(item.value), r: item.style === 'held' ? 3 : 2.2, class: `spark-dot spark-dot-${item.style || 'solid'}` });
    dot.append(el('title', {}, `${tickLabel(item.x)}: ${format(item.value)}${item.style === 'held' ? ' (giữ số đo cuối)' : item.style === 'dashed' ? ' (dự báo)' : ''}`));
    svg.append(dot);
  });
  svg.append(el('text', { x: L, y: 9 }, `thấp ${format(low)} · cao ${format(high)}`),
    el('text', { x: L, y: H - 3 }, tickLabel(items[0].x)), el('text', { x: W - R, y: H - 3, 'text-anchor': 'end' }, tickLabel(items.at(-1).x)));
  return svg;
}

/** Bars on one x axis: dark = measured, light = forecast, dashed outline = last reading kept. `lines` are level marks. */
export function barChart(doc, items, { label, format = v => String(v), tickLabel = x => x, lines = [] } = {}) {
  const el = (name, attrs = {}, text) => {
    const n = doc.createElementNS(NS, name);
    for (const [k, v] of Object.entries(attrs)) n.setAttribute(k, v);
    if (text != null) n.textContent = text;
    return n;
  };
  const values = items.map(i => i.value).filter(Number.isFinite);
  if (!values.length) return null;
  const high = Math.max(...values, ...lines) || 1, step = (W - L - R) / items.length;
  const y = v => T + (high - Math.max(0, v)) * (H - T - B) / high;
  const svg = el('svg', { viewBox: `0 0 ${W} ${H}`, class: 'spark', role: 'img', 'aria-label': label });
  items.forEach((item, i) => {
    if (!Number.isFinite(item.value)) return;
    const bar = el('rect', { x: L + i * step + 1, y: y(item.value), width: Math.max(2, step - 2),
      height: Math.max(1, H - B - y(item.value)), class: `spark-bar spark-bar-${item.style || 'solid'}` });
    bar.append(el('title', {}, `${tickLabel(item.x)}: ${format(item.value)}${item.style === 'held' ? ' (giữ số đo cuối)' : item.style === 'dashed' ? ' (dự báo)' : ''}`));
    svg.append(bar);
    if (item.mark) svg.append(el('text', { x: L + (i + 0.5) * step, y: y(item.value) - 2, 'text-anchor': 'middle' }, item.mark));
  });
  for (const line of lines) svg.append(el('line', { x1: L, x2: W - R, y1: y(line), y2: y(line), class: 'spark-mark' }));
  svg.append(el('text', { x: L, y: 9 }, `cao nhất ${format(Math.max(...values))}`),
    el('text', { x: L, y: H - 3 }, tickLabel(items[0].x)), el('text', { x: W - R, y: H - 3, 'text-anchor': 'end' }, tickLabel(items.at(-1).x)));
  return svg;
}
