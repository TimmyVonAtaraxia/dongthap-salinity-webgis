import { PRESET_INFO, presetFor } from '../shared/water-advisory.js';
// Feature-first controls for the observation map: pick a quantity, a value basis and three layers.
// Everything technical moves into one drawer that is closed by default; the existing controls are moved, not rebuilt.
import { node } from '../shared/ui.js';
import { interpolationReading, isPresentationStation, quantityLabel, quantityUnit } from './map-reading.js';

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

export function createFeatureBar(doc, { setLayer, onGatesVisible, setStationScope }) {
  const scene = doc.querySelector('.map-scene'), timeline = doc.getElementById('simulationTimeline');
  if (!scene || !timeline) return null;
  const bar = node('div', undefined, 'feature-bar'); bar.setAttribute('role', 'toolbar'); bar.setAttribute('aria-label', 'Đại lượng và lớp bản đồ');
  const chips = node('div', undefined, 'feature-chips');
  const drawer = node('aside', undefined, 'feature-drawer'); drawer.id = 'featureDrawer'; drawer.hidden = true;
  drawer.setAttribute('aria-label', 'Tùy chọn nâng cao');
  let active = 'salinity', frame = null, loading = false, loadError = '', legendExpanded = false;

  const buttons = new Map();
  for (const [group, items] of FEATURE_GROUPS) {
    if (group !== 'Chất lượng nước') continue;
    const box = node('div', undefined, 'feature-group'); box.setAttribute('role', 'group'); box.setAttribute('aria-label', group);
    for (const [key, label] of items) {
      const button = node('button', label); button.type = 'button'; button.dataset.feature = key;
      button.setAttribute('aria-pressed', String(key === active));
      button.addEventListener('click', () => select(key));
      buttons.set(key, button); box.append(button);
    }
    chips.append(box);
  }

  const basis = node('select'); basis.id = 'mapBasis'; basis.setAttribute('aria-label', 'Giá trị hiển thị theo ngày');
  basis.append(
    option('delivery', 'Dự báo'),
    option('observed', 'Số đo thực tế'),
  );
  const title = node('strong', 'Độ mặn · g/L'); title.id = 'mapReadingTitle';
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

  const scopeGroup = node('div', undefined, 'feature-scope');
  scopeGroup.setAttribute('role', 'group');
  scopeGroup.setAttribute('aria-label', 'Phạm vi hiển thị trạm');
  const readyScopeBtn = node('button', 'Trạm đủ dữ liệu');
  readyScopeBtn.type = 'button'; readyScopeBtn.dataset.scope = 'ready'; readyScopeBtn.setAttribute('aria-pressed', 'true');
  const allScopeBtn = node('button', 'Tất cả trạm');
  allScopeBtn.type = 'button'; allScopeBtn.dataset.scope = 'all'; allScopeBtn.setAttribute('aria-pressed', 'false');
  const syncScopeButtons = showAll => {
    readyScopeBtn.setAttribute('aria-pressed', String(!showAll));
    allScopeBtn.setAttribute('aria-pressed', String(Boolean(showAll)));
  };
  readyScopeBtn.addEventListener('click', () => { syncScopeButtons(false); setStationScope?.(false); });
  allScopeBtn.addEventListener('click', () => { syncScopeButtons(true); setStationScope?.(true); });
  scopeGroup.append(readyScopeBtn, allScopeBtn);
  doc.defaultView?.addEventListener?.('workspace:catalog-stations-ready', event => {
    const list = event.detail?.stations || [];
    const readyCount = list.filter(isPresentationStation).length;
    if (list.length) {
      readyScopeBtn.textContent = `Đủ dữ liệu (${readyCount})`;
      allScopeBtn.textContent = `Tất cả (${list.length})`;
    }
  });
  doc.defaultView?.addEventListener?.('workspace:station-scope-changed', event => {
    syncScopeButtons(Boolean(event.detail?.showAll));
  });

  const toggles = node('div', undefined, 'feature-toggles');
  for (const [key, label] of [['interpolation', 'Độ mặn dọc sông'], ['canals', 'Lan truyền mặn kênh'], ['stations', 'Trạm'], ['wind', 'Gió'], ['meteo', 'Thời tiết (nhiệt độ, mưa)'], ['tide', 'Triều ở cửa sông']]) {
    const input = node('input'); input.type = 'checkbox'; input.checked = key === 'interpolation' || key === 'canals' || key === 'stations'; input.dataset.toggle = key;
    if (!input.checked) setLayer(key, false);
    input.addEventListener('change', () => {
      setLayer(key, input.checked);
      if (key === 'canals') window.dispatchEvent(new CustomEvent('workspace:canal-visibility', { detail: { visible: input.checked } }));
    });
    const wrap = node('label'); wrap.append(input, doc.createTextNode(` ${label}`)); toggles.append(wrap);
  }

  const gatesToggle = node('input'); gatesToggle.type = 'checkbox'; gatesToggle.checked = false; gatesToggle.dataset.toggle = 'gates';
  setLayer('gates', false);
  gatesToggle.addEventListener('change', () => { setLayer('gates', gatesToggle.checked); onGatesVisible(gatesToggle.checked); });
  const gatesWrap = node('label'); gatesWrap.append(gatesToggle, doc.createTextNode(' Công trình'));
  toggles.append(gatesWrap);
  toggles.prepend(node('strong', 'Lớp bản đồ'));

  const more = node('button', 'Tùy chọn nâng cao', 'feature-more-btn'); more.type = 'button'; more.setAttribute('aria-expanded', 'false'); more.setAttribute('aria-controls', 'featureDrawer');
  more.addEventListener('click', () => { drawer.hidden = !drawer.hidden; more.setAttribute('aria-expanded', String(!drawer.hidden)); });
  const drawerHead = node('div', undefined, 'feature-drawer-head');
  const closeDrawer = node('button', 'Đóng', 'feature-drawer-close'); closeDrawer.type = 'button';
  closeDrawer.addEventListener('click', () => { drawer.hidden = true; more.setAttribute('aria-expanded', 'false'); more.focus(); });
  drawerHead.append(node('strong', 'Tùy chọn bản đồ'), closeDrawer);
  drawer.append(drawerHead);

  barToggle.addEventListener('click', () => {
    const collapsed = !barBody.hidden;
    barBody.hidden = collapsed;
    bar.classList.toggle('is-collapsed', collapsed);
    barToggle.setAttribute('aria-expanded', String(!collapsed));
    barToggle.textContent = collapsed ? 'Mở' : 'Thu gọn';
    if (collapsed) { drawer.hidden = true; more.setAttribute('aria-expanded', 'false'); }
  });

  const contribute = node('a', 'Gửi thông tin công trình', 'feature-contribute'); contribute.href = '#gates';
  contribute.dataset.visibleForRoles = 'FIELD_STAFF INSPECTOR';
  contribute.hidden = true;
  contribute.addEventListener('click', () => window.dispatchEvent(new CustomEvent('workspace:gate-submit', { detail: {} })));
  const legend = node('p', '', 'map-reading-legend'); legend.id = 'mapInterpolationReading'; legend.setAttribute('role', 'status');
  legend.addEventListener('click', () => { legendExpanded = !legendExpanded; legend.classList.toggle('is-expanded', legendExpanded); syncReading(); });
  const scale = node('div', undefined, 'map-ec-scale');
  const scaleTitle = node('small', 'Độ mặn (g/L)');
  const scaleLevels = ['safe', 'caution', 'risk'].map(level => node('small', '', `scale-level scale-${level}`));
  const scaleNote = node('small', '', 'scale-note');
  scale.append(scaleTitle, ...scaleLevels, scaleNote);
  const thresholdGroup = node('div', undefined, 'threshold-buttons'); thresholdGroup.setAttribute('role', 'group'); thresholdGroup.setAttribute('aria-label', 'Chọn ngưỡng mặn');
  thresholdGroup.append(node('strong', 'Chọn ngưỡng mặn'));
  const thresholdButtons = Object.entries(PRESET_INFO).map(([id, info]) => {
    const button = node('button'); button.type = 'button'; button.dataset.preset = id;
    button.append(node('span', info.label), node('small', info.hint));
    button.addEventListener('click', () => {
      const select = doc.getElementById('simulationThresholdPreset');
      select.value = id; select.dispatchEvent(new Event('change', { bubbles: true }));
    });
    thresholdGroup.append(button); return button;
  });
  function syncThresholds() {
    const open = Number(doc.getElementById('simulationOpenBelow')?.value), close = Number(doc.getElementById('simulationCloseAbove')?.value);
    const id = presetFor(open, close), ec = active === 'ec', unitText = ec ? ' mS/m' : ' g/L';
    const value = mark => (ec ? mark : mark * 0.0064).toLocaleString('vi-VN', { maximumFractionDigits: 2 });
    const levels = id && !ec ? PRESET_INFO[id].levels : [`Dưới ${value(open)}${unitText}`, `${value(open)} đến ${value(close)}${unitText}`, `Từ ${value(close)}${unitText}`];
    for (const button of thresholdButtons) button.setAttribute('aria-pressed', String(button.dataset.preset === id));
    scaleLevels.forEach((line, index) => { line.textContent = levels[index]; });
    scaleNote.textContent = id ? PRESET_INFO[id].note : '';
    ['legendSafe', 'legendCaution', 'legendRisk'].forEach((target, index) => { const element = doc.getElementById(target); if (element) element.textContent = `${['Xanh', 'Vàng', 'Đỏ'][index]}: ${levels[index]}`; });
  }
  const findGate = node('button', 'Tìm cống / công trình'); findGate.type = 'button';
  findGate.addEventListener('click', () => window.dispatchEvent(new CustomEvent('workspace:gate-panel')));
  barBody.append(chips, modeLabel, stationLabel, thresholdGroup, scopeGroup, toggles, more);
  bar.append(barHead, barBody);
  scene.append(legend, scale);

  const section = (title, ...items) => { const box = node('section'); box.append(node('h4', title), ...items.filter(Boolean)); return box; };
  const family = node('select'); family.id = 'mapModelFamily'; family.setAttribute('aria-label', 'Họ mô hình'); family.append(option('RF', 'Random Forest'));
  family.title = 'MLP chỉ còn ở trang nghiên cứu: trên tập kiểm tra ghép cặp, sai số MLP gấp nhiều lần persistence.';
  const familyHold = node('div'); familyHold.hidden = true; familyHold.append(family);
  const config = node('select'); config.id = 'mapModelConfig'; config.setAttribute('aria-label', 'Cấu hình đặc trưng');
  config.append(option('M1', 'M1 · lịch sử + mùa'), option('M2', 'M2 · thêm triều, thượng nguồn'), option('M3', 'M3 · thêm khí tượng'), option('M5', 'M5 · không dùng số đo tại trạm (bỏ sót đỉnh rất nhiều)'));
  const horizon = node('select'); horizon.id = 'mapModelH'; horizon.setAttribute('aria-label', 'Tầm dự báo');
  horizon.append(option('1', 'Trước 1 ngày'), option('3', 'Trước 3 ngày'), option('7', 'Trước 7 ngày'));
  const wrap = (label, element) => { const item = node('label', label); item.append(element); return item; };
  const anchorSection = node('div', undefined, 'drawer-subblock');
  const summarySection = section('Tóm tắt khung đang xem');
  summarySection.className = 'drawer-summary-box';
  function adopt() {
    const counter = doc.getElementById('mapCatalogCount');
    if (counter && counter.parentElement !== summarySection) { counter.classList.remove('map-counter'); summarySection.append(counter); }
    for (const id of ['simulationModeMonth', 'simulationModeDay', 'simulationAnchorPolicyControl', 'simulationMethodControl', 'simulationSubsetControl']) {
      const element = doc.getElementById(id);
      if (element && element.parentElement !== anchorSection) anchorSection.append(element);
    }
  }
  const modelSection = node('div', undefined, 'drawer-subblock');
  modelSection.append(wrap('Cấu hình hồi cứu cũ', config), wrap('Tầm dự báo cũ', horizon));
  const modeAndThresholdSection = section('Chế độ & Ngưỡng màu', anchorSection, scene.querySelector('.simulation-hud'), modelSection, familyHold);

  const actionRow = node('div', undefined, 'drawer-action-row');
  const catalogBtn = doc.getElementById('researchCatalogToggle');
  findGate.textContent = 'Tìm cống';
  actionRow.append(...[findGate, catalogBtn, contribute].filter(Boolean));
  const baseLayersRow = node('div', undefined, 'drawer-check-grid');
  baseLayersRow.append(...[doc.getElementById('showBase')?.closest('label'), doc.getElementById('showBoundaries')?.closest('label')].filter(Boolean));

  const legacyDetails = node('details', undefined, 'drawer-legacy');
  legacyDetails.append(node('summary', 'Lớp EC tháng cũ (MRC / RIA2)'));
  const ecDots = node('input'); ecDots.type = 'checkbox'; ecDots.addEventListener('change', () => setLayer('ecGates', ecDots.checked));
  const ecDotsLabel = node('label'); ecDotsLabel.append(ecDots, doc.createTextNode(' Màu mức EC tại cống (kịch bản tháng)'));
  const mrcLayer = node('input'); mrcLayer.type = 'checkbox'; mrcLayer.dataset.toggle = 'mrcStations';
  mrcLayer.addEventListener('change', () => setLayer('mrcStations', mrcLayer.checked));
  const mrcLayerLabel = node('label'); mrcLayerLabel.append(mrcLayer, doc.createTextNode(' Trạm quan trắc MRC / RIA2 (chế độ EC tháng)'));
  const legacyGrid = node('div', undefined, 'drawer-legacy-grid');
  legacyGrid.append(ecDotsLabel, mrcLayerLabel);
  legacyDetails.append(legacyGrid);

  const layersSection = section(
    'Công trình & Lớp bản đồ',
    actionRow,
    scene.querySelector('.map-waterway-picker'),
    baseLayersRow,
    legacyDetails,
  );
  drawer.append(modeAndThresholdSection, layersSection, summarySection);
  scene.append(bar, drawer);

  for (const control of [basis, family, config, horizon]) {
    control.addEventListener('change', () => { syncReading(); timeline.dispatchEvent(new CustomEvent('timeline:settings')); });
  }
  toggles.addEventListener('change', syncReading);
  for (const id of ['simulationThresholdPreset', 'simulationOpenBelow', 'simulationCloseAbove']) {
    for (const type of ['change', 'input']) doc.getElementById(id)?.addEventListener(type, () => queueMicrotask(syncThresholds));
  }
  function syncReading() {
    const water = active === 'ec' || active === 'salinity', unit = active === 'salinity' ? 'salinity' : 'ec';
    modelSection.hidden = !water || !['model', 'combined'].includes(basis.value);
    modeLabel.hidden = !water || Boolean(frame && !frame.observation_date);
    stationLabel.hidden = !water;
    scopeGroup.hidden = !water;
    toggles.hidden = !water;
    const reading = interpolationReading(frame, unit, toggles.querySelector('[data-toggle="interpolation"]').checked);
    legend.hidden = !water;
    scale.hidden = !water;
    if (water && !frame && loadError) {
      legend.textContent = `${unit === 'salinity' ? 'Độ mặn (g/L)' : 'EC (mS/m)'} · Chưa tải được dữ liệu`;
      legend.title = loadError;
    } else if (water && !frame && loading) {
      legend.textContent = `${unit === 'salinity' ? 'Độ mặn (g/L)' : 'EC (mS/m)'} · Đang tải dữ liệu…`;
      legend.title = 'Đang tải lớp độ mặn trên sông và kênh…';
    } else {
      legend.textContent = legendExpanded ? `${reading.label}. ${reading.detail}` : reading.label;
      legend.title = reading.detail;
    }
    scaleTitle.textContent = unit === 'salinity' ? 'Độ mặn (g/L)' : 'EC (mS/m)';
    thresholdGroup.hidden = !water;
    syncThresholds();
    const compactTitle = water ? `${quantityLabel(unit, frame)} · ${quantityUnit(unit)}` : buttons.get(active)?.textContent;
    const modeSuffix = frame && !frame.observation_date ? 'Bối cảnh tháng' : (basis.options[basis.selectedIndex]?.textContent || '');
    title.textContent = compactTitle;
    const fullAriaTitle = water && modeSuffix ? `${compactTitle} · ${modeSuffix}` : compactTitle;
    const mapTitle = doc.getElementById('mapQuantityHeading'); if (mapTitle) { mapTitle.textContent = water ? `${quantityLabel(unit, frame)} tại trạm và dọc sông` : compactTitle; }
    const map = doc.getElementById('researchMap'); if (map) map.setAttribute('aria-label', fullAriaTitle);
  }

  function select(key) {
    if (key === 'network') { location.hash = 'hydro'; return; }
    if (key === 'gates') {
      gatesToggle.checked = true; setLayer('gates', true); onGatesVisible(true);
      window.dispatchEvent(new CustomEvent('workspace:gate-panel'));
      return;
    }
    if (key !== 'ec' && key !== 'salinity') return;
    active = key;
    window.dispatchEvent(new CustomEvent('workspace:map-quantity', { detail: { key } }));
    for (const [name, button] of buttons) button.setAttribute('aria-pressed', String(name === key));
    const radio = doc.querySelector(`input[name="simulationUnit"][value="${key}"]`);
    if (radio && !radio.checked) { radio.checked = true; radio.dispatchEvent(new Event('change', { bubbles: true })); }
    syncReading();
  }

  window.addEventListener('workspace:canal-visibility', event => {
    const input = toggles.querySelector('[data-toggle="canals"]');
    const on = Boolean(event.detail?.visible);
    if (input && input.checked !== on) input.checked = on;
  });
  window.addEventListener('workspace:simulation-loading', () => { adopt(); loading = true; loadError = ''; frame = null; syncReading(); });
  window.addEventListener('workspace:simulation-frame', event => { adopt(); loading = false; loadError = ''; frame = event.detail; syncReading(); });
  window.addEventListener('workspace:simulation-error', event => { adopt(); loading = false; loadError = event.detail?.message || 'Chưa tải được dữ liệu ngày.'; syncReading(); });
  syncReading();
  queueMicrotask(() => {
    adopt();
    const salRadio = doc.querySelector('input[name="simulationUnit"][value="salinity"]');
    if (salRadio?.checked) salRadio.dispatchEvent(new Event('change', { bubbles: true }));
  });
  return { select, element: bar };
}
