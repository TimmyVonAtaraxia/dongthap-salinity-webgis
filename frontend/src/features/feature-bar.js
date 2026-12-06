// Feature-first controls for the observation map: pick a quantity, a value basis and three layers.
// Everything technical moves into one drawer that is closed by default; the existing controls are moved, not rebuilt.
import { node } from '../shared/ui.js';
import { workspaceAPI } from '../shared/workspace-api.js';
import { createRequestGate } from '../api.js';
import { interpolationReading, quantityLabel, quantityUnit } from './map-reading.js';

export const FEATURE_GROUPS = [
  ['Chất lượng nước', [['salinity', 'Độ mặn'], ['ec', 'EC']]],
  ['Thủy văn', [['tide', 'Thủy triều'], ['water_level', 'Mực nước'], ['discharge', 'Lưu lượng']]],
  ['Khí tượng', [['wind', 'Gió'], ['pressure', 'Khí áp'], ['rain', 'Mưa'], ['temperature', 'Nhiệt độ']]],
  ['Bổ trợ', [['gates', 'Công trình'], ['network', 'Sông & đáy']]],
];
const DRIVER_FEATURES = new Set(['tide', 'water_level', 'discharge', 'wind', 'pressure', 'rain', 'temperature']);
const vi = (value, digits = 2) => Number(value).toLocaleString('vi-VN', { maximumFractionDigits: digits });
const option = (value, label) => { const element = node('option', label); element.value = value; return element; };

/** Day used by the driver panel: the day on the map, or the middle of the month being viewed. Pure. */
export function panelDate(frame) {
  if (frame?.observation_date) return frame.observation_date;
  return frame?.year_month ? `${frame.year_month}-15` : null;
}

export function driverRows(data) {
  return (data.items || []).map(item => ({
    text: `${item.label}${item.point ? ` · ${item.point}` : ''}`,
    value: item.value == null ? '—' : `${vi(item.value)} ${item.unit ?? data.unit}`,
    series: (item.series || []).filter(([, value]) => Number.isFinite(value)),
  }));
}

function spark(doc, series, day) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = doc.createElementNS(ns, 'svg');
  svg.setAttribute('viewBox', '0 0 200 40'); svg.setAttribute('class', 'feature-spark'); svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', `31 ngày quanh ${day}`);
  const values = series.map(([, v]) => v), low = Math.min(...values), high = Math.max(...values);
  const start = Date.parse(`${day}T00:00:00Z`) - 15 * 86_400_000;
  const at = ([stamp, v]) => [(Date.parse(`${stamp}T00:00:00Z`) - start) / (30 * 86_400_000) * 196 + 2, 36 - (high === low ? 0.5 : (v - low) / (high - low)) * 32];
  const line = doc.createElementNS(ns, 'polyline');
  line.setAttribute('fill', 'none'); line.setAttribute('stroke', 'currentColor');
  line.setAttribute('points', series.map(p => at(p).map(n => n.toFixed(1)).join(',')).join(' '));
  const marker = doc.createElementNS(ns, 'line');
  for (const [key, value] of [['x1', 100], ['x2', 100], ['y1', 2], ['y2', 38], ['stroke', 'currentColor'], ['stroke-dasharray', '2 3']]) marker.setAttribute(key, value);
  svg.append(marker, line);
  return svg;
}

export function createFeatureBar(doc, { setLayer, onGatesVisible }) {
  const scene = doc.querySelector('.map-scene'), timeline = doc.getElementById('simulationTimeline');
  if (!scene || !timeline) return null;
  const bar = node('div', undefined, 'feature-bar'); bar.setAttribute('role', 'toolbar'); bar.setAttribute('aria-label', 'Đại lượng và lớp bản đồ');
  const chips = node('div', undefined, 'feature-chips');
  const extraChips = node('div', undefined, 'feature-chips');
  const panel = node('aside', undefined, 'feature-panel'); panel.hidden = true; panel.setAttribute('aria-live', 'polite');
  const drawer = node('aside', undefined, 'feature-drawer'); drawer.id = 'featureDrawer'; drawer.hidden = true;
  drawer.setAttribute('aria-label', 'Tùy chọn nâng cao');
  const requests = createRequestGate();
  let active = 'salinity', frame = null, legendExpanded = false;

  const buttons = new Map();
  for (const [group, items] of FEATURE_GROUPS) {
    const box = node('div', undefined, 'feature-group'); box.setAttribute('role', 'group'); box.setAttribute('aria-label', group);
    for (const [key, label] of items) {
      const button = node('button', label); button.type = 'button'; button.dataset.feature = key;
      button.setAttribute('aria-pressed', String(key === active));
      button.addEventListener('click', () => select(key));
      buttons.set(key, button); box.append(button);
    }
    (group === 'Chất lượng nước' ? chips : extraChips).append(box);
  }

  const basis = node('select'); basis.id = 'mapBasis'; basis.setAttribute('aria-label', 'Giá trị hiển thị theo ngày');
  basis.append(
    option('delivery', 'Dự báo / Mô hình AI'),
    option('observed', 'Số đo thực tế'),
    option('combined', 'Nghiên cứu cũ (đối chiếu)'),
    option('model', 'Nghiên cứu cũ (mô hình)'),
  );
  const title = node('strong', 'Độ mặn quy đổi · g/L'); title.id = 'mapReadingTitle';
  const barToggle = node('button', 'Thu gọn', 'feature-bar-toggle');
  barToggle.id = 'featureBarToggle'; barToggle.type = 'button'; barToggle.setAttribute('aria-expanded', 'true');
  const barHead = node('div', undefined, 'feature-bar-head');
  barHead.append(title, barToggle);
  const barBody = node('div', undefined, 'feature-bar-body');

  const modeLabel = node('label', 'Loại giá trị'); modeLabel.append(basis);
  const stationSelect = node('select'); stationSelect.id = 'mapStationPicker'; stationSelect.setAttribute('aria-label', 'Tìm trạm để đọc giá trị');
  stationSelect.append(option('', 'Chọn trạm trên bản đồ hoặc tại đây'));
  stationSelect.addEventListener('change', () => window.dispatchEvent(new CustomEvent('workspace:read-station', { detail: { station_id: stationSelect.value } })));
  const stationLabel = node('label', 'Tìm trạm'); stationLabel.append(stationSelect);

  const toggles = node('div', undefined, 'feature-toggles');
  for (const [key, label] of [['stations', 'Trạm'], ['interpolation', 'Nội suy'], ['meteo', 'Khí tượng'], ['wind', 'Gió']]) {
    const input = node('input'); input.type = 'checkbox'; input.checked = true; input.dataset.toggle = key;
    input.addEventListener('change', () => setLayer(key, input.checked));
    const wrap = node('label'); wrap.append(input, doc.createTextNode(` ${label}`)); toggles.append(wrap);
  }

  const gatesToggle = node('input'); gatesToggle.type = 'checkbox'; gatesToggle.checked = false; gatesToggle.dataset.toggle = 'gates';
  setLayer('gates', false);
  gatesToggle.addEventListener('change', () => { setLayer('gates', gatesToggle.checked); onGatesVisible(gatesToggle.checked); });
  const gatesWrap = node('label'); gatesWrap.append(gatesToggle, doc.createTextNode(' Hiện lớp công trình thủy lợi'));

  const more = node('button', 'Nâng cao'); more.type = 'button'; more.setAttribute('aria-expanded', 'false'); more.setAttribute('aria-controls', 'featureDrawer');
  more.addEventListener('click', () => { drawer.hidden = !drawer.hidden; more.setAttribute('aria-expanded', String(!drawer.hidden)); });
  const closeDrawer = node('button', 'Đóng nâng cao', 'feature-drawer-close'); closeDrawer.type = 'button';
  closeDrawer.addEventListener('click', () => { drawer.hidden = true; more.setAttribute('aria-expanded', 'false'); more.focus(); });
  drawer.append(closeDrawer);

  barToggle.addEventListener('click', () => {
    const collapsed = !barBody.hidden;
    barBody.hidden = collapsed;
    bar.classList.toggle('is-collapsed', collapsed);
    barToggle.setAttribute('aria-expanded', String(!collapsed));
    barToggle.textContent = collapsed ? 'Mở' : 'Thu gọn';
    if (collapsed) { drawer.hidden = true; more.setAttribute('aria-expanded', 'false'); }
  });

  const contribute = node('a', 'Gửi thông tin công trình', 'feature-contribute'); contribute.href = '#gates';
  contribute.addEventListener('click', () => window.dispatchEvent(new CustomEvent('workspace:gate-submit', { detail: {} })));
  const legend = node('p', '', 'map-reading-legend'); legend.id = 'mapInterpolationReading'; legend.setAttribute('role', 'status');
  legend.addEventListener('click', () => { legendExpanded = !legendExpanded; legend.classList.toggle('is-expanded', legendExpanded); syncReading(); });
  const scale = node('div', undefined, 'map-ec-scale');
  const scaleTitle = node('small', 'Đường sông: Độ mặn (g/L)');
  const scaleTicks = node('span', '0 · 1 · 4 · 6 · ≥8', 'map-ec-gradient');
  scale.append(scaleTitle, scaleTicks, node('small', '● Trạm: xanh / vàng / đỏ theo ngưỡng cảnh báo'));
  const findGate = node('button', 'Tìm cống / công trình'); findGate.type = 'button';
  findGate.addEventListener('click', () => window.dispatchEvent(new CustomEvent('workspace:gate-panel')));
  barBody.append(chips, modeLabel, stationLabel, toggles, more);
  bar.append(barHead, barBody);
  scene.append(legend, scale);

  const section = (title, ...items) => { const box = node('section'); box.append(node('h4', title), ...items.filter(Boolean)); return box; };
  const family = node('select'); family.id = 'mapModelFamily'; family.setAttribute('aria-label', 'Họ mô hình'); family.append(option('RF', 'Random Forest'), option('MLP', 'MLP'));
  const config = node('select'); config.id = 'mapModelConfig'; config.setAttribute('aria-label', 'Cấu hình đặc trưng');
  config.append(option('M1', 'M1 · lịch sử + mùa'), option('M2', 'M2 · thêm triều, thượng nguồn'), option('M3', 'M3 · thêm khí tượng'), option('M5', 'M5 · không dùng số đo tại trạm (bỏ sót đỉnh rất nhiều)'));
  const horizon = node('select'); horizon.id = 'mapModelH'; horizon.setAttribute('aria-label', 'Khoảng dự báo');
  horizon.append(option('1', 'D+1'), option('3', 'D+3'), option('7', 'D+7'));
  const wrap = (label, element) => { const item = node('label', label); item.append(element); return item; };
  const anchorSection = section('Chế độ thời gian');
  // The day controls are created by the timeline, possibly after this bar: adopt them as soon as they exist.
  function adopt() {
    // the station and anchor counter stays on the map, not inside the drawer
    const counter = doc.getElementById('mapCatalogCount');
    if (counter && counter.parentElement !== drawer) { counter.classList.remove('map-counter'); drawer.append(counter); }
    for (const id of ['simulationModeMonth', 'simulationModeDay', 'simulationAnchorPolicyControl', 'simulationMethodControl', 'simulationSubsetControl']) {
      const element = doc.getElementById(id);
      if (element && element.parentElement !== anchorSection) anchorSection.append(element);
    }
  }
  const familySection = section('Mô hình đã huấn luyện', wrap('Họ', family));
  const modelSection = section('Tùy chọn mô hình hồi cứu cũ', wrap('Cấu hình', config), wrap('Khoảng', horizon));
  const trainingNote = node('p', 'Đang đọc kết quả huấn luyện và thử nghiệm.');
  const futureSection = section('Dự báo trực tiếp từ mô hình mới', trainingNote);
  drawer.append(
    familySection, modelSection, futureSection,
    section('Đại lượng khác', extraChips),
    section('Công trình thủy lợi', gatesWrap, findGate, contribute),
    anchorSection,
    section('Ngưỡng, đơn vị, hiệu ứng', scene.querySelector('.simulation-hud')),
    section('Kênh và danh mục nghiên cứu', scene.querySelector('.map-waterway-picker'), doc.getElementById('researchCatalogToggle')),
  );
  const ecDots = node('input'); ecDots.type = 'checkbox'; ecDots.addEventListener('change', () => setLayer('ecGates', ecDots.checked));
  const ecDotsLabel = node('label'); ecDotsLabel.append(ecDots, doc.createTextNode(' Màu mức EC tại cống (kịch bản tháng)'));
  drawer.lastElementChild.append(ecDotsLabel);
  scene.append(bar, drawer, panel);

  for (const control of [basis, family, config, horizon]) {
    control.addEventListener('change', () => { syncReading(); timeline.dispatchEvent(new CustomEvent('timeline:settings')); });
  }
  toggles.addEventListener('change', syncReading);
  function syncReading() {
    const water = active === 'ec' || active === 'salinity', unit = active === 'salinity' ? 'salinity' : 'ec';
    modelSection.hidden = !water || !['model', 'combined'].includes(basis.value);
    familySection.hidden = !water || basis.value === 'observed';
    futureSection.hidden = !water || basis.value !== 'delivery';
    trainingNote.textContent = frame?.training?.status === 'TRAINED_AND_EVALUATED'
      ? `${frame.model.family} đã huấn luyện mới; ${frame.training.artifact?.fit_rows || 0} mẫu đặc trưng (gồm tình huống thiếu lịch sử). Đã đánh giá riêng trên tập kiểm tra theo thời gian. Ngày tương lai dự báo trực tiếp; ngày quá khứ hiển thị kết quả mô hình, không bị số đo ghi đè.`
      : 'Đang chờ gói mô hình huấn luyện mới hoàn tất; không lấy số đo thay cho dự báo.';
    modeLabel.hidden = stationLabel.hidden = !water;
    toggles.hidden = !water;
    const reading = interpolationReading(frame, unit, toggles.querySelector('[data-toggle="interpolation"]').checked);
    legend.hidden = !water;
    scale.hidden = !water;
    legend.textContent = legendExpanded ? `${reading.label}. ${reading.detail}` : reading.label;
    legend.title = reading.detail;
    scaleTitle.textContent = unit === 'salinity' ? 'Đường sông: Độ mặn (g/L)' : 'Đường sông: EC (mS/m)';
    scaleTicks.textContent = unit === 'salinity' ? '0 · 1 · 4 · 6 · ≥8' : '0 · 156 · 625 · 938 · ≥1250';
    title.textContent = water ? `${quantityLabel(unit)} · ${quantityUnit(unit)} · ${basis.options[basis.selectedIndex]?.textContent || ''}` : buttons.get(active)?.textContent;
    const mapTitle = doc.getElementById('mapQuantityHeading'); if (mapTitle) mapTitle.textContent = water ? `${quantityLabel(unit)} tại trạm và dọc sông` : title.textContent;
    const map = doc.getElementById('researchMap'); if (map) map.setAttribute('aria-label', title.textContent);
  }

  async function renderPanel() {
    const day = panelDate(frame);
    if (!DRIVER_FEATURES.has(active) || !day) { panel.hidden = true; return; }
    const request = requests.next();
    panel.hidden = false;
    panel.replaceChildren(node('p', 'Đang đọc…'));
    try {
      const data = await workspaceAPI(`/station-research/map/feature?${new URLSearchParams({ feature: active, date: day })}`, request);
      if (!request.isCurrent()) return;
      const message = { WITHHELD: 'Nguồn chưa cho phép công bố giá trị. Đăng nhập nội bộ để xem.', NO_DATA: 'Không có số liệu cho ngày này.' }[data.status];
      const head = node('div', undefined, 'feature-panel-head');
      const closeBtn = node('button', 'Đóng / về Độ mặn', 'feature-panel-close');
      closeBtn.type = 'button';
      closeBtn.addEventListener('click', () => select('salinity'));
      head.append(node('h4', data.title), closeBtn);
      const sourceBadge = data.meteo_source?.label ? [node('p', `Nguồn dữ liệu: ${data.meteo_source.label}`, 'feature-source-badge')] : [];
      panel.replaceChildren(head, node('p', `Ngày ${day}${frame?.observation_date ? '' : ' (giữa tháng đang xem)'}`),
        ...(message ? [node('p', message)] : driverRows(data).map(row => node('p', `${row.text}: ${row.value}`))),
        ...sourceBadge,
        node('p', data.note, 'research-small'));
    } catch (error) { if (request.isCurrent() && error.name !== 'AbortError') panel.replaceChildren(node('p', `Chưa đọc được: ${error.message}`)); }
  }

  function select(key) {
    if (key === 'network') { location.hash = 'hydro'; return; }
    if (DRIVER_FEATURES.has(key) && active === key) { key = 'salinity'; }
    if (DRIVER_FEATURES.has(key)) {
      drawer.hidden = true; more.setAttribute('aria-expanded', 'false');
      const gp = scene.querySelector('.gate-review-panel'); if (gp) gp.hidden = true;
    }
    active = key;
    window.dispatchEvent(new CustomEvent('workspace:map-quantity', { detail: { key } }));
    for (const [name, button] of buttons) button.setAttribute('aria-pressed', String(name === key));
    if (key === 'ec' || key === 'salinity') {
      const radio = doc.querySelector(`input[name="simulationUnit"][value="${key}"]`);
      if (radio && !radio.checked) { radio.checked = true; radio.dispatchEvent(new Event('change', { bubbles: true })); }
    }
    if (key === 'gates') {
      gatesToggle.checked = true; setLayer('gates', true); onGatesVisible(true);
      window.dispatchEvent(new CustomEvent('workspace:gate-panel'));
    }
    syncReading(); renderPanel();
  }

  window.addEventListener('workspace:simulation-loading', () => { adopt(); frame = null; syncReading(); });
  window.addEventListener('workspace:simulation-frame', event => { adopt(); frame = event.detail; syncReading(); renderPanel(); });
  syncReading();
  queueMicrotask(() => {
    adopt();
    const salRadio = doc.querySelector('input[name="simulationUnit"][value="salinity"]');
    if (salRadio?.checked) salRadio.dispatchEvent(new Event('change', { bubbles: true }));
  });
  return { select, element: bar };
}
