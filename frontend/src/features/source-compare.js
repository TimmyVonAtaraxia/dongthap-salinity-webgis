// Compare salinity sources at one station: each (source, statistic) stays its own series; g/L; error only for matching pairs.
import { workspaceAPI } from '../shared/workspace-api.js';
import { node, save } from '../shared/ui.js';
import { getAuthorizationHeader } from '../auth/auth-service.js';
import { compareQuery, niceTicks, pointTime, timeTicks, whenText } from './source-compare-model.js';

const NS = 'http://www.w3.org/2000/svg';
const COLORS = ['#0f766e', '#c2410c', '#1d4ed8', '#7c3aed', '#b91c1c', '#4d7c0f', '#a16207', '#0e7490'];

const fmt = (v, d = 2) => (Number.isFinite(v) ? v.toLocaleString('vi-VN', { maximumFractionDigits: d }) : '—');

function chart(result) {
  const W = 760, H = 280, L = 52, R = 16, T = 18, B = 34;
  const svg = document.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`); svg.setAttribute('class', 'source-compare-chart');
  svg.setAttribute('role', 'img'); svg.setAttribute('aria-label', `So sánh nguồn độ mặn (g/L): ${result.series.map(s => s.label).join(', ')}`);
  const add = (tag, attrs, parent = svg) => { const e = document.createElementNS(NS, tag); for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v); parent.append(e); return e; };
  const month = result.resolution === 'month';
  const value = p => (month ? p.max_g_l : p.value_g_l);
  const all = result.series.flatMap(s => s.points.map(p => [pointTime(p, result.resolution), value(p)]));
  if (!all.length) return null;
  const t0 = Date.parse(`${result.date_from}T00:00:00Z`), t1 = Date.parse(`${result.date_to}T23:59:00Z`);
  const ticks = niceTicks(0, Math.max(...all.map(a => a[1])), 4);
  const top = ticks[ticks.length - 1] || 1;
  const x = t => L + ((t - t0) / (t1 - t0 || 1)) * (W - L - R), y = v => T + (1 - v / top) * (H - T - B);
  for (const v of ticks) {
    add('line', { x1: L, x2: W - R, y1: y(v), y2: y(v), stroke: '#e2e8f0', 'stroke-width': 1 });
    add('text', { x: L - 6, y: y(v) + 4, 'text-anchor': 'end', 'font-size': 11, fill: '#475569' }).textContent = fmt(v);
  }
  add('text', { x: 4, y: T - 4, 'font-size': 11, fill: '#475569' }).textContent = 'g/L';
  for (const t of timeTicks(t0, t1, 6)) {
    add('text', { x: x(t), y: H - 10, 'text-anchor': 'middle', 'font-size': 11, fill: '#475569' }).textContent = new Date(t).toISOString().slice(0, month ? 7 : 10);
  }
  result.series.forEach((s, i) => {
    const color = COLORS[i % COLORS.length];
    const pts = s.points.map(p => ({ p, t: pointTime(p, result.resolution), v: value(p) })).filter(a => a.t >= t0 && a.t <= t1);
    // connect only consecutive days (or months); a gap stays a gap, never interpolated
    const limit = month ? 40 * 86_400_000 : 1.5 * 86_400_000;
    let run = [];
    const flush = () => { if (run.length > 1) add('polyline', { fill: 'none', stroke: color, 'stroke-width': 1.6, points: run.map(a => `${x(a.t).toFixed(1)},${y(a.v).toFixed(1)}`).join(' ') }); run = []; };
    pts.forEach((a, k) => { if (k && a.t - pts[k - 1].t > limit) flush(); run.push(a); });
    flush();
    for (const a of pts) {
      const c = add('circle', { cx: x(a.t).toFixed(1), cy: y(a.v).toFixed(1), r: month ? 3.2 : 2.2, fill: color });
      const tip = month
        ? `${s.label}\n${a.p.month}: lớn nhất ${fmt(a.v)} g/L (ngày ${a.p.max_day})\n${a.p.n_days} ngày · ${a.p.n_samples} mẫu`
        : `${s.label}\n${whenText(a.p)}: ${fmt(a.v, 3)} g/L${a.p.conversion ? `\n${a.p.conversion}` : ''}${a.p.value_note ? `\n${a.p.value_note}` : ''}`;
      add('title', {}, c).textContent = tip;
    }
  });
  return svg;
}

function table(result) {
  const wrap = node('div', undefined, 'source-compare-table');
  const t = node('table');
  if (result.resolution === 'month') {
    const months = [...new Set(result.series.flatMap(s => s.points.map(p => p.month)))].sort().reverse();
    const head = node('tr'); head.append(node('th', 'Tháng'), ...result.series.map(s => node('th', s.label)));
    t.append(head);
    for (const m of months) {
      const tr = node('tr'); tr.append(node('td', m));
      for (const s of result.series) {
        const p = s.points.find(q => q.month === m);
        tr.append(node('td', p ? `${fmt(p.max_g_l)} (${p.n_days} ngày, ${p.n_samples} mẫu)` : '—'));
      }
      t.append(tr);
    }
  } else {
    const rows = result.series.flatMap(s => s.points.map(p => ({ s, p }))).sort((a, b) => (b.p.date + b.p.time_local).localeCompare(a.p.date + a.p.time_local));
    const head = node('tr'); head.append(...['Thời điểm / khoảng đo', 'Nguồn', 'Loại số đo', 'Giá trị (g/L)', 'Cờ kiểm tra', 'Ghi chú'].map(h => node('th', h)));
    t.append(head);
    for (const { s, p } of rows.slice(0, 300)) {
      const tr = node('tr');
      tr.append(node('td', whenText(p)), node('td', s.source_label), node('td', s.statistic_label), node('td', fmt(p.value_g_l, 3)),
        node('td', p.quality_flag || '—'), node('td', [p.value_note, p.conversion].filter(Boolean).join(' · ') || '—'));
      t.append(tr);
    }
    if (rows.length > 300) wrap.append(node('p', `Hiện 300/${rows.length} dòng mới nhất; xuất CSV để xem đủ.`, 'station-small'));
  }
  wrap.prepend(t);
  return wrap;
}

function pairsBlock(result) {
  const names = Object.fromEntries(result.series.map(s => [s.id, s.label]));
  const out = node('div', undefined, 'source-compare-pairs');
  if (!result.pairs.length) return out;
  out.append(node('strong', 'Đối chiếu giữa các chuỗi'));
  const formatPair = p => (
    p.comparable && p.n
      ? `${names[p.a]} ↔ ${names[p.b]}: ${p.n} mốc trùng, MAE ${fmt(p.MAE, 3)} g/L, lệch TB ${fmt(p.bias_b_minus_a, 3)} g/L (${p.exact} mốc bằng nhau).`
      : `${names[p.a]} ↔ ${names[p.b]}: ${p.note}`
  );
  const matched = result.pairs.filter(p => p.comparable && p.n > 0);
  const unmatched = result.pairs.filter(p => !p.comparable || !p.n);
  if (matched.length) {
    const ul = node('ul');
    for (const p of matched) ul.append(node('li', formatPair(p)));
    out.append(ul);
  } else {
    out.append(node('p', 'Không có cặp chuỗi nào cùng loại số đo và trùng mốc thời gian để tính sai số trong khoảng ngày đang chọn.', 'station-small'));
  }
  if (unmatched.length) {
    const diffStat = unmatched.filter(p => !p.comparable).length;
    const noOverlap = unmatched.length - diffStat;
    const details = node('details', undefined, 'source-compare-unmatched');
    details.append(node('summary', `Xem ${unmatched.length} cặp không tính sai số (${diffStat} khác loại số đo, ${noOverlap} chưa trùng mốc thời gian)`));
    const ul = node('ul');
    for (const p of unmatched) ul.append(node('li', formatPair(p)));
    details.append(ul);
    out.append(details);
  }
  return out;
}

/** Section mounted in the station page. */
export function sourceCompareSection(stationId, info) {
  const section = node('details', undefined, 'st-explorer-details source-compare');
  section.append(node('summary', 'So sánh nguồn độ mặn'));
  const last = info.station.last || new Date().toISOString().slice(0, 10);
  const firstYear = Math.max(Number(last.slice(0, 4)) - 2, Number((info.station.first || last).slice(0, 4)));
  const state = { from: `${firstYear}-01-01`, to: last, resolution: 'month', series: null, available: [] };
  const from = node('input'), to = node('input');
  from.type = to.type = 'date'; from.value = state.from; to.value = state.to;
  const res = node('select');
  for (const [v, t] of [['month', 'Theo tháng (lớn nhất ghi nhận)'], ['day', 'Theo ngày / giờ đo']]) { const o = node('option', t); o.value = v; res.append(o); }
  res.value = state.resolution;
  const picks = node('fieldset', undefined, 'station-picks'); picks.append(node('legend', 'Chuỗi (nguồn · loại số đo)'));
  const csvBtn = node('button', 'Xuất CSV so sánh'); csvBtn.type = 'button';
  const status = node('p', '', 'station-small'); status.setAttribute('role', 'status');
  const output = node('div');
  const controls = node('div', undefined, 'station-controls');
  const label = (text, el) => { const l = node('label', undefined, 'station-field'); l.append(node('span', text), el); return l; };
  controls.append(label('Từ ngày', from), label('Đến ngày', to), label('Cách tổng hợp', res), csvBtn);
  section.append(controls, picks, status, output);
  const query = () => compareQuery({ from: state.from, to: state.to, resolution: state.resolution, series: state.series });
  let run = 0;
  async function draw() {
    const mine = ++run;
    state.from = from.value; state.to = to.value; state.resolution = res.value;
    if (!state.from || !state.to || state.from > state.to) { output.replaceChildren(node('p', 'Khoảng ngày chưa hợp lệ.')); return; }
    status.textContent = 'Đang đọc…';
    try {
      const result = await workspaceAPI(`/station-research/stations/${encodeURIComponent(stationId)}/compare-sources?${query()}`);
      if (mine !== run) return;
      if (state.series === null) {
        state.series = result.available.map(a => a.id);
        picks.replaceChildren(node('legend', 'Chuỗi (nguồn · loại số đo)'));
        result.available.forEach((a, i) => {
          const box = node('input'); box.type = 'checkbox'; box.value = a.id; box.checked = true;
          box.addEventListener('change', () => { state.series = [...picks.querySelectorAll('input:checked')].map(b => b.value); draw(); });
          const l = node('label'); l.append(box, document.createTextNode(` ${a.label} (${a.n})`));
          l.style.borderLeft = `4px solid ${COLORS[i % COLORS.length]}`; l.title = a.meaning;
          picks.append(l);
        });
      }
      const svg = chart(result);
      const meanings = [...new Set(result.series.map(s => `${s.statistic_label}: ${s.meaning}`))];
      output.replaceChildren(
        ...(result.month_label ? [node('p', `${result.month_label} của từng chuỗi; kèm số ngày và số mẫu.`, 'station-small')] : []),
        ...(svg ? [svg] : [node('p', 'Không có số liệu trong khoảng đã chọn.')]),
        pairsBlock(result), table(result),
        ...meanings.map(t => node('p', t, 'station-small')),
        ...(result.withheld.length ? [node('p', `${result.withheld_reason} (${result.withheld.reduce((n, w) => n + w.rows, 0)} dòng).`, 'station-small station-withheld')] : []),
      );
      status.textContent = `${result.series.length} chuỗi · ${result.series.reduce((n, s) => n + s.n, 0)} giá trị.`;
    } catch (error) { if (mine === run) status.textContent = `Chưa đọc được: ${error.message}`; }
  }
  for (const el of [from, to, res]) el.addEventListener('change', draw);
  csvBtn.addEventListener('click', async () => {
    try {
      const r = await fetch(`/api/v1/workspace/station-research/stations/${encodeURIComponent(stationId)}/compare-sources.csv?${query()}`, { headers: getAuthorizationHeader() });
      if (!r.ok) throw new Error(`HTTP ${r.status}`);
      save(`so_sanh_nguon_${stationId}_${state.from}_${state.to}_${state.resolution}.csv`, '﻿' + await r.text(), 'text/csv;charset=utf-8');
    } catch (error) { status.textContent = `Không tải được CSV: ${error.message}`; }
  });
  section.addEventListener('toggle', () => { if (section.open && !run) draw(); });
  return section;
}
