// Model page for staff: the serving Random Forest, its test error, and trial runs that never replace it (plan 16/12, việc 10).
import { requestJSON } from '../api.js';
import { workspaceAPI } from '../shared/workspace-api.js';
import { node } from '../shared/ui.js';
import { fmtSalinity } from '../shared/format.js';
import { modelVsObservedSection } from './model-vs-observed.js';

const SLIDERS = [
  { key: 'trees', label: 'Số cây', start: 200, step: 10 },
  { key: 'max_depth', label: 'Độ sâu', start: 6, step: 1 },
  { key: 'min_leaf', label: 'Mẫu ít nhất mỗi lá', start: 10, step: 1 },
];
const MEANING = {
  trees: 'Số cây cùng đưa ra dự báo', max_depth: 'Số tầng câu hỏi tối đa của mỗi cây', min_leaf: 'Số mẫu ít nhất ở mỗi lá',
  max_features: 'Phần đầu vào mỗi lần chia được xem', seed: 'Số cố định để chạy lại ra cùng kết quả',
};
const dmy = iso => `${iso.slice(8, 10)}/${iso.slice(5, 7)}/${iso.slice(0, 4)}`;

export function parameterRows(info) {
  const rows = Object.entries(MEANING).map(([key, meaning]) => {
    const value = info.parameters[key];
    return [key, key === 'max_features' && Math.abs(value - 1 / 3) < 1e-6 ? '1/3' : String(value), meaning];
  });
  rows.push(['Số dòng học (07h)', info.fit_rows.toLocaleString('vi-VN'), 'Gồm 7 tầm ngày và ca giấu lịch sử'],
    ['Ngày huấn luyện', dmy(info.trained_at), `Bản ${info.version ? `${info.version} · ` : ''}${info.run_id}`]);
  return rows;
}

/** Trial, serving settings and keep-last-reading on the same rows. */
export function trialRows(result) {
  const row = (label, errors) => [label, ...['all', '1', '3', '7'].map(key => {
    const value = key === 'all' ? errors?.all : errors?.by_h?.[key];
    return Number.isFinite(value) ? fmtSalinity(value) : '—';
  })];
  return [row('Bản chạy thử', result?.errors?.trial), row('Tham số đang dùng', result?.errors?.serving), row('Giữ số đo cuối', result?.errors?.persistence)];
}

function table(head, rows) {
  const element = node('table', undefined, 'station-table');
  const line = (cells, tag) => { const tr = node('tr'); for (const cell of cells) tr.append(node(tag, String(cell))); return tr; };
  element.append(line(head, 'th'), ...rows.map(cells => line(cells, 'td')));
  const wrap = node('div', undefined, 'model-scroll');
  wrap.append(element);
  return wrap;
}

const card = (title, ...children) => {
  const box = node('section', undefined, 'panel model-card');
  box.append(node('h3', title), ...children);
  return box;
};

const NS = 'http://www.w3.org/2000/svg';
export function trialOverlayChart(doc, points) {
  if (!Array.isArray(points) || !points.length) return null;
  const W = 760, H = 220, M = { l: 42, r: 12, t: 12, b: 26 };
  const svg = doc.createElementNS(NS, 'svg');
  svg.setAttribute('viewBox', `0 0 ${W} ${H}`);
  svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', 'So sánh độ mặn thực đo, mô hình đang dùng và bản chạy thử (g/L)');
  svg.setAttribute('class', 'mvo-chart');
  const add = (tag, attrs, text) => {
    const el = doc.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, String(v));
    if (text !== undefined) el.textContent = text;
    svg.append(el);
    return el;
  };
  const times = points.map(p => Date.parse(`${p.date}T00:00:00Z`));
  const lo = Math.min(...times), hi = Math.max(...times, lo + 86400000);
  const top = Math.max(1, ...points.flatMap(p => [p.observed, p.serving, p.trial]).filter(Number.isFinite));
  const x = t => M.l + (t - lo) / (hi - lo) * (W - M.l - M.r);
  const y = v => M.t + (1 - v / top) * (H - M.t - M.b);
  for (let i = 0; i <= 4; i++) {
    const v = top * i / 4;
    add('line', { x1: M.l, x2: W - M.r, y1: y(v), y2: y(v), stroke: '#e2e8f0' });
    add('text', { x: M.l - 6, y: y(v) + 4, 'text-anchor': 'end', 'font-size': 11, fill: '#475569' }, fmtSalinity(v));
  }
  for (const [idx, anchor] of [[0, 'start'], [Math.floor((points.length - 1) / 2), 'middle'], [points.length - 1, 'end']]) {
    const p = points[idx];
    if (p) add('text', { x: x(Date.parse(`${p.date}T00:00:00Z`)), y: H - 7, 'text-anchor': anchor, 'font-size': 11, fill: '#475569' }, dmy(p.date));
  }
  const drawLine = (key, color, width, dash = null) => {
    const coords = points
      .filter(p => Number.isFinite(p[key]))
      .map(p => `${x(Date.parse(`${p.date}T00:00:00Z`)).toFixed(1)},${y(p[key]).toFixed(1)}`);
    if (!coords.length) return;
    if (coords.length === 1) {
      const [cx, cy] = coords[0].split(',');
      add('circle', { cx, cy, r: 2.5, fill: color });
      return;
    }
    const attrs = { fill: 'none', stroke: color, 'stroke-width': width, points: coords.join(' ') };
    if (dash) attrs['stroke-dasharray'] = dash;
    add('polyline', attrs);
  };
  drawLine('observed', '#0f766e', 2.2);
  drawLine('serving', '#c2410c', 1.8);
  drawLine('trial', '#6d28d9', 2.2, '6 3');
  return svg;
}

function featuresCard(info) {
  const items = Array.isArray(info.features) ? info.features : [];
  const total = info.feature_count || items.length;
  if (!items.length) return null;
  const maxImp = Math.max(1, ...items.map(f => Number(f.importance) || 0));
  const listNode = list => {
    const ul = node('ul', undefined, 'model-feature-list');
    for (const f of list) {
      const li = node('li', undefined, 'model-feature-item');
      const head = node('div', undefined, 'model-feature-head');
      head.append(
        node('span', f.label),
        node('small', `${f.group} · ${Number(f.importance).toFixed(1)}%`, 'subtle'),
      );
      const bar = node('div', undefined, 'model-feature-bar');
      const fill = node('span');
      fill.style.width = `${Math.max(2, Math.min(100, (Number(f.importance) / maxImp) * 100)).toFixed(1)}%`;
      bar.append(fill);
      li.append(head, bar);
      ul.append(li);
    }
    return ul;
  };
  const top = listNode(items.slice(0, 10));
  const extra = items.slice(10);
  if (!extra.length) {
    return card(`Đặc trưng đầu vào của mô hình (${total} biến)`, top);
  }
  const more = node('details', undefined, 'model-feature-more');
  more.append(node('summary', `Xem thêm ${extra.length} nhóm biến còn lại`), listNode(extra));
  return card(`Đặc trưng đầu vào của mô hình (${total} biến)`, top, more);
}

function trialCard(info) {
  const inputs = {}, controls = node('div');
  for (const { key, label, start, step } of SLIDERS) {
    const [low, high] = info.ranges[key];
    const input = node('input'), value = node('output', String(start)), row = node('label', undefined, 'model-slider');
    Object.assign(input, { type: 'range', min: low, max: high, step, value: start });
    input.addEventListener('input', () => { value.textContent = input.value; });
    row.append(node('span', label), value, input);
    inputs[key] = input;
    controls.append(row);
  }
  const run = node('button', 'Chạy thử'), state = node('p', '', 'station-small'), results = node('div'), trialChartHost = node('div');
  run.type = 'button';
  state.setAttribute('role', 'status');
  const winText = (info.train_end && info.validation_end) ? `${dmy(info.train_end)} – ${dmy(info.validation_end)}` : 'kiểm chứng';
  const note = node('p', `Chạy thử trên tập kiểm chứng (${winText}) để đối chiếu tham số; không thay mô hình đang phục vụ.`, 'station-small');
  const box = card('Cấu hình và chạy thử', controls, run, state, results, trialChartHost, note);
  let timer = null, lastSeries = null;

  function renderTrialSeries(series) {
    trialChartHost.replaceChildren();
    if (!series || !Object.keys(series).length) return;
    const stations = (info.stations || []).filter(s => series[s.id]);
    if (!stations.length) return;
    const stSelect = node('select'); stSelect.setAttribute('aria-label', 'Trạm kiểm chứng bản chạy thử');
    for (const s of stations) {
      const o = node('option', s.name); o.value = s.id; stSelect.append(o);
    }
    const hSelect = node('select'); hSelect.setAttribute('aria-label', 'Tầm dự báo bản chạy thử');
    for (const [val, txt] of [['1', 'Ngày mai (1 ngày)'], ['3', 'Trước 3 ngày'], ['7', 'Trước 7 ngày']]) {
      const o = node('option', txt); o.value = val; hSelect.append(o);
    }
    const bar = node('div', undefined, 'station-controls');
    bar.append(stSelect, hSelect);
    const svgWrap = node('div');
    const draw = () => {
      const pts = series?.[stSelect.value]?.[hSelect.value] || [];
      const svg = trialOverlayChart(document, pts);
      svgWrap.replaceChildren(...(svg ? [svg, node('p', 'Xanh đậm: thực đo · Cam: đang dùng · Tím nét đứt: bản chạy thử mới.', 'station-small')] : [node('p', 'Chưa có dữ liệu trạm/tầm này.', 'station-small')]));
    };
    stSelect.addEventListener('change', draw);
    hSelect.addEventListener('change', draw);
    trialChartHost.append(node('h4', 'Phản hồi trên biểu đồ bản chạy thử'), bar, svgWrap);
    draw();
  }

  function show(status) {
    clearTimeout(timer);
    run.disabled = Boolean(status.running);
    const last = status.last;
    state.textContent = status.running ? `Đang chạy… ${status.elapsed_seconds} giây (tối đa ${info.limit_seconds / 60} phút).`
      : last?.failed || (last?.result ? `Lượt gần nhất: ${last.parameters.trees} cây, sâu ${last.parameters.max_depth}, lá ${last.parameters.min_leaf}. Học ${last.result.train_rows.toLocaleString('vi-VN')} dòng trước ${dmy(last.result.train_end)}, chấm ${last.result.scored_rows} dòng ở ${last.result.stations} trạm đến trước ${dmy(last.result.validation_end)}.` : '');
    results.replaceChildren(table(['Sai số trung bình (g/L)', 'Cả 7 tầm', 'Ngày mai', '3 ngày', '7 ngày'], trialRows(status.running ? null : last?.result)));
    const nextSeries = status.running ? null : last?.result?.series || null;
    if (nextSeries !== lastSeries) {
      lastSeries = nextSeries;
      renderTrialSeries(nextSeries);
    }
    if (status.running) timer = setTimeout(poll, 3000);
  }
  async function poll() {
    try { show(await requestJSON('/models/lab')); }
    catch (error) { state.textContent = `Chưa đọc được trạng thái: ${error.message}`; run.disabled = false; }
  }
  run.addEventListener('click', async () => {
    run.disabled = true;
    state.textContent = 'Đang khởi động…';
    try {
      const body = Object.fromEntries(Object.entries(inputs).map(([key, input]) => [key, Number(input.value)]));
      show(await requestJSON('/models/lab', { method: 'POST', body, timeoutMs: 60_000 }));
    } catch (error) { state.textContent = error.message; run.disabled = false; }
  });
  poll();
  return box;
}

function chartBlock(info) {
  const select = node('select'); select.setAttribute('aria-label', 'Trạm');
  for (const { id, name } of info.stations) { const option = node('option', name); option.value = id; select.append(option); }
  const host = node('div'), box = node('div', undefined, 'model-chart');
  const draw = () => host.replaceChildren(modelVsObservedSection(
    path => workspaceAPI(`/station-research/stations/${encodeURIComponent(select.value)}${path}`, { timeoutMs: 60_000 }), node));
  select.addEventListener('change', draw);
  const label = node('label', 'Trạm ', 'model-station'); label.append(select);
  box.append(label, host);
  draw();
  return box;
}

export function createModelPage(host) {
  let loaded = false;
  async function load() {
    if (loaded) return;
    loaded = true;
    host.replaceChildren(node('p', 'Đang đọc mô hình…'));
    try {
      const info = await requestJSON('/models/info', { timeoutMs: 90_000 });
      const steps = node('ol', undefined, 'model-steps');
      for (const [title, text] of [['Dữ liệu', 'Độ mặn cũ, trạm lân cận, triều, thời tiết, mùa'],
        [`${info.parameters.trees} cây`, 'Mỗi cây đưa ra một con số'], ['Trung bình', 'Gộp các cây thành dự báo'],
        ['Kiểm tra', 'So với cách giữ số đo cuối'], ['Bản đồ', 'Cách tốt hơn được dùng']]) {
        const item = node('li'); item.append(node('strong', title), node('small', text)); steps.append(item);
      }
      const statusMeta = info.last_forecast_date
        ? `Trạng thái: Đang hoạt động · Mốc dự báo 7 ngày theo số đo mới nhất ${dmy(info.last_forecast_date)}`
        : 'Trạng thái: Đang hoạt động';
      const top = node('div', undefined, 'model-grid');
      top.append(
        card('Mô hình đang chạy: rừng cây (Random Forest)',
          node('p', statusMeta, 'model-live-badge'),
          table(['Tham số', 'Giá trị', 'Nghĩa'], parameterRows(info)),
          node('p', `Mã kiểm tra của mô hình: ${info.model_sha256.slice(0, 16)}…`, 'station-small')),
        trialCard(info),
      );
      const featCard = featuresCard(info);
      const errors = card('Sai số trên tập kiểm tra cuối',
        node('p', `Ngày từ ${dmy(info.validation_end)} trở đi, mô hình không được học. Trung bình theo trạm, lúc 07h.`, 'station-small'),
        table(['Dự báo trước (ngày)', 'Số ngày-trạm', 'Số trạm', 'Lệch mô hình (g/L)', 'Lệch giữ số đo cuối (g/L)'],
          info.test_errors.map(row => [row.h, row.n, row.stations, fmtSalinity(row.model_mae), fmtSalinity(row.persistence_mae)])));
      host.replaceChildren(top, ...(featCard ? [featCard] : []), card('Cách hoạt động', steps), errors, chartBlock(info));
    } catch (error) {
      loaded = false;
      host.replaceChildren(node('p', `Chưa đọc được mô hình: ${error.message}`));
    }
  }
  return { load, reset() { loaded = false; host.replaceChildren(); } };
}
