// Observed, stored out-of-sample predictions and hindcast of one station, rendered as a readable interactive chart.
import { plotPointerRatio } from './station-page-model.js';
import { chartLegend } from '../shared/chart-legend.js';

const day = stamp => Date.parse(`${stamp}T00:00:00Z`);
const fmt = (value, digits = 2) => (Number.isFinite(value) ? value.toLocaleString('vi-VN', { maximumFractionDigits: digits }) : '—');

/** Common scales of the three series; null when nothing may be shown. Pure. */
export function compareScale(data) {
  const all = [...(data.observed || []), ...(data.model_on_observed_days || []), ...(data.hindcast_on_missing_days || [])];
  if (!all.length) return null;
  const times = all.map(([d]) => day(d)), t0 = Math.min(...times), t1 = Math.max(...times);
  const top = Math.max(...all.map(([, v]) => v), 0.1);
  return { x: d => 28 + (t1 === t0 ? 0.5 : (day(d) - t0) / (t1 - t0)) * 306, y: v => 104 - v / top * 96, top, first: new Date(t0).toISOString().slice(0, 10), last: new Date(t1).toISOString().slice(0, 10) };
}

/** Pure summary statistics for observed, model predictions and guest withholding state. */
export function compareStats(data) {
  const observed = data?.observed || [];
  const model = data?.model_on_observed_days || [];
  const hindcast = data?.hindcast_on_missing_days || [];
  const obsCount = observed.length;
  let obsMax = null, obsMaxDate = null, obsMin = null, obsSum = 0, daysGe1 = 0, daysGe4 = 0;
  for (const [d, v] of observed) {
    if (!Number.isFinite(v)) continue;
    obsSum += v;
    if (obsMax === null || v > obsMax) { obsMax = v; obsMaxDate = d; }
    if (obsMin === null || v < obsMin) obsMin = v;
    if (v >= 1) daysGe1 += 1;
    if (v >= 4) daysGe4 += 1;
  }
  const obsMap = new Map(observed);
  const diffs = [];
  for (const [d, v] of model) {
    if (obsMap.has(d) && Number.isFinite(v) && Number.isFinite(obsMap.get(d))) {
      diffs.push(v - obsMap.get(d));
    }
  }
  const pairedN = diffs.length;
  const mae = pairedN ? diffs.reduce((s, d) => s + Math.abs(d), 0) / pairedN : null;
  const bias = pairedN ? diffs.reduce((s, d) => s + d, 0) / pairedN : null;
  const serverModelTotal = (data?.counts?.model_on_observed_days || 0) + (data?.counts?.hindcast_on_missing_days || 0);
  const modelWithheld = Boolean(serverModelTotal > 0 && model.length === 0 && hindcast.length === 0);
  return {
    obsCount,
    obsMax,
    obsMaxDate,
    obsMin,
    obsAvg: obsCount ? obsSum / obsCount : null,
    daysGe1,
    daysGe4,
    modelCount: model.length,
    hindcastCount: hindcast.length,
    pairedN,
    mae,
    bias,
    modelWithheld,
  };
}

function makeEl(doc, tag, className, text) {
  const el = doc.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined) el.textContent = text;
  return el;
}

function drawSegmentedRuns(add, points, x, y, stroke, width, dash = null, opacity = 1) {
  let run = [];
  const flush = () => {
    if (run.length > 1) {
      const attrs = {
        points: run.map(([d, v]) => `${x(d).toFixed(1)},${y(v).toFixed(1)}`).join(' '),
        fill: 'none',
        stroke,
        'stroke-width': width,
        opacity,
      };
      if (dash) attrs['stroke-dasharray'] = dash;
      add('polyline', attrs);
    }
    run = [];
  };
  for (const point of points) {
    if (run.length && day(point[0]) - day(run.at(-1)[0]) > 1.5 * 86_400_000) flush();
    run.push(point);
  }
  flush();
}

export function compareChart(doc, data) {
  const scale = compareScale(data);
  if (!scale) return null;
  const stats = compareStats(data);
  const ns = 'http://www.w3.org/2000/svg';
  const wrap = makeEl(doc, 'div', 'st-chart-wrap');

  const legendItems = [
    { kind: 'line-dot', color: '#0f766e', label: `Thực đo (${stats.obsCount} ngày)` },
    ...(stats.modelCount ? [{ kind: 'line-dot', color: '#c0841a', label: `Mô hình ngày có đo (${stats.modelCount})` }] : []),
    ...(stats.hindcastCount ? [{ kind: 'dot-hollow', color: '#7c3aed', label: `Tái dựng ngày thiếu đo (${stats.hindcastCount})` }] : []),
    { kind: 'dashed', color: '#d97706', label: 'Ngưỡng 1 g/L' },
    { kind: 'dashed', color: '#dc2626', label: 'Ngưỡng 4 g/L' },
  ];
  const legend = chartLegend(doc, legendItems, {
    className: 'st-chart-legend',
    meta: stats.modelWithheld ? 'Đường mô hình: cần đăng nhập nhân viên để xem' : '',
  });

  const kpiBar = makeEl(doc, 'div', 'st-summary-bar');
  if (stats.obsCount) {
    kpiBar.append(
      makeEl(doc, 'span', 'st-badge st-badge-info', `Cao nhất: ${fmt(stats.obsMax, 2)} g/L (${stats.obsMaxDate})`),
      makeEl(doc, 'span', 'st-badge st-badge-muted', `Trung bình: ${fmt(stats.obsAvg, 2)} g/L`),
      makeEl(doc, 'span', 'st-badge st-badge-warn', `≥ 1 g/L: ${stats.daysGe1} ngày`),
      makeEl(doc, 'span', 'st-badge st-badge-bad', `≥ 4 g/L: ${stats.daysGe4} ngày`),
    );
  }
  if (stats.pairedN) {
    kpiBar.append(makeEl(doc, 'span', 'st-badge st-badge-model', `MAE đối chiếu: ${fmt(stats.mae, 2)} g/L (${stats.pairedN} ngày trùng)`));
  }

  const W = 760, H = 250, M = { l: 54, r: 18, t: 24, b: 36 };
  const t0 = day(scale.first), t1 = day(scale.last);
  const yMax = Math.max(scale.top * 1.12, scale.top >= 1 ? 4.5 : 1.2);
  const x = d => M.l + (t1 === t0 ? 0.5 : (day(d) - t0) / (t1 - t0)) * (W - M.l - M.r);
  const y = v => H - M.b - (v / yMax) * (H - M.t - M.b);

  const svg = doc.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  svg.setAttribute('class', 'st-svg research-chart');
  svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', `Thực đo và mô hình, ${scale.first} đến ${scale.last}, cao nhất ${scale.top.toFixed(2)} g/L`);
  const add = (tag, attributes, content, parent = svg) => {
    const element = doc.createElementNS(ns, tag);
    for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, String(value));
    if (content !== undefined) element.textContent = content;
    parent.append(element);
    return element;
  };

  for (let i = 0; i <= 4; i++) {
    const val = (yMax * i) / 4;
    add('line', { x1: M.l, x2: W - M.r, y1: y(val).toFixed(1), y2: y(val).toFixed(1), stroke: i === 0 ? '#94a3b8' : '#e2e8f0', 'stroke-width': 1 });
    add('text', { x: M.l - 7, y: (y(val) + 4).toFixed(1), 'text-anchor': 'end', 'font-size': 11, fill: '#475569' }, fmt(val, 1));
  }
  add('text', { x: 6, y: M.t - 8, 'font-size': 11, fill: '#475569' }, 'Độ mặn (g/L)');

  for (const [thr, color, lbl] of [[1, '#d97706', 'Ngưỡng 1 g/L'], [4, '#dc2626', 'Ngưỡng 4 g/L']]) {
    if (thr <= yMax) {
      const ty = y(thr).toFixed(1);
      add('line', { x1: M.l, x2: W - M.r, y1: ty, y2: ty, stroke: color, 'stroke-width': 1.3, 'stroke-dasharray': '5 4' });
      add('text', { x: W - M.r - 4, y: Number(ty) - 4, 'text-anchor': 'end', 'font-size': 10.5, fill: color, 'font-weight': 600 }, lbl);
    }
  }

  const tickCount = t1 > t0 ? 5 : 1;
  let lastTickX = -Infinity;
  for (let i = 0; i < tickCount; i++) {
    const stamp = tickCount === 1 ? t0 : t0 + ((t1 - t0) * i) / (tickCount - 1);
    const iso = new Date(stamp).toISOString().slice(0, 10);
    const tx = M.l + (tickCount === 1 ? 0.5 : i / (tickCount - 1)) * (W - M.l - M.r);
    if (i > 0 && i < tickCount - 1 && tx - lastTickX < 90) continue;
    lastTickX = tx;
    const anchor = i === 0 && tickCount > 1 ? 'start' : (i === tickCount - 1 && tickCount > 1 ? 'end' : 'middle');
    add('text', { x: tx.toFixed(1), y: H - 10, 'text-anchor': anchor, 'font-size': 10.5, fill: '#475569' }, iso);
  }

  const observed = [...(data.observed || [])].sort((a, b) => a[0].localeCompare(b[0]));
  const model = [...(data.model_on_observed_days || [])].sort((a, b) => a[0].localeCompare(b[0]));
  const hindcast = [...(data.hindcast_on_missing_days || [])].sort((a, b) => a[0].localeCompare(b[0]));

  drawSegmentedRuns(add, observed, x, y, '#0f766e', 1.6, null, 0.55);
  drawSegmentedRuns(add, model, x, y, '#c0841a', 1.9, null, 0.95);

  for (const [d, v] of hindcast) {
    const c = add('circle', { cx: x(d).toFixed(1), cy: y(v).toFixed(1), r: 3.1, fill: '#ffffff', stroke: '#7c3aed', 'stroke-width': 1.4 });
    add('title', {}, `${d} · Tái dựng ngày thiếu đo: ${fmt(v, 3)} g/L`, c);
  }
  for (const [d, v] of model) {
    const c = add('circle', { cx: x(d).toFixed(1), cy: y(v).toFixed(1), r: 2.6, fill: '#c0841a' });
    add('title', {}, `${d} · Mô hình ngày có đo: ${fmt(v, 3)} g/L`, c);
  }
  for (const [d, v] of observed) {
    const c = add('circle', { cx: x(d).toFixed(1), cy: y(v).toFixed(1), r: 3.1, fill: '#0f766e' });
    add('title', {}, `${d} · Thực đo: ${fmt(v, 3)} g/L`, c);
  }

  const byDate = new Map();
  const ensure = d => { if (!byDate.has(d)) byDate.set(d, { d, obs: null, model: null, hindcast: null }); return byDate.get(d); };
  for (const [d, v] of observed) ensure(d).obs = v;
  for (const [d, v] of model) ensure(d).model = v;
  for (const [d, v] of hindcast) ensure(d).hindcast = v;
  const timeline = [...byDate.values()].sort((a, b) => a.d.localeCompare(b.d));

  const tip = makeEl(doc, 'div', 'st-tip');
  tip.hidden = true;
  const cursor = add('line', { x1: M.l, x2: M.l, y1: M.t, y2: H - M.b, stroke: '#0f172a', 'stroke-width': 1, 'stroke-dasharray': '3 3', visibility: 'hidden' });
  const hit = add('rect', { x: M.l, y: M.t, width: W - M.l - M.r, height: H - M.t - M.b, fill: 'transparent' });
  svg.addEventListener('pointermove', ev => {
    if (!timeline.length) return;
    const rect = hit.getBoundingClientRect();
    const ratio = plotPointerRatio(ev.clientX, ev.clientY, rect);
    if (ratio === null) { cursor.setAttribute('visibility', 'hidden'); tip.hidden = true; return; }
    const px = M.l + ratio * (W - M.l - M.r);
    let best = timeline[0], bestDist = Infinity;
    for (const item of timeline) {
      const dist = Math.abs(x(item.d) - px);
      if (dist < bestDist) { bestDist = dist; best = item; }
    }
    const cx = x(best.d);
    cursor.setAttribute('x1', cx.toFixed(1));
    cursor.setAttribute('x2', cx.toFixed(1));
    cursor.setAttribute('visibility', 'visible');
    const nodes = [
      makeEl(doc, 'strong', '', best.d),
      makeEl(doc, 'span', '', `Thực đo: ${best.obs != null ? `${fmt(best.obs, 3)} g/L` : 'Chưa có bản tin'}`),
    ];
    if (best.model != null) {
      const err = best.obs != null ? ` (lệch ${fmt(best.model - best.obs, 2)} g/L)` : '';
      nodes.push(makeEl(doc, 'span', '', `Mô hình: ${fmt(best.model, 3)} g/L${err}`));
    }
    if (best.hindcast != null) {
      nodes.push(makeEl(doc, 'span', '', `Tái dựng ngày thiếu đo: ${fmt(best.hindcast, 3)} g/L`));
    }
    tip.replaceChildren(...nodes);
    tip.hidden = false;
    const wrapRect = wrap.getBoundingClientRect();
    const xRatio = (cx - M.l) / Math.max(1, W - M.l - M.r);
    const tipPct = ((rect.left - wrapRect.left + xRatio * rect.width) / Math.max(1, wrapRect.width)) * 100;
    tip.style.left = `${Math.min(68, Math.max(6, tipPct))}%`;
  });
  svg.addEventListener('pointerleave', () => {
    cursor.setAttribute('visibility', 'hidden');
    tip.hidden = true;
  });

  wrap.append(legend, kpiBar, svg, tip);
  return wrap;
}
