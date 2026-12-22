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
const PARAM_LABELS = {
  trees: 'Số cây quyết định',
  max_depth: 'Độ sâu tối đa',
  min_leaf: 'Mẫu tối thiểu mỗi lá',
  max_features: 'Tỷ lệ biến mỗi nhánh',
  seed: 'Hạt giống ngẫu nhiên',
};
const MEANING = {
  trees: 'Số cây cùng đưa ra dự báo', max_depth: 'Số tầng câu hỏi tối đa của mỗi cây', min_leaf: 'Số mẫu ít nhất ở mỗi lá',
  max_features: 'Phần đầu vào mỗi lần chia được xem', seed: 'Số cố định để chạy lại ra cùng kết quả',
};
const dmy = iso => `${iso.slice(8, 10)}/${iso.slice(5, 7)}/${iso.slice(0, 4)}`;

export function parameterRows(info) {
  const rows = Object.entries(MEANING).map(([key, meaning]) => {
    const value = info.parameters[key];
    return [PARAM_LABELS[key] || key, key === 'max_features' && Math.abs(value - 1 / 3) < 1e-6 ? '1/3' : String(value), meaning];
  });
  rows.push(['Số dòng học (07h)', info.fit_rows.toLocaleString('vi-VN'), 'Gồm 7 tầm ngày và ca giấu lịch sử'],
    ['Ngày huấn luyện', dmy(info.trained_at), info.version ? `Phiên bản ${info.version}` : 'Bản đang phục vụ']);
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

const fmtPct = value => (Number.isFinite(value)
  ? `${value.toLocaleString('vi-VN', { minimumFractionDigits: 1, maximumFractionDigits: 1 })}%`
  : '—');

export function testErrorRows(info) {
  return (info?.test_errors || []).map(row => [
    row.h,
    row.n,
    row.stations,
    fmtSalinity(row.model_mae),
    fmtSalinity(row.persistence_mae),
    Number.isFinite(row.model_fnr1_pct) ? `${fmtPct(row.model_fnr1_pct)} / ${fmtPct(row.persistence_fnr1_pct)}` : '—',
    Number.isFinite(row.model_fnr4_pct) ? `${fmtPct(row.model_fnr4_pct)} / ${fmtPct(row.persistence_fnr4_pct)}` : '—',
  ]);
}

function missSummaryBlock(info) {
  const miss = info?.miss_summary;
  if (!miss?.thr_1 || !miss?.thr_4) return null;
  const rows = info.test_errors || [];
  const meanOf = key => (rows.length ? rows.reduce((s, r) => s + (Number(r[key]) || 0), 0) / rows.length : null);
  const macroModel = meanOf('model_mae');
  const macroPers = meanOf('persistence_mae');
  const gated = miss.served_gated || {};
  const kpis = [
    [
      'Lệch TB (MAE 7 tầm)',
      macroModel != null ? `${fmtSalinity(macroModel)} g/L` : '—',
      macroPers != null ? `Giữ số đo cuối: ${fmtSalinity(macroPers)} g/L` : '',
    ],
    [
      'Bỏ sót mốc ≥ 1 g/L',
      fmtPct(miss.thr_1.model_fnr_pct),
      `${miss.thr_1.model_missed}/${miss.thr_1.n_ge} ca · giữ số đo: ${fmtPct(miss.thr_1.persistence_fnr_pct)}`,
    ],
    [
      'Bỏ sót mốc ≥ 4 g/L',
      fmtPct(miss.thr_4.model_fnr_pct),
      `${miss.thr_4.model_missed}/${miss.thr_4.n_ge} ca · giữ số đo: ${fmtPct(miss.thr_4.persistence_fnr_pct)}`,
    ],
    [
      'Sau cổng kiểm soát',
      fmtPct(gated.miss4_fnr_pct),
      `Bỏ sót ≥ 4 g/L · ${gated.passed_pairs || 0}/${gated.total_pairs || 0} cặp dùng mô hình`,
    ],
  ];
  const grid = node('div', undefined, 'model-kpi-grid');
  for (const [label, val, sub] of kpis) {
    const item = node('div', undefined, 'model-kpi');
    item.append(node('span', label, 'model-kpi-label'), node('strong', val, 'model-kpi-value'));
    if (sub) item.append(node('small', sub, 'model-kpi-sub'));
    grid.append(item);
  }
  const wrap = node('div');
  wrap.append(
    grid,
    node('p', 'Độ bỏ sót (FNR) là tỷ lệ ca thực tế vượt ngưỡng nhưng dự báo dưới ngưỡng trên tập kiểm tra độc lập. Cặp trạm×tầm không vượt qua cổng kiểm soát sẽ giữ số đo cuối để hạn chế bỏ sót.', 'station-small'),
  );
  return wrap;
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
  const inputs = {}, outputs = {}, controls = node('div');
  const clamp = (val, low, high) => Math.max(low, Math.min(high, val));
  for (const { key, label, start, step } of SLIDERS) {
    const [low, high] = info.ranges[key];
    const initial = clamp(Number(info.parameters?.[key] ?? start), low, high);
    const input = node('input'), value = node('output', String(initial)), row = node('label', undefined, 'model-slider');
    Object.assign(input, { type: 'range', min: low, max: high, step, value: initial });
    input.addEventListener('input', () => { value.textContent = input.value; });
    row.append(node('span', label), value, input);
    inputs[key] = input;
    outputs[key] = value;
    controls.append(row);
  }
  const run = node('button', 'Chạy thử'), resetBtn = node('button', 'Đặt lại theo bản đang dùng', 'model-btn-secondary');
  const state = node('p', '', 'station-small'), results = node('div'), trialChartHost = node('div');
  run.type = 'button';
  resetBtn.type = 'button';
  resetBtn.addEventListener('click', () => {
    for (const { key, start } of SLIDERS) {
      const [low, high] = info.ranges[key];
      const targetVal = clamp(Number(info.parameters?.[key] ?? start), low, high);
      inputs[key].value = String(targetVal);
      outputs[key].textContent = String(targetVal);
    }
  });
  const btnRow = node('div', undefined, 'model-trial-actions');
  btnRow.append(run, resetBtn);
  state.setAttribute('role', 'status');
  const winText = (info.train_end && info.validation_end) ? `${dmy(info.train_end)} – ${dmy(info.validation_end)}` : 'kiểm chứng';
  const note = node('p', `Chạy thử trên tập kiểm chứng (${winText}) để đối chiếu tham số; không thay mô hình đang phục vụ.`, 'station-small');
  const box = card('Cấu hình và chạy thử', controls, btnRow, state, results, trialChartHost, note);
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
    for (const [val, txt] of [['1', 'Trước 1 ngày'], ['3', 'Trước 3 ngày'], ['7', 'Trước 7 ngày']]) {
      const o = node('option', txt); o.value = val; hSelect.append(o);
    }
    const bar = node('div', undefined, 'station-controls');
    bar.append(stSelect, hSelect);
    const svgWrap = node('div');
    const draw = () => {
      const pts = series?.[stSelect.value]?.[hSelect.value] || [];
      const svg = trialOverlayChart(document, pts);
      if (!svg) {
        svgWrap.replaceChildren(node('p', 'Chưa có dữ liệu trạm/tầm này.', 'station-small'));
        return;
      }
      const legend = node('div', undefined, 'mvo-legend');
      legend.setAttribute('role', 'list');
      for (const [label, color, kind] of [
        ['Thực đo', '#0f766e', 'line'],
        ['Mô hình đang dùng', '#c2410c', 'line'],
        ['Bản chạy thử mới', '#6d28d9', 'dashed'],
      ]) {
        const entry = node('span', undefined, 'mvo-legend-item');
        entry.setAttribute('role', 'listitem');
        const swatch = node('span', undefined, `mvo-swatch mvo-swatch-${kind}`);
        swatch.setAttribute('aria-hidden', 'true');
        swatch.style.setProperty('--swatch-color', color);
        entry.append(swatch, document.createTextNode(label));
        legend.append(entry);
      }
      svgWrap.replaceChildren(legend, svg);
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
      : last?.failed || (last?.result
        ? `Lượt gần nhất: ${last.parameters.trees} cây, sâu ${last.parameters.max_depth}, lá ${last.parameters.min_leaf}. Học ${last.result.train_rows.toLocaleString('vi-VN')} dòng trước ${dmy(last.result.train_end)}, chấm ${last.result.scored_rows} dòng ở ${last.result.stations} trạm đến trước ${dmy(last.result.validation_end)}.`
        : `Chưa có lượt chạy thử cho bản ${info.version || 'hiện tại'} (tập kiểm chứng ${winText}). Điều chỉnh thanh trượt rồi bấm "Chạy thử".`);
    results.replaceChildren(table(['Sai số trung bình (g/L)', 'Cả 7 tầm', '1 ngày', '3 ngày', '7 ngày'], trialRows(status.running ? null : last?.result)));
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
      const stepItems = info.architecture === 'COUPLED_TEMPORAL_ML_SPATIAL_LAP_MM3'
        ? [
          ['Dữ liệu & Kênh 3 cửa', 'Độ mặn cũ, đường nước 3 cửa biển (Soài Rạp – Cửa Tiểu – Cửa Đại), triều, khí tượng'],
          [`${info.parameters.trees} cây RF`, 'Dự báo biến động độ mặn từ số đo gần nhất cho trạm đang đo'],
          ['Lan truyền đồ thị', 'Dùng toán tử Laplacian 3 cửa suy rộng cho trạm thiếu số đo gần đây'],
          ['Cổng kiểm soát', 'So MAE (≤ 95%) và độ bỏ sót mốc 4 g/L với cách giữ số đo cuối'],
          ['Bản đồ mặn', 'Tổ hợp đạt chuẩn dùng mô hình; chưa đạt giữ số đo cuối để giảm bỏ sót'],
        ]
        : [
          ['Dữ liệu', 'Độ mặn cũ, trạm lân cận, triều, thời tiết, mùa'],
          [`${info.parameters.trees} cây`, 'Mỗi cây đưa ra một con số'],
          ['Trung bình', 'Gộp các cây thành dự báo'],
          ['Kiểm tra', 'So với cách giữ số đo cuối'],
          ['Bản đồ', 'Cách tốt hơn được dùng'],
        ];
      for (const [title, text] of stepItems) {
        const item = node('li'); item.append(node('strong', title), node('small', text)); steps.append(item);
      }
      const verLabel = info.version ? `Bản ${info.version} · ` : '';
      const statusMeta = info.last_forecast_date
        ? `Trạng thái: Đang hoạt động · ${verLabel}Mốc dự báo 7 ngày theo số đo mới nhất ${dmy(info.last_forecast_date)}`
        : `Trạng thái: Đang hoạt động · ${info.version || ''}`.trim();
      const servingTitle = info.architecture === 'COUPLED_TEMPORAL_ML_SPATIAL_LAP_MM3'
        ? 'Mô hình đang chạy: Rừng cây (Random Forest) + Đồ thị kênh 3 cửa'
        : 'Mô hình đang chạy: Rừng cây (Random Forest)';
      const missBlock = missSummaryBlock(info);
      const top = node('div', undefined, 'model-grid');
      top.append(
        card(servingTitle,
          node('p', statusMeta, 'model-live-badge'),
          table(['Tham số', 'Giá trị', 'Nghĩa'], parameterRows(info)),
          ...(missBlock ? [missBlock] : [])),
        trialCard(info),
      );
      const featCard = featuresCard(info);
      const errors = card('Sai số và độ bỏ sót trên tập kiểm tra cuối',
        node('p', `Ngày từ ${dmy(info.validation_end)} trở đi, mô hình không được học. Trung bình theo trạm lúc 07h; cột bỏ sót tính trên toàn bộ các ngày-trạm vượt ngưỡng.`, 'station-small'),
        table(['Tầm (ngày)', 'Số ngày-trạm', 'Số trạm', 'Lệch mô hình (g/L)', 'Lệch giữ số đo (g/L)', 'Bỏ sót ≥ 1 g/L (MH / Giữ)', 'Bỏ sót ≥ 4 g/L (MH / Giữ)'],
          testErrorRows(info)));
      host.replaceChildren(top, ...(featCard ? [featCard] : []), card('Cách hoạt động', steps), errors, chartBlock(info));
    } catch (error) {
      loaded = false;
      host.replaceChildren(node('p', `Chưa đọc được mô hình: ${error.message}`));
    }
  }
  return { load, reset() { loaded = false; host.replaceChildren(); } };
}
