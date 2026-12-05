import { workspaceAPI } from '../shared/workspace-api.js';
import { node } from '../shared/ui.js';
import { splitByGap, seasonRange } from './station-research-model.js';

// Stacked charts sharing one time axis, for studying salinity next to its candidate drivers. No correlation is computed.
export const SONDOC_SERIES = ['sondoc_salinity_2h', 'sondoc_salinity_daily_max', 'fes_ham_luong', 'q_tanchau', 'q_mythuan', 'wl_mythuan',
  'era5_onshore', 'era5_alongshore', 'era5_pressure', 'rain_mytho', 'temp_mytho'];
const DEFAULT_ON = ['sondoc_salinity_2h', 'fes_ham_luong', 'q_tanchau', 'era5_onshore', 'rain_mytho'];
const RESOLUTION_TEXT = { '2h': 'mỗi 2 giờ', hourly: 'theo giờ', daily: 'theo ngày', daily_mean: 'trung bình ngày tính từ số liệu giờ' };
const KIND_TEXT = { MEASURED: 'đo', DERIVED: 'dẫn xuất', MODEL: 'mô hình', REANALYSIS: 'tái phân tích' };
const NS = 'http://www.w3.org/2000/svg';

function chart(doc, segments, [t0, t1], label) {
  const svg = doc.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', '0 0 600 86'); svg.setAttribute('preserveAspectRatio', 'none'); svg.setAttribute('class', 'series-chart');
  svg.setAttribute('role', 'img'); svg.setAttribute('aria-label', label);
  const values = segments.flat().map(p => p.v);
  const low = Math.min(...values), high = Math.max(...values), span = high - low || 1;
  const x = t => ((t - t0) / (t1 - t0 || 1)) * 600;
  const y = v => 80 - ((v - low) / span) * 74;
  const add = (tag, attributes) => { const element = doc.createElementNS(NS, tag); for (const [k, v] of Object.entries(attributes)) element.setAttribute(k, v); svg.append(element); };
  // month grid shared by every panel keeps the axes visibly aligned
  const start = new Date(t0);
  for (let month = Date.UTC(start.getUTCFullYear(), start.getUTCMonth() + 1, 1); month < t1; month = Date.UTC(new Date(month).getUTCFullYear(), new Date(month).getUTCMonth() + 1, 1)) {
    add('line', { x1: x(month), x2: x(month), y1: 0, y2: 86, stroke: '#e2e8f0', 'vector-effect': 'non-scaling-stroke' });
  }
  if (low < 0 && high > 0) add('line', { x1: 0, x2: 600, y1: y(0), y2: y(0), stroke: '#94a3b8', 'stroke-dasharray': '3 3', 'vector-effect': 'non-scaling-stroke' });
  for (const segment of segments) {
    if (segment.length > 1) add('polyline', { fill: 'none', stroke: '#0f766e', 'stroke-width': 1, 'vector-effect': 'non-scaling-stroke', points: segment.map(p => `${x(p.t).toFixed(1)},${y(p.v).toFixed(1)}`).join(' ') });
    else add('circle', { cx: x(segment[0].t).toFixed(1), cy: y(segment[0].v).toFixed(1), r: 1.2, fill: '#0f766e' });
  }
  return { svg, low, high };
}

export function createSeriesExplorer(host) {
  const doc = host.ownerDocument;
  const panel = node('section', undefined, 'series-explorer');
  panel.hidden = true; panel.setAttribute('role', 'dialog'); panel.setAttribute('aria-label', 'Đối chiếu chuỗi thời gian');
  const title = node('h3'), close = node('button', 'Đóng'), controls = node('div', undefined, 'series-controls'), picks = node('fieldset'), output = node('div', undefined, 'series-output');
  close.type = 'button';
  const season = node('select'); season.setAttribute('aria-label', 'Mùa khô');
  const from = node('input'), to = node('input'); from.type = to.type = 'date'; from.setAttribute('aria-label', 'Từ ngày'); to.setAttribute('aria-label', 'Đến ngày');
  const go = node('button', 'Vẽ'); go.type = 'button';
  controls.append(season, from, to, go);
  panel.append(title, close, controls, picks, output);
  host.append(panel);
  let catalog = null, request = 0;
  close.addEventListener('click', () => { panel.hidden = true; });
  panel.addEventListener('keydown', event => { if (event.key === 'Escape') panel.hidden = true; });
  season.addEventListener('change', () => { if (!season.value) return; const range = seasonRange(Number(season.value)); from.value = range.date_from; to.value = range.date_to; draw(); });
  go.addEventListener('click', draw);

  async function open(ids, heading) {
    panel.hidden = false; title.textContent = heading; output.replaceChildren(node('p', 'Đang đọc danh sách chuỗi…'));
    try {
      catalog ||= (await workspaceAPI('/station-research/series', { timeoutMs: 60_000 })).items;
    } catch (error) { output.replaceChildren(node('p', `Chưa đọc được: ${error.message}`)); return; }
    const chosen = ids.map(id => catalog.find(item => item.id === id)).filter(Boolean);
    const isSonDoc = ids.includes('sondoc_salinity_2h');
    picks.replaceChildren(node('legend', 'Chuỗi hiển thị'), ...chosen.map(item => {
      const input = node('input'); input.type = 'checkbox'; input.value = item.id; input.checked = !isSonDoc || DEFAULT_ON.includes(item.id);
      input.addEventListener('change', draw);
      const label = node('label'); label.append(input, doc.createTextNode(` ${item.label}${item.accessible ? '' : ' (nội bộ)'}`)); return label;
    }));
    const years = chosen.flatMap(item => [Number(item.first.slice(0, 4)), Number(item.last.slice(0, 4))]);
    const first = isSonDoc ? 1996 : Math.min(...years), last = isSonDoc ? 2016 : Math.max(...years);
    season.replaceChildren(...Array.from({ length: last - first + 1 }, (_, i) => { const o = node('option', `Mùa khô ${first + i}`); o.value = String(first + i); return o; }));
    season.value = String(isSonDoc ? 2016 : last);
    ({ date_from: from.value, date_to: to.value } = seasonRange(Number(season.value)));
    await draw();
    close.focus();
  }

  async function draw() {
    const ids = [...picks.querySelectorAll('input:checked')].map(input => input.value);
    const run = ++request;
    if (!from.value || !to.value || from.value > to.value) { output.replaceChildren(node('p', 'Khoảng ngày chưa hợp lệ.')); return; }
    output.replaceChildren(node('p', 'Đang đọc chuỗi…'));
    const query = new URLSearchParams({ date_from: from.value, date_to: to.value });
    const results = await Promise.all(ids.map(id => workspaceAPI(`/station-research/series/${encodeURIComponent(id)}?${query}`, { timeoutMs: 90_000 }).catch(error => ({ id, label: id, error: error.message }))));
    if (run !== request) return;
    const domain = [Date.parse(`${from.value}T00:00:00Z`), Date.parse(`${to.value}T23:59:00Z`)];
    output.replaceChildren(node('p', `Trục thời gian chung: ${from.value} đến ${to.value}. Giờ địa phương giả định UTC+7. Chưa tính tương quan.`, 'research-small'), ...results.map(result => {
      const block = node('figure', undefined, 'series-block');
      const caption = node('figcaption');
      block.append(caption);
      if (result.error) { caption.textContent = `${result.label}: chưa đọc được (${result.error})`; return block; }
      const head = `${result.label} · ${result.unit} · ${RESOLUTION_TEXT[result.resolution] || result.resolution} · ${KIND_TEXT[result.kind] || result.kind}`;
      if (result.withheld) { caption.textContent = `${head} · ${result.reason}`; return block; }
      const segments = splitByGap(result.points, result.resolution);
      if (!segments.length) { caption.textContent = `${head} · không có số liệu trong khoảng này`; return block; }
      const { svg, low, high } = chart(doc, segments, domain, head);
      caption.textContent = `${head} · ${low.toLocaleString('vi-VN', { maximumFractionDigits: 2 })} đến ${high.toLocaleString('vi-VN', { maximumFractionDigits: 2 })}`;
      block.append(svg, node('small', `${result.source} · ${result.licence}${result.note ? ` · ${result.note}` : ''}`));
      return block;
    }));
  }

  return { open };
}
