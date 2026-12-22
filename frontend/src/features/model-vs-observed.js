// Observed salinity against the serving daily model on its own test days (retrospective).
import { fmtSalinity } from '../shared/format.js';

const REASON = {
  NOT_BETTER_THAN_PERSISTENCE: 'mô hình không tốt hơn cách giữ số đo cuối',
  MORE_MISSED_ALERTS: 'mô hình bỏ sót mốc 4 g/L nhiều hơn',
  TOO_FEW_TEST_PAIRS: 'chưa đủ ngày để đánh giá',
  NOT_EVALUATED: 'chưa được đánh giá',
};
const horizonText = h => `Dự báo trước ${h} ngày`;
const dmy = iso => `${iso.slice(8)}/${iso.slice(5, 7)}/${iso.slice(0, 4)}`;

export function summarySentence(result) {
  const s = result?.stats;
  if (!s?.n) return 'Chưa có ngày nào đủ số đo để so sánh.';
  const held = result.h === 1 ? 'giữ số đo hôm nay' : 'giữ số đo cuối';
  return `${horizonText(result.h)} lệch trung bình ${fmtSalinity(s.mae)} g/L; ${held} lệch ${fmtSalinity(s.persistence_mae)} g/L (${s.n} ngày).`;
}

export function servingSentence(result) {
  if (result?.serving?.use_model) return 'Ở trạm và tầm này ứng dụng dùng mô hình.';
  return `Ở trạm và tầm này ứng dụng dùng số đo cuối, vì ${REASON[result?.serving?.reason] || REASON.NOT_EVALUATED}.`;
}

// Points split where days are missing, so a gap is never drawn as a measured line.
export function segments(pairs, key, maxGapDays = 3) {
  const out = [];
  let run = [], last = null;
  for (const pair of pairs) {
    const at = Date.parse(`${pair.date}T00:00:00Z`);
    if (run.length && (at - last) > maxGapDays * 86400000) { out.push(run); run = []; }
    if (Number.isFinite(pair[key])) { run.push({ at, value: pair[key], date: pair.date }); last = at; }
  }
  if (run.length) out.push(run);
  return out;
}

const NS = 'http://www.w3.org/2000/svg';
function svgChart(doc, width, height, label, className = 'mvo-chart') {
  const svg = doc.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
  svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', label);
  svg.setAttribute('class', className);
  const add = (tag, attrs, text) => {
    const el = doc.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
    if (text !== undefined) el.textContent = text;
    svg.append(el);
    return el;
  };
  return { svg, add };
}

function chartLegend(doc, items, node) {
  const list = node('div', undefined, 'mvo-legend');
  list.setAttribute('role', 'list');
  for (const item of items) {
    const entry = node('span', undefined, 'mvo-legend-item');
    entry.setAttribute('role', 'listitem');
    const swatch = node('span', undefined, `mvo-swatch mvo-swatch-${item.kind || 'line'}`);
    swatch.setAttribute('aria-hidden', 'true');
    swatch.style.setProperty('--swatch-color', item.color);
    entry.append(swatch, doc.createTextNode(item.label));
    list.append(entry);
  }
  return list;
}

export function timeChart(doc, pairs, showSarima) {
  const W = 820, H = 268, M = { l: 48, r: 16, t: 18, b: 30 };
  const { svg, add } = svgChart(doc, W, H, 'So sánh độ mặn thực đo và dự báo theo ngày (g/L)');
  const times = pairs.map(p => Date.parse(`${p.date}T00:00:00Z`));
  const lo = Math.min(...times), hi = Math.max(...times, lo + 86400000);
  const top = Math.max(1, ...pairs.flatMap(p => [p.observed, p.predicted, showSarima ? p.sarima : 0]).filter(Number.isFinite));
  const x = t => M.l + (t - lo) / (hi - lo) * (W - M.l - M.r);
  const y = v => M.t + (1 - v / top) * (H - M.t - M.b);
  add('text', { x: M.l - 6, y: 11, 'text-anchor': 'end', 'font-size': 10, fill: '#64748b' }, 'g/L');
  for (let i = 0; i <= 4; i++) {
    const v = top * i / 4;
    add('line', { x1: M.l, x2: W - M.r, y1: y(v), y2: y(v), stroke: '#e2e8f0' });
    add('text', { x: M.l - 6, y: y(v) + 4, 'text-anchor': 'end', 'font-size': 11, fill: '#475569' }, fmtSalinity(v));
  }
  for (let i = 0; i <= 3; i++) {
    const t = lo + (hi - lo) * i / 3;
    add('text', { x: x(t), y: H - 8, 'text-anchor': i === 0 ? 'start' : i === 3 ? 'end' : 'middle', 'font-size': 11, fill: '#475569' }, dmy(new Date(t).toISOString().slice(0, 10)));
  }
  const line = (key, color, width, dash = null) => {
    for (const run of segments(pairs, key)) {
      if (run.length > 1) {
        const attrs = {
          fill: 'none',
          stroke: color,
          'stroke-width': width,
          'stroke-linejoin': 'round',
          'stroke-linecap': 'round',
          points: run.map(p => `${x(p.at).toFixed(1)},${y(p.value).toFixed(1)}`).join(' '),
        };
        if (dash) attrs['stroke-dasharray'] = dash;
        add('polyline', attrs);
      } else {
        add('circle', { cx: x(run[0].at).toFixed(1), cy: y(run[0].value).toFixed(1), r: 2.2, fill: color });
      }
    }
  };
  line('observed', '#0f766e', 2.2);
  if (showSarima) line('sarima', '#64748b', 1.3, '4 3');
  line('predicted', '#ea580c', 1.9);
  for (const p of pairs) {
    if (!Number.isFinite(p.predicted)) continue;
    const cx = x(Date.parse(`${p.date}T00:00:00Z`)).toFixed(1);
    const cy = y(p.predicted).toFixed(1);
    const dot = add('circle', { cx, cy, r: 4.5, fill: 'transparent' });
    const title = doc.createElementNS(NS, 'title');
    title.textContent = `${dmy(p.date)}: Thực đo ${fmtSalinity(p.observed)} g/L · Mô hình dự báo ${fmtSalinity(p.predicted)} g/L`;
    dot.append(title);
  }
  return svg;
}

export function modelVsObservedSection(api, node) {
  const doc = document;
  const box = node('section', undefined, 'panel mvo');
  box.append(node('h3', 'Thực đo so với mô hình'));
  const kind = node('select'); kind.setAttribute('aria-label', 'Kiểu đo');
  for (const [value, text] of [['h07', 'Lúc 07h'], ['peak2', 'Cao nhất trong ngày'], ['morning', 'Cao nhất tính tới sáng']]) { const o = node('option', text); o.value = value; kind.append(o); }
  const horizon = node('select'); horizon.setAttribute('aria-label', 'Tầm dự báo');
  for (let h = 1; h <= 7; h++) { const o = node('option', `Trước ${h} ngày`); o.value = String(h); horizon.append(o); }
  const sarima = node('input'); sarima.type = 'checkbox';
  const sarimaLabel = node('label'); sarimaLabel.append(sarima, doc.createTextNode(' Thêm đường SARIMA (đối chứng)'));
  const controls = node('div', undefined, 'station-controls'); controls.append(kind, horizon, sarimaLabel);
  const body = node('div'); body.setAttribute('aria-live', 'polite');
  box.append(controls, body);
  let data = null, request = 0;

  function render() {
    if (!data || data.status !== 'OK') { body.replaceChildren(node('p', data?.message || 'Chưa có ngày nào đủ số đo để so sánh.', 'station-small')); return; }
    const hasSarima = data.pairs.some(p => Number.isFinite(p.sarima));
    sarimaLabel.hidden = !hasSarima;
    const showSarima = hasSarima && sarima.checked;
    const legendItems = [
      { label: 'Thực đo (g/L)', color: '#0f766e', kind: 'line' },
      { label: 'Mô hình dự báo (g/L)', color: '#ea580c', kind: 'line' },
      ...(showSarima ? [{ label: 'SARIMA (đối chứng)', color: '#64748b', kind: 'dashed' }] : []),
    ];
    const legend = chartLegend(doc, legendItems, node);
    const details = node('details'); details.append(node('summary', 'Xem chi tiết thống kê'));
    const s = data.stats;

    const statGrid = node('div', undefined, 'mvo-stat-grid');
    for (const [label, value] of [
      ['Độ tương quan (r)', s.r == null ? '—' : s.r.toFixed(2)],
      ['Sai số toàn phương (RMSE)', `${fmtSalinity(s.rmse)} g/L`],
      ['Độ lệch trung bình', `${fmtSalinity(s.bias)} g/L`],
      ['Lệch ≤ 0,5 g/L', `${Math.round(s.share_within_0_5 * 100)}% số ngày`],
      ['Bỏ sót mốc ≥ 4 g/L', `${s.missed_4} ngày`],
    ]) {
      const card = node('div', undefined, 'mvo-stat-card');
      card.append(node('span', label, 'mvo-stat-label'), node('strong', value, 'mvo-stat-value'));
      statGrid.append(card);
    }

    details.append(
      statGrid,
      node('p', 'r cao chủ yếu vì độ mặn hôm sau gần với hôm trước, nên r không đủ để nói mô hình tốt.', 'station-small'),
    );
    const table = node('table', undefined, 'station-table');
    const head = node('tr'); for (const label of ['Trước (ngày)', 'Số ngày', 'Lệch mô hình (g/L)', 'Lệch giữ số đo (g/L)', 'RMSE (g/L)']) head.append(node('th', label));
    table.append(head);
    for (const row of data.by_horizon) {
      const tr = node('tr'); for (const value of [row.h, row.n, fmtSalinity(row.mae), fmtSalinity(row.persistence_mae), fmtSalinity(row.rmse)]) tr.append(node('td', String(value)));
      table.append(tr);
    }
    details.append(table);
    const extra = [];
    if (showSarima && data.sarima_stats?.n) extra.push(node('p', `SARIMA trên cùng các ngày có giá trị: lệch trung bình ${fmtSalinity(data.sarima_stats.mae)} g/L (${data.sarima_stats.n} ngày).`, 'station-small'));
    if (data.prospective?.n) extra.push(node('p', `Kiểm định mới mùa 2026-27: mô hình lệch ${fmtSalinity(data.prospective.mae)} g/L, giữ số đo ${fmtSalinity(data.prospective.persistence_mae)} g/L (${data.prospective.n} ngày).`, 'station-small'));
    body.replaceChildren(node('p', summarySentence(data)), node('p', servingSentence(data), 'station-small'), legend, timeChart(doc, data.pairs, showSarima), ...extra, details);
  }

  async function load() {
    const mine = ++request;
    body.replaceChildren(node('p', 'Đang đọc…', 'station-small'));
    try {
      const result = await api(`/model-vs-observed?kind=${kind.value}&h=${horizon.value}`);
      if (mine !== request) return;
      data = result; render();
    } catch (error) {
      if (mine === request) body.replaceChildren(node('p', `Chưa đọc được: ${error.message}`, 'station-small'));
    }
  }
  kind.addEventListener('change', load);
  horizon.addEventListener('change', load);
  sarima.addEventListener('change', render);
  load();
  return box;
}
