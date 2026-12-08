// Read-only public views of the research results. Every number comes from the API; the server decides what a visitor may see.
import { node } from '../shared/ui.js';
import { workspaceAPI } from '../shared/workspace-api.js';
import { forecastChart } from './forecast-chart.js';
import { CONFIG_INFO, GROUP_TONE, MODEL_LABEL, configStatus, horizonLabel, improvementOver, improvementTone, missingByConfigBadges, verdictTone } from './forecast-view-model.js';

export const LABEL_TEXT = { h07: 'Độ mặn 07 giờ', peak2: 'Cực đại hai đỉnh triều', morning: 'Cực đại tính đến sáng' };
export const GROUP_TEXT = { A: 'A · có dự báo từ lịch sử tại trạm', B: 'B · dự báo chuyển giao hoặc thiếu lịch sử', C: 'C · chỉ ước lượng bằng nội suy giữa neo', D: 'D · chưa đủ dữ liệu' };
export const VERDICT_TEXT = { PASS: 'đạt tiêu chí', EXPERIMENTAL: 'thử nghiệm', WORSE: 'kém mức chuẩn cơ sở', TOO_FEW: 'quá ít mẫu', NO_TEST: 'chưa kiểm được' };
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
  if (!dates.length) return horizons.length ? horizons.map(horizonLabel).join(', ') : '—';
  if (dates.length === 1) {
    return horizons.length === 1 ? `${horizonLabel(horizons[0])} (${dates[0]})` : dates[0];
  }
  const prefix = horizons.length ? `${horizons.map(horizonLabel).join(', ')} · ` : '';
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

const badge = (text, tone = 'muted', title) => { const b = node('span', text, `fc-badge fc-${tone}`); if (title) b.title = title; return b; };
const pctText = v => (v === null || v === undefined || !Number.isFinite(v) ? '—' : `${v > 0 ? '+' : ''}${format(v)}%`);

function sonChart(points, unit) {
  return forecastChart(document, points, { unit }) || node('p', 'Không có chuỗi để vẽ.', 'subtle');
}

function sonDocPanel(forecast) {
  const panel = node('section', undefined, 'panel');
  panel.append(node('h3', 'Sơn Đốc: quan trắc và dự báo chuyển giao (hồi cứu 2010–2012)'));
  const output = node('div');
  const config = select('Biến đầu vào', [['G5', 'Có lịch sử tại trạm'], ['G8', 'Không dùng lịch sử tại trạm']], draw);
  const model = select('Mô hình', [['RF', 'Random Forest'], ['MLP', 'MLP']], draw);
  const horizon = select('Kỳ dự báo', [['1', horizonLabel(1)], ['3', horizonLabel(3)], ['7', horizonLabel(7)]], draw);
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
        node('p', `${data.points.length} ngày · MAE mô hình ${format(mae(2))} g/L, mức chuẩn cơ sở (giữ giá trị cuối) ${format(mae(3))} g/L.`, 'subtle'),
        node('p', data.note, 'subtle'));
    } catch (error) { if (mine === asked) output.replaceChildren(node('p', error.message, 'notice error')); }
  }
  if (forecast.public_series_index?.length) draw(); else output.append(node('p', 'Chưa có chuỗi công khai trong gói kết quả.', 'subtle'));
  return panel;
}

function groupBadges() {
  const row = node('div', undefined, 'fc-legend');
  for (const [key, text] of Object.entries(GROUP_TEXT)) row.append(badge(text, GROUP_TONE[key]));
  return row;
}

function configCards(forecast, future) {
  const cards = node('div', undefined, 'fc-cards');
  const coverage = new Map(forecast.coverage.filter(r => r.target_type === 'h07' && r.h === 1).map(r => [r.config, r]));
  for (const [config, info] of Object.entries(CONFIG_INFO)) {
    const status = configStatus(config, future.records);
    const servable = coverage.get(config)?.stations_servable;
    const card = node('article', undefined, `fc-card fc-card-${status.tone}`);
    card.append(node('h4', info.title), node('p', info.detail, 'fc-card-detail'),
      node('p', servable === undefined ? '—' : `${count(servable)} trạm`, 'fc-card-count'),
      badge(status.label, status.tone), ...(status.reason ? [node('p', status.reason, 'fc-card-reason')] : []));
    cards.append(card);
  }
  return cards;
}

function missingCell(missingByConfig) {
  const cell = node('td');
  const groups = missingByConfigBadges(missingByConfig);
  if (!groups.length) { cell.append('—'); return cell; }
  for (const group of groups) {
    const line = node('div', undefined, 'fc-missing-line');
    line.append(node('strong', group.configs.join(', ')), ...(group.badges.length ? group.badges.map(b => badge(b.label, b.tone)) : [badge('Đủ biến', 'ok')]));
    if (group.codes.length) { const raw = node('details', undefined, 'fc-raw'); raw.append(node('summary', 'Xem chi tiết mã biến'), node('code', group.codes.join(', '))); line.append(raw); }
    cell.append(line);
  }
  return cell;
}

function pooledTable(rows) {
  const base = new Map(rows.filter(r => r.model === 'persistence').map(r => [`${r.target_type}|${r.h}`, r.mae]));
  return table(['Cấu hình', 'Mô hình', 'Trạm', 'Mẫu', 'MAE (g/L)', 'RMSE', 'Sai lệch', 'Cải thiện so với mức chuẩn cơ sở (Persistence)', 'Bỏ sót ≥4 g/L', 'Báo giả ≥4 g/L'],
    rows.map(r => {
      const isBase = r.model === 'persistence';
      const gain = isBase ? null : improvementOver(r.mae, base.get(`${r.target_type}|${r.h}`));
      const cell = node('td'); if (isBase) cell.append(badge('Mức chuẩn', 'muted')); else cell.append(badge(pctText(gain), improvementTone(gain)));
      return [isBase ? 'Mức chuẩn cơ sở' : r.config, MODEL_LABEL[r.model] || r.model, count(r.stations), count(r.n), format(r.mae), format(r.rmse), format(r.bias), cell, count(r.misses), count(r.false_alarms)];
    }));
}

export async function renderResearchForecast(host) {
  if (!host || host.dataset.ready) return;
  host.dataset.ready = '1';
  host.replaceChildren(node('p', 'Đang đọc kết quả dự báo nghiên cứu…', 'subtle'));
  try {
    const [, forecast] = await summaryOnce('forecast');
    if (forecast.error) throw forecast.error;
    const [audit, future] = await Promise.all([load('/station-research/forecast/quality'), load('/station-research/forecast/future')]);
    const c = forecast.counts, a = audit.counts;

    // ---- KPI row + sub-navigation + collapsible method note
    const kpis = stats([[a.trained_on_own_rows, 'trạm góp mẫu huấn luyện'], [a.tested, 'trạm có mẫu kiểm tra'], [a.at_least_one_passing_cell, 'trạm có tổ hợp M1–M5 đạt tiêu chí'],
      [a.forecast_with_coordinates, 'trạm hồi cứu có vị trí'], [a.forecast_without_coordinates, 'trạm hồi cứu chưa có tọa độ']]);
    const note = node('details', undefined, 'fc-note');
    note.append(node('summary', 'ⓘ Ghi chú phương pháp kiểm định & Quy ước dữ liệu'),
      node('p', 'Một tổ hợp đạt tiêu chí hồi cứu không xác nhận mọi mô hình và mọi tầm dự báo của trạm. Tập validation riêng không áp dụng vì protocol cố định siêu tham số.', 'subtle'),
      node('p', `M1–M5 trên phép thử chính: ${a.trained_main_splits} trạm góp mẫu huấn luyện, ${a.tested_main_splits} trạm có mẫu kiểm. Tính cả Morning Max khác mùa: ${a.tested_m1_m5_all_splits} trạm có mẫu kiểm. Tổng số có thêm các phép thử G và chuyển giao Sơn Đốc; không cộng trùng trạm.`, 'subtle'),
      node('p', 'Khoảng 95% thể hiện chênh lệch MAE hồi cứu với mức chuẩn cơ sở (Persistence = giữ giá trị cuối). Chưa có khoảng dự báo được hiệu chuẩn cho giá trị tương lai.', 'subtle'),
      node('p', 'Ngày trên biểu đồ là ngày đích (ngày phát + kỳ dự báo). Dự báo D + 1 thường chạy sau thực đo khoảng một ngày vì dựa nhiều vào số đo cuối.', 'subtle'));

    // ---- section 1: data status and release
    const s1 = node('section', undefined, 'panel fc-section'); s1.id = 'fcSectionStatus';
    s1.append(node('h3', 'Cấu hình nào chạy được tại ngày phát'), node('p', 'Nhãn: độ mặn 07 giờ. Số trạm là số trạm phục vụ được về mặt cấu hình.', 'subtle'), configCards(forecast, future),
      node('p', forecast.nature, 'notice'));
    const futureBox = node('section', undefined, 'forecast-delivery-status');
    futureBox.append(node('h3', 'Dự báo tương lai thực sự'),
      node('p', future.counts.issued ? `${future.counts.issued} dự báo nghiên cứu đã tạo.` : 'Chưa phát hành dự báo tương lai: đầu vào hiện tại chưa đủ điều kiện.', 'notice'),
      node('p', future.issue_time ? `Lần kiểm tra: ${new Date(future.issue_time).toLocaleString('vi-VN', { timeZone: 'Asia/Ho_Chi_Minh' })} (UTC+7). ${future.counts.stations_issuable} trạm đủ dữ liệu.` : future.message, 'subtle'));
    const grouped = summarizeMissingByStation(future.records || []);
    const blocked = node('details'); blocked.append(node('summary', `Trạm đang thiếu nguồn dữ liệu nào (${grouped.length} dòng)`));
    const names = new Map(audit.stations.map(s => [s.station_id, s.name]));
    blocked.append(table(['Trạm', 'Loại nhãn', 'Kỳ / Ngày đích', 'Tuổi số đo (ngày)', 'Trạng thái', 'Còn thiếu'], grouped.map(r => [
      names.get(r.station_id) || r.station_id, LABEL_TEXT[r.target_type], formatMergedTargets(r.horizons, r.dates), r.data_age ?? '—',
      r.forecast_status === 'ISSUED_RESEARCH' ? 'Đã phát hành nghiên cứu' : 'Chưa đủ đầu vào', missingCell(r.missing_by_config)])));
    futureBox.append(blocked);
    s1.append(futureBox);
    for (const station of audit.not_forecast) s1.append(node('p', `Có nhãn ngày nhưng chưa phục vụ được: ${station.name} (${station.station_id}). Không có cặp lịch sử đủ điều kiện; thiếu điều kiện biển phù hợp cho M5.`, 'notice'));

    // ---- section 2: comparison and validation
    const s2 = node('section', undefined, 'panel fc-section'); s2.id = 'fcSectionCompare'; s2.hidden = true;
    const pooled = node('div');
    const lookup = node('div');
    s2.append(pooled, lookup);
    const pooledLabel = select('Loại nhãn', Object.entries(LABEL_TEXT), () => drawPooled());
    const pooledHorizon = select('Kỳ dự báo', [['1', horizonLabel(1)], ['3', horizonLabel(3)], ['7', horizonLabel(7)]], () => drawPooled());
    const pooledControls = node('div', undefined, 'forecast-controls'); pooledControls.append(pooledLabel.wrap, pooledHorizon.wrap);
    const pooledBody = node('div');
    function drawPooled() {
      const kind = pooledLabel.element.value, h = pooledHorizon.element.value;
      const rows = forecast.pooled_common.filter(r => r.target_type === kind && r.variant === 'all' && String(r.h) === h);
      const reaches = forecast.reaches.filter(r => r.target_type === kind && r.anchors > 1);
      pooledBody.replaceChildren(
        rows.length ? pooledTable(rows) : node('p', 'Nhãn này chấm theo cách tách riêng; xem bảng trạm.', 'subtle'),
        node('p', 'Trung bình đều theo trạm. Xanh: tốt hơn mức chuẩn cơ sở; đỏ: kém hơn.', 'subtle'),
        node('p', reaches.length ? `Đoạn sông giữa các neo dự báo: ${reaches.map(r => `${r.river_system} km ${format(r.from_km, 1)}–${format(r.to_km, 1)} (${format(r.length_km, 1)} km, ${r.anchors} neo)`).join('; ')}.` : 'Chưa có đoạn sông nào có hai neo dự báo cho nhãn này.', 'subtle'));
    }
    pooled.append(node('h3', 'So cấu hình trên cùng tập mẫu'), pooledControls, pooledBody);
    drawPooled();

    const controls = node('div', undefined, 'forecast-controls');
    const station = select('Trạm', audit.stations.filter(s => s.has_daily_label).map(s => [s.station_id, `${s.name}${s.coordinate ? '' : ' · chưa có tọa độ'}`]), draw);
    const label = select('Loại nhãn', Object.entries(LABEL_TEXT), draw);
    const config = select('Cấu hình', Object.entries(CONFIG_INFO).map(([k, i]) => [k, i.title]), draw);
    const model = select('Mô hình', [['RF', 'Random Forest'], ['MLP', 'MLP']], draw);
    const horizon = select('Kỳ dự báo', [['1', horizonLabel(1)], ['3', horizonLabel(3)], ['7', horizonLabel(7)]], draw);
    const split = select('Phép thử', [['all', 'Temporal (h07, peak2)'], ['S1', 'Morning Max · trong mùa'], ['S2', 'Morning Max · khác mùa']], draw);
    controls.append(station.wrap, label.wrap, config.wrap, model.wrap, horizon.wrap, split.wrap);
    const output = node('div'); const seriesHost = node('div'); let requested = 0;
    const initial = audit.items.find(r => r.target_type === label.element.value && r.feature_config === config.element.value && r.model_name === model.element.value && r.variant === split.element.value && r.test_n > 0);
    if (initial) station.element.value = initial.station_id;
    lookup.append(node('h3', 'Tra cứu tổ hợp và các sai số'), controls, output, seriesHost);
    async function draw() {
      if (label.element.value === 'morning' && split.element.value === 'all') split.element.value = 'S1';
      if (label.element.value !== 'morning' && split.element.value !== 'all') split.element.value = 'all';
      const query = { station_id: station.element.value, target_type: label.element.value, config: config.element.value,
        model: model.element.value, h: horizon.element.value, variant: split.element.value };
      const rows = audit.items.filter(r => r.station_id === query.station_id && r.target_type === query.target_type && r.feature_config === query.config
        && r.model_name === query.model && String(r.horizon) === query.h && r.variant === split.element.value);
      output.replaceChildren(rows.length ? table(['Train trạm / toàn mô hình', 'Validation', 'Test', 'MAE / RMSE / bias (g/L)',
        'Mức chuẩn cơ sở (Persistence): MAE / mẫu ghép', 'Cải thiện trên mẫu ghép', 'Bỏ sót / báo giả ≥4 g/L', 'Kiểm định', 'Điều kiện biển', 'Khoảng 95% chênh MAE'],
        rows.map(r => {
          const gain = node('td'); gain.append(badge(r.improvement_pct == null ? '—' : pctText(r.improvement_pct), improvementTone(r.improvement_pct)));
          const verdict = node('td'); verdict.append(badge(VERDICT_TEXT[r.verdict] || r.verdict, verdictTone(r.verdict)));
          return [`${r.station_train_n} / ${r.global_train_n}`, 'Không có tập riêng', r.test_n,
            `${format(r.mae)} / ${format(r.rmse)} / ${format(r.bias)}`, `${format(r.persistence_mae)} / ${r.persistence_paired_n}`,
            gain, `${r.misses} / ${r.false_alarms}`, verdict, `${r.sea_condition || 'không có'}${r.regional_proxy ? ' · đại diện vùng' : ''}`,
            `${format(r.ci_mae_difference_low)} đến ${format(r.ci_mae_difference_high)}`];
        })) : node('p', 'Không có tổ hợp này trong phép thử đang chọn.', 'subtle'));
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
        seriesHost.replaceChildren(sonChart(points, 'g/L'), node('p', 'Ngày trên trục là ngày đích. Khoảng xám là ngày không có số đo quan trắc, không phải dự báo tương lai.', 'subtle'),
          table(['Ngày đích', 'Quan trắc', 'Dự báo', 'Sai số tuyệt đối', 'Loại sai'], errors.map(p => {
            const miss = p[1] >= 4 && p[2] < 4, fake = p[1] < 4 && p[2] >= 4;
            const cell = node('td'); cell.append(badge(miss ? 'Bỏ sót ≥4' : fake ? 'Báo giả ≥4' : 'Sai số định lượng', miss ? 'bad' : fake ? 'warn' : 'muted'));
            return [p[0], format(p[1]), format(p[2]), format(Math.abs(p[2] - p[1])), cell];
          })));
      } catch (error) { if (mine === requested) seriesHost.replaceChildren(node('p', error.message, 'notice error')); }
    }
    draw();

    // ---- section 3: catalogue and transfer
    const s3 = node('section', undefined, 'panel fc-section'); s3.id = 'fcSectionCatalogue'; s3.hidden = true;
    const detail = node('div');
    const holder = node('div');
    const branches = [...new Set(forecast.stations.map(s => s.branch || '(chưa rõ)'))].sort();
    const dLabel = select('Loại nhãn', Object.entries(LABEL_TEXT), drawCatalogue);
    const dGroup = select('Nhóm', [['', 'Tất cả'], ...['A', 'B', 'C', 'D'].map(g => [g, g])], drawCatalogue);
    const dBranch = select('Nhánh', [['', 'Tất cả'], ...branches.map(b => [b, b])], drawCatalogue);
    const dHorizon = select('Kỳ dự báo', [['1', horizonLabel(1)], ['3', horizonLabel(3)], ['7', horizonLabel(7)]], drawCatalogue);
    const search = node('input'); search.type = 'search'; search.placeholder = 'Tên trạm…'; search.setAttribute('aria-label', 'Tìm trạm'); search.addEventListener('input', drawCatalogue);
    const dControls = node('div', undefined, 'forecast-controls'); dControls.append(dLabel.wrap, dGroup.wrap, dBranch.wrap, dHorizon.wrap, search);
    detail.append(node('h3', 'Từng trạm: khả năng dự báo và sai số (g/L)'), stats([[c.catalogue, 'trạm trong danh mục'], [c.with_daily_label, 'trạm có nhãn ngày'], [c.groups.A, 'nhóm A'], [c.groups.B, 'nhóm B'],
      [c.groups.C, 'nhóm C'], [c.groups.D, 'nhóm D'], [c.without_latest_observation, 'trạm có độ phủ M5 trong hồi cứu'], [c.future_forecasts_issued, 'dự báo tương lai đã phát hành']]),
    groupBadges(), dControls, holder);
    function drawCatalogue() {
      const kind = dLabel.element.value, h = dHorizon.element.value;
      const list = filterStations(forecast.stations, { group: dGroup.element.value, branch: dBranch.element.value, text: search.value });
      holder.replaceChildren(node('p', `${list.length}/${forecast.stations.length} trạm`, 'subtle'), table(['Trạm', 'Nhánh', 'Nhóm', `Cấu hình (${LABEL_TEXT[kind]})`, `MAE ${horizonLabel(h)}`, 'Nội suy từ dự báo hai trạm kề'],
        list.map(s => {
          const v = s.labels[kind];
          const cell = v?.results?.[h];
          const interpolated = cell?.interpolation?.RF_interp;
          const groupCell = node('td'); groupCell.append(badge(v ? v.group : s.group, GROUP_TONE[v ? v.group : s.group]));
          return [s.name, s.branch || '—', groupCell,
            v ? `${Object.entries(v.rows_by_config).filter(([, r]) => r[h] > 0).map(([k]) => k).join(', ')}${v.proxy_tide ? ' · triều đại diện' : ''}` : 'không có nhãn loại này',
            v ? resultLine(cell) : '—', interpolated ? `RF ${format(interpolated.mae)} (n=${interpolated.n})` : (s.interpolatable_labels.includes(kind) ? 'nằm giữa hai neo' : '—')];
        })));
    }
    drawCatalogue();
    s3.append(detail, sonDocPanel(forecast));

    // ---- sub-navigation
    const tabs = [['Trạng thái dữ liệu & Khả năng phát hành', s1], ['So sánh & Kiểm định mô hình', s2], [`Danh mục ${c.catalogue} trạm & Thử nghiệm chuyển giao`, s3]];
    const nav = node('div', undefined, 'fc-subnav'); nav.setAttribute('role', 'tablist'); nav.setAttribute('aria-label', 'Khu vực của trang dự báo đa trạm');
    const buttons = tabs.map(([text, section], i) => {
      const b = node('button', text); b.type = 'button'; b.setAttribute('role', 'tab');
      b.addEventListener('click', () => { tabs.forEach(([, s], j) => { s.hidden = j !== i; buttons[j].setAttribute('aria-selected', String(j === i)); }); });
      return b;
    });
    buttons.forEach((b, i) => b.setAttribute('aria-selected', String(i === 0)));
    nav.append(...buttons);
    host.replaceChildren(kpis, nav, note, s1, s2, s3);
  } catch (error) { failure(host, error); }
}

export async function renderForecastDelivery(host) {
  host.replaceChildren(node('p', 'Trang này đã gộp vào tab Đa trạm (nghiên cứu).', 'subtle'));
}
