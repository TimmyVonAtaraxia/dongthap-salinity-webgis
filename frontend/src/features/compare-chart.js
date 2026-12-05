// Observed, stored out-of-sample predictions and hindcast of one station, drawn as three distinct marks.
const day = stamp => Date.parse(`${stamp}T00:00:00Z`);

/** Common scales of the three series; null when nothing may be shown. Pure. */
export function compareScale(data) {
  const all = [...(data.observed || []), ...(data.model_on_observed_days || []), ...(data.hindcast_on_missing_days || [])];
  if (!all.length) return null;
  const times = all.map(([d]) => day(d)), t0 = Math.min(...times), t1 = Math.max(...times);
  const top = Math.max(...all.map(([, v]) => v), 0.1);
  return { x: d => 28 + (t1 === t0 ? 0.5 : (day(d) - t0) / (t1 - t0)) * 306, y: v => 104 - v / top * 96, top, first: new Date(t0).toISOString().slice(0, 10), last: new Date(t1).toISOString().slice(0, 10) };
}

export function compareChart(doc, data) {
  const scale = compareScale(data);
  if (!scale) return null;
  const ns = 'http://www.w3.org/2000/svg';
  const svg = doc.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 340 120'); svg.setAttribute('class', 'research-chart'); svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', `Thực đo và mô hình, ${scale.first} đến ${scale.last}, cao nhất ${scale.top.toFixed(2)} g/L`);
  const add = (tag, attributes, content) => {
    const element = doc.createElementNS(ns, tag);
    for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
    if (content) element.textContent = content;
    svg.append(element);
  };
  add('line', { x1: 28, y1: 104, x2: 334, y2: 104, stroke: '#94a3b8' });
  add('text', { x: 2, y: 10, 'font-size': 8 }, `${scale.top.toFixed(1)} g/L`);
  add('text', { x: 28, y: 116, 'font-size': 8 }, scale.first);
  add('text', { x: 334, y: 116, 'font-size': 8, 'text-anchor': 'end' }, scale.last);
  const model = data.model_on_observed_days || [];
  let run = [];
  const flush = () => { if (run.length > 1) add('polyline', { points: run.map(([d, v]) => `${scale.x(d).toFixed(1)},${scale.y(v).toFixed(1)}`).join(' '), fill: 'none', stroke: '#c0841a', 'stroke-width': 0.9 }); run = []; };
  for (const point of model) { if (run.length && day(point[0]) - day(run.at(-1)[0]) > 1.5 * 86_400_000) flush(); run.push(point); }
  flush();
  for (const [d, v] of data.hindcast_on_missing_days || []) add('circle', { cx: scale.x(d).toFixed(1), cy: scale.y(v).toFixed(1), r: 1.2, fill: 'none', stroke: '#7c3aed', 'stroke-width': 0.6 });
  for (const [d, v] of data.observed || []) add('circle', { cx: scale.x(d).toFixed(1), cy: scale.y(v).toFixed(1), r: 1.2, fill: '#0d9488' });
  return svg;
}
