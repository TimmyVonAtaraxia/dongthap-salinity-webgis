// Observed salinity against the serving daily model on its own test days (retrospective).
import { fmtSalinity } from '../shared/format.js';

const REASON = {
  NOT_BETTER_THAN_PERSISTENCE: 'mô hình không tốt hơn cách giữ số đo cuối',
  MORE_MISSED_ALERTS: 'mô hình bỏ sót mốc 4 g/L nhiều hơn',
  TOO_FEW_TEST_PAIRS: 'chưa đủ ngày để đánh giá',
  NOT_EVALUATED: 'chưa được đánh giá',
};
const horizonText = h => h === 1 ? 'Dự báo ngày mai' : `Dự báo trước ${h} ngày`;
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
function svgChart(doc, width, height, label) {
  const svg = doc.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', `0 0 ${width} ${height}`);
  svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', label);
  svg.setAttribute('class', 'mvo-chart');
  const add = (tag, attrs, text) => {
    const el = doc.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
    if (text !== undefined) el.textContent = text;
    svg.append(el);
    return el;
  };
  return { svg, add };
}

function timeChart(doc, pairs, showSarima) {
  const W = 820, H = 260, M = { l: 44, r: 12, t: 12, b: 28 };
  const { svg, add } = svgChart(doc, W, H, 'Độ mặn thực đo và dự báo theo ngày (g/L)');
  const times = pairs.map(p => Date.parse(`${p.date}T00:00:00Z`));
  const lo = Math.min(...times), hi = Math.max(...times, lo + 86400000);
  const top = Math.max(1, ...pairs.flatMap(p => [p.observed, p.predicted, showSarima ? p.sarima : 0]).filter(Number.isFinite));
  const x = t => M.l + (t - lo) / (hi - lo) * (W - M.l - M.r);
  const y = v => M.t + (1 - v / top) * (H - M.t - M.b);
  for (let i = 0; i <= 4; i++) {
    const v = top * i / 4;
    add('line', { x1: M.l, x2: W - M.r, y1: y(v), y2: y(v), stroke: '#e2e8f0' });
    add('text', { x: M.l - 6, y: y(v) + 4, 'text-anchor': 'end', 'font-size': 11, fill: '#475569' }, fmtSalinity(v));
  }
  for (let i = 0; i <= 3; i++) {
    const t = lo + (hi - lo) * i / 3;
    add('text', { x: x(t), y: H - 8, 'text-anchor': i === 0 ? 'start' : i === 3 ? 'end' : 'middle', 'font-size': 11, fill: '#475569' }, dmy(new Date(t).toISOString().slice(0, 10)));
  }
  const line = (key, color, width) => {
    for (const run of segments(pairs, key)) {
      if (run.length > 1) add('polyline', { fill: 'none', stroke: color, 'stroke-width': width, points: run.map(p => `${x(p.at).toFixed(1)},${y(p.value).toFixed(1)}`).join(' ') });
      else add('circle', { cx: x(run[0].at), cy: y(run[0].value), r: 2, fill: color });
    }
  };
  line('observed', '#0f766e', 2.2);
  if (showSarima) line('sarima', '#94a3b8', 1);
  for (const p of pairs) {
    const dot = add('circle', { cx: x(Date.parse(`${p.date}T00:00:00Z`)).toFixed(1), cy: y(p.predicted).toFixed(1), r: 2.4, fill: '#c2410c' });
    const title = doc.createElementNS(NS, 'title');
    title.textContent = `${dmy(p.date)}: đo ${fmtSalinity(p.observed)} · dự báo ${fmtSalinity(p.predicted)} g/L`;
    dot.append(title);
  }
  return svg;
}

function scatterChart(doc, pairs) {
  const S = 300, M = 36;
  const { svg, add } = svgChart(doc, S, S, 'Biểu đồ phân tán thực đo và dự báo (g/L)');
  svg.setAttribute('class', 'mvo-chart mvo-scatter');
  const top = Math.max(1, ...pairs.flatMap(p => [p.observed, p.predicted]));
  const x = v => M + v / top * (S - M - 8);
  const y = v => S - M - v / top * (S - M - 8);
  add('line', { x1: x(0), y1: y(0), x2: x(top), y2: y(top), stroke: '#94a3b8', 'stroke-dasharray': '4 3' });
  for (const p of pairs) add('circle', { cx: x(p.observed).toFixed(1), cy: y(p.predicted).toFixed(1), r: 2, fill: '#c2410c', opacity: 0.55 });
  add('text', { x: S / 2, y: S - 6, 'text-anchor': 'middle', 'font-size': 11, fill: '#475569' }, `Thực đo (0 – ${fmtSalinity(top)} g/L)`);
  add('text', { x: 10, y: S / 2, 'text-anchor': 'middle', 'font-size': 11, fill: '#475569', transform: `rotate(-90 10 ${S / 2})` }, 'Dự báo (g/L)');
  return svg;
}

export function modelVsObservedSection(api, node) {
  const doc = document;
  const box = node('section', undefined, 'panel mvo');
  box.append(node('h3', 'Thực đo so với mô hình'));
  const kind = node('select'); kind.setAttribute('aria-label', 'Kiểu đo');
  for (const [value, text] of [['h07', 'Lúc 07h'], ['peak2', 'Cao nhất trong ngày'], ['morning', 'Cao nhất tính tới sáng']]) { const o = node('option', text); o.value = value; kind.append(o); }
  const horizon = node('select'); horizon.setAttribute('aria-label', 'Tầm dự báo');
  for (let h = 1; h <= 7; h++) { const o = node('option', h === 1 ? 'Ngày mai' : `Trước ${h} ngày`); o.value = String(h); horizon.append(o); }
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
    const legend = node('p', `Đường xanh: thực đo · Chấm cam: dự báo${showSarima ? ' · Đường xám: SARIMA' : ''}. ${data.source}.`, 'station-small');
    const details = node('details'); details.append(node('summary', 'Xem chi tiết thống kê'));
    const s = data.stats;
    details.append(scatterChart(doc, data.pairs),
      node('p', `r = ${s.r == null ? '—' : s.r.toFixed(2)} · RMSE ${fmtSalinity(s.rmse)} g/L · độ lệch ${fmtSalinity(s.bias)} g/L · lệch không quá 0,5 g/L: ${Math.round(s.share_within_0_5 * 100)}% số ngày · bỏ sót ≥ 4 g/L: ${s.missed_4}`, 'station-small'),
      node('p', 'r cao chủ yếu vì độ mặn hôm sau gần với hôm trước, nên r không đủ để nói mô hình tốt.', 'station-small'));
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
    body.replaceChildren(node('p', summarySentence(data)), node('p', servingSentence(data), 'station-small'), timeChart(doc, data.pairs, showSarima), legend, ...extra, details);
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
