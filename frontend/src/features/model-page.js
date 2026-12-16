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
    ['Ngày huấn luyện', dmy(info.trained_at), `Bản ${info.run_id}`]);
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
  const run = node('button', 'Chạy thử'), state = node('p', '', 'station-small'), results = node('div');
  run.type = 'button';
  state.setAttribute('role', 'status');
  const note = node('p', 'Chạy thử không thay mô hình đang dùng.', 'station-small');
  const box = card('Cấu hình và chạy thử', controls, run, state, results, note);
  let timer = null;

  function show(status) {
    clearTimeout(timer);
    run.disabled = Boolean(status.running);
    const last = status.last;
    state.textContent = status.running ? `Đang chạy… ${status.elapsed_seconds} giây (tối đa ${info.limit_seconds / 60} phút).`
      : last?.failed || (last?.result ? `Lượt gần nhất: ${last.parameters.trees} cây, sâu ${last.parameters.max_depth}, lá ${last.parameters.min_leaf}. Học ${last.result.train_rows.toLocaleString('vi-VN')} dòng trước ${dmy(last.result.train_end)}, chấm ${last.result.scored_rows} dòng ở ${last.result.stations} trạm đến trước ${dmy(last.result.validation_end)}.` : '');
    results.replaceChildren(table(['Sai số trung bình (g/L)', 'Cả 7 tầm', 'Ngày mai', '3 ngày', '7 ngày'], trialRows(status.running ? null : last?.result)));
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
      const top = node('div', undefined, 'model-grid');
      top.append(card('Mô hình đang chạy: rừng cây (Random Forest)', table(['Tham số', 'Giá trị', 'Nghĩa'], parameterRows(info)),
        node('p', `Mã kiểm tra của mô hình: ${info.model_sha256.slice(0, 16)}…`, 'station-small')), trialCard(info));
      const errors = card('Sai số trên tập kiểm tra cuối',
        node('p', `Ngày từ ${dmy(info.validation_end)} trở đi, mô hình không được học. Trung bình theo trạm, lúc 07h.`, 'station-small'),
        table(['Dự báo trước (ngày)', 'Số ngày-trạm', 'Số trạm', 'Lệch mô hình (g/L)', 'Lệch giữ số đo cuối (g/L)'],
          info.test_errors.map(row => [row.h, row.n, row.stations, fmtSalinity(row.model_mae), fmtSalinity(row.persistence_mae)])));
      host.replaceChildren(top, card('Cách hoạt động', steps), errors, chartBlock(info));
    } catch (error) {
      loaded = false;
      host.replaceChildren(node('p', `Chưa đọc được mô hình: ${error.message}`));
    }
  }
  return { load, reset() { loaded = false; host.replaceChildren(); } };
}
