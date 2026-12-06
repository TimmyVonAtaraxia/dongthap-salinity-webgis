// Read-only public views of the research results. Every number comes from the API; the server decides what a visitor may see.
import { node } from '../shared/ui.js';
import { workspaceAPI } from '../shared/workspace-api.js';

export const LABEL_TEXT = { h07: 'Độ mặn 07 giờ', peak2: 'Cực đại hai đỉnh triều', morning: 'Cực đại tính đến sáng' };
export const GROUP_TEXT = { A: 'A · có dự báo từ lịch sử tại trạm', B: 'B · dự báo chuyển giao hoặc thiếu lịch sử', C: 'C · chỉ ước lượng bằng nội suy giữa neo', D: 'D · chưa đủ dữ liệu' };
export const VERDICT_TEXT = { PASS: 'đạt tiêu chí', EXPERIMENTAL: 'thử nghiệm', WORSE: 'kém persistence', TOO_FEW: 'quá ít mẫu', NO_TEST: 'chưa kiểm được' };
const format = (v, d = 2) => (v === null || v === undefined || v === '' ? '—' : new Intl.NumberFormat('vi-VN', { maximumFractionDigits: d, minimumFractionDigits: d }).format(v));
const count = v => (v === null || v === undefined ? '—' : new Intl.NumberFormat('vi-VN').format(v));

/** One line per horizon of a station and label: model error against persistence on the same rows. Pure. */
export function resultLine(cell) {
  if (!cell) return 'chưa có mẫu kiểm';
  const slot = cell.history ? 'history' : 'direct';
  const models = cell[slot] || {};
  const parts = ['RF', 'MLP'].filter(m => models[m]).map(m => `${m} ${format(models[m].mae)} (${VERDICT_TEXT[models[m].verdict] || '—'}, n=${models[m].n})`);
  if (!parts.length) return 'chưa có mẫu kiểm';
  if (cell.persistence?.n) parts.push(`giữ giá trị cuối ${format(cell.persistence.mae)}`);
  return `${slot === 'direct' ? 'trực tiếp, không dùng lịch sử: ' : ''}${parts.join(' · ')}`;
}

export function filterStations(stations, { group = '', label = '', branch = '', text = '' } = {}) {
  const needle = text.trim().toLocaleLowerCase('vi');
  return stations.filter(s => (!group || s.group === group) && (!label || s.labels[label]) && (!branch || (s.branch || '(chưa rõ)') === branch)
    && (!needle || `${s.name} ${s.station_id}`.toLocaleLowerCase('vi').includes(needle)));
}

export function formatMissingByConfig(missingByConfig) {
  const entries = Object.entries(missingByConfig || {});
  if (!entries.length) return '—';
  const groups = new Map();
  for (const [cfg, vars] of entries) {
    const list = Array.isArray(vars) ? vars : [];
    const sig = list.join(', ');
    if (!groups.has(sig)) groups.set(sig, { configs: [], vars: list });
    groups.get(sig).configs.push(cfg);
  }
  return Array.from(groups.values())
    .map(({ configs, vars }) => `${configs.join('/')}: ${vars.length ? vars.join(', ') : 'đủ biến'}`)
    .join(' · ');
}

export function summarizeMissingByStation(records) {
  const list = Array.isArray(records) ? records : [];
  const hasRf = list.some(r => r?.model_name === 'RF');
  const source = hasRf ? list.filter(r => r?.model_name === 'RF') : list;
  const groups = new Map();
  for (const r of source) {
    const canonicalMissingSig = JSON.stringify(
      Object.entries(r.missing_by_config || {}).map(([k, v]) => [k, Array.isArray(v) ? v : []]),
    );
    const key = `${r.station_id}|${r.target_type}|${r.forecast_status ?? ''}|${r.data_age ?? ''}|${canonicalMissingSig}`;
    if (!groups.has(key)) {
      groups.set(key, {
        station_id: r.station_id,
        target_type: r.target_type,
        horizonsSet: new Set(),
        datesSet: new Set(),
        data_age: r.data_age,
        forecast_status: r.forecast_status,
        missing_by_config: r.missing_by_config,
      });
    }
    const g = groups.get(key);
    if (Number.isFinite(Number(r.forecast_horizon)) && Number(r.forecast_horizon) > 0) {
      g.horizonsSet.add(Number(r.forecast_horizon));
    }
    if (r.valid_date) g.datesSet.add(r.valid_date);
  }
  return Array.from(groups.values()).map(({ horizonsSet, datesSet, ...rest }) => ({
    ...rest,
    horizons: Array.from(horizonsSet).sort((a, b) => a - b),
    dates: Array.from(datesSet).sort(),
  }));
}

function formatMergedTargets(horizons, dates) {
  if (!dates.length) return horizons.length ? horizons.map(h => `D+${h}`).join(', ') : '—';
  if (dates.length === 1) {
    return horizons.length === 1 ? `D+${horizons[0]} (${dates[0]})` : dates[0];
  }
  const prefix = horizons.length ? `${horizons.map(h => `D+${h}`).join(', ')} · ` : '';
  return `${prefix}${dates[0]} → ${dates[dates.length - 1]}`;
}

function table(headers, rows) {
  const wrap = node('div', undefined, 'table-wrap tall');
  const element = node('table', undefined, 'research-table');
  const head = node('thead'); const heading = node('tr');
  headers.forEach(h => heading.append(node('th', h))); head.append(heading);
  const body = node('tbody');
  for (const values of rows) { const tr = node('tr'); values.forEach(v => tr.append(v instanceof Node ? v : node('td', v))); body.append(tr); }
  element.append(head, body); wrap.append(element);
  return wrap;
}

function select(label, options, onChange) {
  const wrap = node('label', label);
  const element = node('select');
  for (const [value, text] of options) { const option = node('option', text); option.value = value; element.append(option); }
  element.addEventListener('change', onChange);
  wrap.append(element);
  return { wrap, element };
}

function stats(items) {
  const grid = node('div', undefined, 'research-stats');
  for (const [value, label] of items) { const box = node('div'); box.append(node('strong', count(value)), node('span', label)); grid.append(box); }
  return grid;
}

let cache = null;
let forRole = null;
function load(path) { return workspaceAPI(path, { timeoutMs: 60_000 }); }
function summaryOnce(role) {
  if (!cache || forRole !== role) { forRole = role; cache = Promise.all([load('/station-research/catalog'), load('/station-research/forecast/summary').catch(error => ({ error }))]); cache.catch(() => { cache = null; }); }
  return cache;
}
export function resetResearchPublic() { cache = null; }

function failure(host, error) {
  host.dataset.ready = '';
  host.replaceChildren(node('p', `Không đọc được dữ liệu nghiên cứu: ${error.message}`, 'notice error'));
}

export async function renderResearchOverview(host) {
  if (!host || host.dataset.ready) return;
  host.dataset.ready = '1';
  host.replaceChildren(node('p', 'Đang đọc phạm vi dữ liệu nghiên cứu…', 'subtle'));
  try {
    const [catalog, forecast] = await summaryOnce('overview');
    const stations = catalog.stations;
    const anchors = Object.values(catalog.systems).reduce((sum, s) => sum + s.anchors.length, 0);
    const c = forecast.counts;
    const items = [[stations.length, 'trạm trong danh mục'], [stations.filter(s => s.location).length, 'trạm có vị trí'], [stations.filter(s => s.rows > 0).length, 'trạm có số đo lịch sử'],
      [anchors, 'trạm làm neo nội suy được'], [c?.direct_forecast, 'trạm có độ phủ đầu vào dự báo hồi cứu'], [c?.interpolatable, 'trạm nằm giữa các neo dự báo tiềm năng']];
    const byBranch = new Map();
    for (const s of stations) {
      const key = s.branch || '(chưa rõ nhánh)';
      const v = byBranch.get(key) || [0, 0, 0, null, null];
      v[0] += 1; v[1] += s.location ? 1 : 0; v[2] += s.rows;
      v[3] = !v[3] || (s.first && s.first < v[3]) ? s.first : v[3]; v[4] = !v[4] || s.last > v[4] ? s.last : v[4];
      byBranch.set(key, v);
    }
    host.replaceChildren(node('h3', 'Phạm vi dữ liệu nghiên cứu'), stats(items),
      table(['Nhánh sông', 'Trạm', 'Có vị trí', 'Dòng số đo', 'Từ', 'Đến'], [...byBranch].sort((a, b) => b[1][0] - a[1][0]).map(([k, v]) => [k, count(v[0]), count(v[1]), count(v[2]), v[3] || '—', v[4] || '—'])),
      node('p', 'Vị trí gồm cả tọa độ gần đúng và đang chờ xác minh. Dự báo là kết quả đánh giá hồi cứu, chưa phát hành dự báo tương lai.', 'subtle'));
  } catch (error) { failure(host, error); }
}

export async function renderSourceCatalog(host) {
  if (!host || host.dataset.ready) return;
  host.dataset.ready = '1';
  host.replaceChildren(node('p', 'Đang đọc danh mục nguồn…', 'subtle'));
  try {
    const [sources, series] = await Promise.all([load('/station-research/sources'), load('/station-research/series')]);
    const panel = node('section', undefined, 'panel');
    panel.append(node('h3', 'Danh mục nguồn dữ liệu'),
      table(['Nguồn', 'Trạm', 'Dòng', 'Từ', 'Đến', 'Loại số đo', 'Giá trị trên trang công khai', 'Ghi chú quyền'],
        sources.items.map(s => [s.source_dataset, count(s.stations), count(s.rows), s.first, s.last, s.statistics.join(', '), s.public ? 'Có' : 'Không (chỉ danh mục)', s.rights_status])),
      node('h3', 'Chuỗi thủy văn và khí tượng'),
      table(['Chuỗi', 'Nguồn', 'Đơn vị', 'Độ phân giải', 'Từ', 'Đến', 'Công khai'],
        series.items.map(s => [s.label, s.source, s.unit, s.resolution, s.first, s.last, s.rights_class === 'PUBLIC' ? 'Có' : 'Không'])),
      node('p', Object.values(sources.citations).join(' · '), 'subtle'));
    host.replaceChildren(panel);
  } catch (error) { failure(host, error); }
}

function sonChart(points, unit) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = document.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 720 220'); svg.setAttribute('class', 'research-chart-wide'); svg.setAttribute('role', 'img');
  const times = points.map(p => Date.parse(p[0]));
  const [t0, t1] = [Math.min(...times), Math.max(...times)];
  const top = Math.max(...points.flatMap(p => [p[1], p[2]]), 1e-9);
  svg.setAttribute('aria-label', `${points.length} ngày, quan trắc và dự báo, cao nhất ${top.toFixed(1)} ${unit}`);
  const x = t => 40 + (t1 === t0 ? 0.5 : (t - t0) / (t1 - t0)) * 670;
  const y = v => 195 - (v / top) * 180;
  const add = (tag, attributes, text) => { const e = document.createElementNS(ns, tag); for (const [k, v] of Object.entries(attributes)) e.setAttribute(k, v); if (text) e.textContent = text; svg.append(e); };
  add('line', { x1: 40, y1: 195, x2: 710, y2: 195, stroke: '#94a3b8' });
  add('text', { x: 2, y: 14, 'font-size': 11 }, `${top.toFixed(1)} ${unit}`);
  add('text', { x: 40, y: 212, 'font-size': 11 }, points[0][0]);
  add('text', { x: 710, y: 212, 'font-size': 11, 'text-anchor': 'end' }, points.at(-1)[0]);
  for (const [index, color] of [[1, '#0f172a'], [2, '#0d9488']]) {
    let run = [];
    const flush = () => { if (run.length > 1) add('polyline', { fill: 'none', stroke: color, 'stroke-width': 1, points: run.join(' ') }); else if (run.length) { const [cx, cy] = run[0].split(','); add('circle', { cx, cy, r: 1.2, fill: color }); } run = []; };
    points.forEach((p, i) => { if (i && times[i] - times[i - 1] > 1.5 * 86_400_000) flush(); run.push(`${x(times[i]).toFixed(1)},${y(p[index]).toFixed(1)}`); });
    flush();
  }
  return svg;
}

function sonDocPanel(forecast) {
  const panel = node('section', undefined, 'panel');
  panel.append(node('h3', 'Sơn Đốc: quan trắc và dự báo chuyển giao (hồi cứu 2010–2012)'));
  const output = node('div');
  const config = select('Biến đầu vào', [['G5', 'Có lịch sử tại trạm'], ['G8', 'Không dùng lịch sử tại trạm']], draw);
  const model = select('Mô hình', [['RF', 'Random Forest'], ['MLP', 'MLP']], draw);
  const horizon = select('Trước', [['1', 'D+1'], ['3', 'D+3'], ['7', 'D+7']], draw);
  const controls = node('div', undefined, 'forecast-controls'); controls.append(config.wrap, model.wrap, horizon.wrap);
  panel.append(controls, output);
  let asked = 0;
  async function draw() {
    const mine = ++asked;
    try {
      const data = await load(`/station-research/forecast/series?station_id=SONDOC&config=${config.element.value}&model=${model.element.value}&h=${horizon.element.value}`);
      if (mine !== asked) return;
      if (!data.points.length) { output.replaceChildren(node('p', data.reason || 'Không có chuỗi.', 'subtle')); return; }
      const mae = i => data.points.reduce((s, p) => s + Math.abs(p[i] - p[1]), 0) / data.points.length;
      output.replaceChildren(sonChart(data.points, data.unit),
        node('p', `Đen: quan trắc 07 giờ · Xanh: dự báo. ${data.points.length} ngày · MAE mô hình ${format(mae(2))} g/L, giữ giá trị cuối ${format(mae(3))} g/L.`, 'subtle'),
        node('p', data.note, 'subtle'));
    } catch (error) { if (mine === asked) output.replaceChildren(node('p', error.message, 'notice error')); }
  }
  if (forecast.public_series_index?.length) draw(); else output.append(node('p', 'Chưa có chuỗi công khai trong gói kết quả.', 'subtle'));
  return panel;
}

export async function renderResearchForecast(host) {
  if (!host || host.dataset.ready) return;
  host.dataset.ready = '1';
  host.replaceChildren(node('p', 'Đang đọc kết quả dự báo nghiên cứu…', 'subtle'));
  try {
    const [, forecast] = await summaryOnce('forecast');
    if (forecast.error) throw forecast.error;
    const c = forecast.counts;
    const head = node('section', undefined, 'panel');
    head.append(node('p', forecast.nature, 'notice'), stats([[c.catalogue, 'trạm trong danh mục'], [c.with_daily_label, 'trạm có nhãn ngày'], [c.groups.A, 'nhóm A'], [c.groups.B, 'nhóm B'],
      [c.groups.C, 'nhóm C'], [c.groups.D, 'nhóm D'], [c.without_latest_observation, 'trạm có độ phủ M5 trong hồi cứu'], [c.future_forecasts_issued, 'dự báo tương lai đã phát hành']]),
      node('p', Object.values(GROUP_TEXT).join(' · '), 'subtle'));

    const detail = node('section', undefined, 'panel');
    const holder = node('div');
    const branches = [...new Set(forecast.stations.map(s => s.branch || '(chưa rõ)'))].sort();
    const label = select('Loại nhãn', Object.entries(LABEL_TEXT), draw);
    const group = select('Nhóm', [['', 'Tất cả'], ...['A', 'B', 'C', 'D'].map(g => [g, g])], draw);
    const branch = select('Nhánh', [['', 'Tất cả'], ...branches.map(b => [b, b])], draw);
    const horizon = select('Trước', [['1', 'D+1'], ['3', 'D+3'], ['7', 'D+7']], draw);
    const search = node('input'); search.type = 'search'; search.placeholder = 'Tên trạm…'; search.setAttribute('aria-label', 'Tìm trạm'); search.addEventListener('input', draw);
    const controls = node('div', undefined, 'forecast-controls'); controls.append(label.wrap, group.wrap, branch.wrap, horizon.wrap, search);
    detail.append(node('h3', 'Từng trạm: khả năng dự báo và sai số (g/L)'), controls, holder);
    function draw() {
      const kind = label.element.value, h = horizon.element.value;
      const list = filterStations(forecast.stations, { group: group.element.value, branch: branch.element.value, text: search.value });
      holder.replaceChildren(node('p', `${list.length}/${forecast.stations.length} trạm`, 'subtle'), table(['Trạm', 'Nhánh', 'Nhóm', `Cấu hình (${LABEL_TEXT[kind]})`, `MAE D+${h}`, 'Nội suy từ dự báo hai trạm kề'],
        list.map(s => {
          const v = s.labels[kind];
          const cell = v?.results?.[h];
          const interpolated = cell?.interpolation?.RF_interp;
          return [s.name, s.branch || '—', v ? v.group : s.group,
            v ? `${Object.entries(v.rows_by_config).filter(([, r]) => r[h] > 0).map(([k]) => k).join(', ')}${v.proxy_tide ? ' · triều đại diện' : ''}` : 'không có nhãn loại này',
            v ? resultLine(cell) : '—', interpolated ? `RF ${format(interpolated.mae)} (n=${interpolated.n})` : (s.interpolatable_labels.includes(kind) ? 'nằm giữa hai neo' : '—')];
        })));
      drawPooled(kind, h);
    }

    const pooled = node('section', undefined, 'panel');
    function drawPooled(kind, h) {
      const rows = forecast.pooled_common.filter(r => r.target_type === kind && r.variant === 'all' && String(r.h) === h);
      const coverage = forecast.coverage.filter(r => r.target_type === kind && String(r.h) === h);
      const reaches = forecast.reaches.filter(r => r.target_type === kind && r.anchors > 1);
      pooled.replaceChildren(node('h3', `So cấu hình trên cùng tập mẫu · ${LABEL_TEXT[kind]} · D+${h}`),
        rows.length ? table(['Cấu hình', 'Mô hình', 'Trạm', 'Mẫu', 'MAE', 'RMSE', 'Sai lệch', 'Bỏ sót ≥4 g/L', 'Báo giả'],
          rows.map(r => [r.config, r.model, count(r.stations), count(r.n), format(r.mae), format(r.rmse), format(r.bias), count(r.misses), count(r.false_alarms)]))
          : node('p', 'Nhãn này chấm theo cách tách riêng; xem bảng trạm.', 'subtle'),
        node('p', 'Trung bình đều theo trạm. M1 lịch sử và mùa; M2 thêm triều, lưu lượng, mực nước; M3 thêm khí tượng; M4 thêm vị trí và trạm lân cận; M5 không dùng lịch sử tại trạm.', 'subtle'),
        node('h3', 'Độ phủ và khả năng chạy tại ngày phát'),
        table(['Cấu hình', 'Trạm phục vụ được', 'Trạm có mẫu kiểm', 'Chạy được với dữ liệu có lúc phát hành?'], coverage.map(r => [r.config, count(r.stations_servable), count(r.stations_tested), forecast.inference[r.config]])),
        node('p', reaches.length ? `Đoạn sông giữa các neo dự báo: ${reaches.map(r => `${r.river_system} km ${format(r.from_km, 1)}–${format(r.to_km, 1)} (${format(r.length_km, 1)} km, ${r.anchors} neo)`).join('; ')}.` : 'Chưa có đoạn sông nào có hai neo dự báo cho nhãn này.', 'subtle'));
    }
    draw();
    host.replaceChildren(head, detail, pooled, sonDocPanel(forecast));
    const auditHost = node('section', undefined, 'panel');
    host.prepend(auditHost);
    await renderForecastDelivery(auditHost);
  } catch (error) { failure(host, error); }
}

export async function renderForecastDelivery(host) {
  host.replaceChildren(node('p', 'Đang đối chiếu chất lượng và lần chạy inference…', 'subtle'));
  try {
    const [audit, future] = await Promise.all([load('/station-research/forecast/quality'), load('/station-research/forecast/future')]);
    const c = audit.counts;
    host.replaceChildren(node('h3', 'Chất lượng thực tế và khả năng phát hành'),
      stats([[c.trained_on_own_rows, 'trạm góp mẫu huấn luyện'], [c.tested, 'trạm có mẫu kiểm tra'],
        [c.at_least_one_passing_cell, 'trạm có tổ hợp M1–M5 đạt tiêu chí'],
        [c.forecast_with_coordinates, 'trạm hồi cứu có vị trí'], [c.forecast_without_coordinates, 'trạm hồi cứu chưa có tọa độ']]),
      node('p', 'Một tổ hợp đạt tiêu chí hồi cứu không xác nhận mọi mô hình và mọi tầm dự báo của trạm. Tập validation riêng không áp dụng vì protocol cố định siêu tham số.', 'subtle'),
      node('p', `M1–M5 trên phép thử chính: ${c.trained_main_splits} trạm góp mẫu huấn luyện, ${c.tested_main_splits} trạm có mẫu kiểm. Tính cả Morning Max khác mùa: ${c.tested_m1_m5_all_splits} trạm có mẫu kiểm. Tổng số có thêm các phép thử G và chuyển giao Sơn Đốc; không cộng trùng trạm.`, 'subtle'),
      node('p', 'Khoảng 95% thể hiện chênh lệch MAE hồi cứu với persistence. Chưa có khoảng dự báo được hiệu chuẩn cho giá trị tương lai.', 'subtle'));
    for (const station of audit.not_forecast) host.append(node('p', `Có nhãn ngày nhưng chưa phục vụ được: ${station.name} (${station.station_id}). Không có cặp lịch sử đủ điều kiện; thiếu điều kiện biển phù hợp cho M5.`, 'notice'));

    const futureBox = node('section', undefined, 'forecast-delivery-status');
    futureBox.append(node('h3', 'Dự báo tương lai thực sự'),
      node('p', future.counts.issued ? `${future.counts.issued} dự báo nghiên cứu đã tạo.` : 'Chưa phát hành dự báo tương lai: đầu vào hiện tại chưa đủ điều kiện.', 'notice'),
      node('p', future.issue_time ? `Lần kiểm tra: ${new Date(future.issue_time).toLocaleString('vi-VN', { timeZone: 'Asia/Ho_Chi_Minh' })} (UTC+7). ${future.counts.stations_issuable} trạm đủ dữ liệu.` : future.message, 'subtle'));
    const grouped = summarizeMissingByStation(future.records || []);
    const blocked = node('details'); blocked.append(node('summary', `Biến còn thiếu theo trạm và tầm dự báo (${grouped.length} dòng)`));
    const names = new Map(audit.stations.map(s => [s.station_id, s.name]));
    blocked.append(table(['Trạm', 'Loại nhãn', 'Tầm / Ngày đích', 'Tuổi số đo (ngày)', 'Trạng thái', 'Biến thiếu theo cấu hình'], grouped.map(r => [
      names.get(r.station_id) || r.station_id, LABEL_TEXT[r.target_type], formatMergedTargets(r.horizons, r.dates), r.data_age ?? '—',
      r.forecast_status === 'ISSUED_RESEARCH' ? 'Đã phát hành nghiên cứu' : 'Chưa đủ đầu vào',
      formatMissingByConfig(r.missing_by_config)])));
    futureBox.append(blocked); host.append(futureBox);

    const controls = node('div', undefined, 'forecast-controls');
    const station = select('Trạm', audit.stations.filter(s => s.has_daily_label).map(s => [s.station_id, `${s.name}${s.coordinate ? '' : ' · chưa có tọa độ'}`]), draw);
    const label = select('Loại nhãn', Object.entries(LABEL_TEXT), draw);
    const config = select('Cấu hình', ['M1', 'M2', 'M3', 'M4', 'M5'].map(k => [k, k]), draw);
    const model = select('Mô hình', [['RF', 'Random Forest'], ['MLP', 'MLP']], draw);
    const horizon = select('Tầm dự báo', [['1', 'D+1'], ['3', 'D+3'], ['7', 'D+7']], draw);
    const split = select('Phép thử', [['all', 'Temporal (h07, peak2)'], ['S1', 'Morning Max · trong mùa'], ['S2', 'Morning Max · khác mùa']], draw);
    controls.append(station.wrap, label.wrap, config.wrap, model.wrap, horizon.wrap, split.wrap);
    const output = node('div'); const seriesHost = node('div'); let requested = 0;
    const initial = audit.items.find(r => r.target_type === label.element.value && r.feature_config === config.element.value && r.model_name === model.element.value && r.variant === split.element.value && r.test_n > 0);
    if (initial) station.element.value = initial.station_id;
    host.append(node('h3', 'Tra cứu tổ hợp và các sai số'), controls, output, seriesHost);
    async function draw() {
      if (label.element.value === 'morning' && split.element.value === 'all') split.element.value = 'S1';
      if (label.element.value !== 'morning' && split.element.value !== 'all') split.element.value = 'all';
      const query = { station_id: station.element.value, target_type: label.element.value, config: config.element.value,
        model: model.element.value, h: horizon.element.value, variant: split.element.value };
      const rows = audit.items.filter(r => r.station_id === query.station_id && r.target_type === query.target_type && r.feature_config === query.config
        && r.model_name === query.model && String(r.horizon) === query.h && r.variant === split.element.value);
      output.replaceChildren(rows.length ? table(['Train trạm / toàn mô hình', 'Validation', 'Test', 'MAE / RMSE / bias (g/L)',
        'Persistence: MAE / mẫu ghép', 'Cải thiện trên mẫu ghép', 'Bỏ sót / báo giả ≥4 g/L', 'Kiểm định', 'Điều kiện biển', 'Khoảng 95% chênh MAE'],
        rows.map(r => [`${r.station_train_n} / ${r.global_train_n}`, 'Không có tập riêng', r.test_n,
          `${format(r.mae)} / ${format(r.rmse)} / ${format(r.bias)}`, `${format(r.persistence_mae)} / ${r.persistence_paired_n}`,
          r.improvement_pct == null ? '—' : `${format(r.improvement_pct)}%`, `${r.misses} / ${r.false_alarms}`,
          VERDICT_TEXT[r.verdict] || r.verdict, `${r.sea_condition || 'không có'}${r.regional_proxy ? ' · đại diện vùng' : ''}`,
          `${format(r.ci_mae_difference_low)} đến ${format(r.ci_mae_difference_high)}`])) : node('p', 'Không có tổ hợp này trong phép thử đang chọn.', 'subtle'));
      const mine = ++requested;
      seriesHost.replaceChildren();
      if (!rows.length) return;
      try {
        const data = await load(`/station-research/forecast/series?${new URLSearchParams(query)}`);
        if (mine !== requested) return;
        if (data.withheld) { seriesHost.replaceChildren(node('p', data.reason, 'notice')); return; }
        const points = data.access === 'INTERNAL' ? data.points.map(p => p.slice(1)) : data.points;
        if (!points.length) { seriesHost.replaceChildren(node('p', 'Không có mẫu kiểm định từng ngày cho tổ hợp này.', 'subtle')); return; }
        const errors = [...points].sort((a, b) => Math.abs(b[2] - b[1]) - Math.abs(a[2] - a[1])).slice(0, 12);
        seriesHost.replaceChildren(sonChart(points, 'g/L'), node('p', 'Đen: quan trắc · Xanh: dự báo hồi cứu. Khoảng trống không phải dự báo tương lai.', 'subtle'),
          table(['Ngày đích', 'Quan trắc', 'Dự báo', 'Sai số tuyệt đối', 'Loại sai'], errors.map(p => [p[0], format(p[1]), format(p[2]), format(Math.abs(p[2] - p[1])),
            p[1] >= 4 && p[2] < 4 ? 'Bỏ sót ≥4' : p[1] < 4 && p[2] >= 4 ? 'Báo giả ≥4' : 'Sai số định lượng'])));
      } catch (error) { if (mine === requested) seriesHost.replaceChildren(node('p', error.message, 'notice error')); }
    }
    draw();
  } catch (error) { failure(host, error); }
}
