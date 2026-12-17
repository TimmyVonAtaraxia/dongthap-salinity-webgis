// Simple map for everyone: one search box, three threshold cards, day buttons, one legend, data freshness.
// It drives the existing controls; those stay available behind "Lớp bản đồ" for staff.
import { workspaceAPI } from '../shared/workspace-api.js';
import { node } from '../shared/ui.js';
import { guideIconButton } from '../shared/help.js';
import { ROLE_PUBLIC } from '../auth/auth-roles.js';
import { getCurrentRole } from '../auth/auth-service.js';
import { ADVISORY_PRESETS, PRESET_INFO } from '../shared/water-advisory.js';
import { dayChoices, freshnessText, placeSentence } from '../shared/map-simple-text.js';

const POLL_MS = 600_000;

export function createMapSimple(doc, { map }) {
  const scene = doc.querySelector('.map-scene'), dateInput = () => doc.getElementById('simulationDateInput');
  if (!scene) return;
  scene.classList.add('simple-map');
  const panel = node('div', undefined, 'simple-panel');
  const head = node('div', undefined, 'simple-panel-head');
  const toggle = node('button', 'Thu gọn ▴', 'simple-panel-toggle'); toggle.type = 'button';
  function setCollapsed(collapsed) {
    panel.classList.toggle('is-collapsed', Boolean(collapsed));
    panel.classList.toggle('is-open', !collapsed);
    toggle.setAttribute('aria-expanded', String(!collapsed));
    toggle.textContent = collapsed ? 'Tìm & mốc mặn ▾' : 'Thu gọn ▴';
    toggle.setAttribute('aria-label', collapsed ? 'Mở bảng tìm kiếm và mốc mặn' : 'Thu gọn bảng tìm kiếm và mốc mặn');
  }
  toggle.addEventListener('click', () => setCollapsed(!panel.classList.contains('is-collapsed')));
  setCollapsed(typeof window !== 'undefined' && window.innerWidth <= 700);
  const helpBtn = guideIconButton('observations', 'Hướng dẫn', doc);
  head.append(toggle, helpBtn);

  const search = node('input'); search.type = 'search'; search.placeholder = 'Tìm xã hoặc trạm gần bạn';
  search.setAttribute('aria-label', 'Tìm xã hoặc trạm gần bạn'); search.setAttribute('list', 'simplePlaces');
  const list = node('datalist'); list.id = 'simplePlaces';
  const answer = node('p', '', 'simple-answer'); answer.setAttribute('role', 'status');

  let stations = [], communes = [], preset = 'common', chosen = null;
  const cards = node('div', undefined, 'simple-cards'); cards.setAttribute('role', 'group'); cards.setAttribute('aria-label', 'Mốc độ mặn');
  for (const id of Object.keys(ADVISORY_PRESETS)) {
    const card = node('button'); card.type = 'button'; card.dataset.preset = id;
    card.append(node('strong', PRESET_INFO[id].label), node('small', PRESET_INFO[id].hint));
    if (id === 'common') card.append(node('em', 'Mặc định'));
    card.addEventListener('click', () => {
      const select = doc.getElementById('simulationThresholdPreset');
      if (!select) return;
      preset = id; select.value = id; select.dispatchEvent(new Event('change', { bubbles: true }));
      paint();
    });
    cards.append(card);
  }

  const rasterCtl = node('div', undefined, 'simple-raster-ctl');
  const rasterToggleWrap = node('label', undefined, 'simple-raster-toggle');
  const rasterToggle = node('input'); rasterToggle.type = 'checkbox'; rasterToggle.checked = true;
  rasterToggle.setAttribute('aria-label', 'Bật hoặc tắt lớp lan truyền mặn kênh');
  rasterToggleWrap.append(rasterToggle, doc.createTextNode(' Lan truyền mặn kênh'));
  const opacityWrap = node('label', undefined, 'simple-raster-opacity');
  const opacityTitle = node('span', 'Độ mờ lớp mặn');
  const opacityValue = node('output', '35%');
  const opacitySlider = node('input');
  Object.assign(opacitySlider, { type: 'range', min: '0', max: '100', step: '5', value: '35' });
  opacitySlider.setAttribute('aria-label', 'Độ mờ lớp lan truyền mặn');
  opacityWrap.append(opacityTitle, opacityValue, opacitySlider);
  rasterCtl.append(rasterToggleWrap, opacityWrap);
  rasterToggle.addEventListener('change', () => {
    const on = rasterToggle.checked;
    opacitySlider.disabled = !on;
    map.setCanalVisible?.(on);
    window.dispatchEvent(new CustomEvent('workspace:canal-visibility', { detail: { visible: on } }));
  });
  window.addEventListener('workspace:canal-visibility', event => {
    const on = Boolean(event.detail?.visible);
    if (rasterToggle.checked !== on) {
      rasterToggle.checked = on;
      opacitySlider.disabled = !on;
    }
  });
  opacitySlider.addEventListener('input', () => {
    const pct = Number(opacitySlider.value);
    opacityValue.textContent = `${pct}%`;
    map.setCanalOpacity?.(pct / 100);
  });

  const layers = node('button', 'Lớp bản đồ', 'simple-layers'); layers.type = 'button';
  layers.dataset.visibleForRoles = 'FIELD_STAFF INSPECTOR';
  const syncLayersRole = () => {
    const isPublic = getCurrentRole() === ROLE_PUBLIC;
    layers.hidden = isPublic;
    if (isPublic) {
      scene.classList.remove('layers-open');
      layers.setAttribute('aria-pressed', 'false');
      layers.textContent = 'Lớp bản đồ';
    }
  };
  layers.addEventListener('click', () => {
    const open = scene.classList.toggle('layers-open');
    layers.setAttribute('aria-pressed', String(open));
    layers.textContent = open ? 'Bản đồ đơn giản' : 'Lớp bản đồ';
  });
  syncLayersRole();

  const body = node('div', undefined, 'simple-panel-body');
  body.append(search, list, answer, cards, rasterCtl, layers);
  panel.append(head, body);

  const legend = node('ul', undefined, 'simple-legend'); legend.setAttribute('aria-label', 'Chú giải độ mặn');
  const bottom = node('div', undefined, 'simple-bottom');
  const days = node('div', undefined, 'simple-days'); days.setAttribute('role', 'group'); days.setAttribute('aria-label', 'Chọn ngày');
  const loadStatus = node('p', '', 'simple-load-status'); loadStatus.setAttribute('role', 'status'); loadStatus.hidden = true;
  const loadStatusText = node('span', '');
  const retryBtn = node('button', 'Thử tải lại', 'simple-retry-btn'); retryBtn.type = 'button'; retryBtn.hidden = true;
  retryBtn.addEventListener('click', () => {
    loadStatus.classList.remove('is-error');
    loadStatusText.textContent = 'Đang tải lại dữ liệu ngày…';
    retryBtn.hidden = true;
    doc.getElementById('simulationRetry')?.click();
  });
  loadStatus.append(loadStatusText, retryBtn);
  let pendingDay = null;
  for (const { day, label } of dayChoices()) {
    const button = node('button', label); button.type = 'button'; button.dataset.day = day;
    button.addEventListener('click', () => {
      const input = dateInput();
      if (!input || input.disabled) {
        pendingDay = day;
        loadStatus.hidden = false;
        loadStatus.classList.remove('is-error');
        loadStatusText.textContent = 'Đang tải lại dữ liệu ngày…';
        const retry = doc.getElementById('simulationRetry');
        if (retry && !retry.hidden) retry.click();
        return;
      }
      pendingDay = null;
      input.value = day; input.dispatchEvent(new Event('change', { bubbles: true }));
    });
    days.append(button);
  }
  const fresh = node('p', '', 'simple-fresh'); fresh.setAttribute('role', 'status');
  const limit = node('p', 'Màu trong kênh là số ước tính, tính như mọi cống đang mở. Bản tin SIWRR ngày 02/12/2026 khuyến nghị đóng các cống phía biển Gò Công từ tháng 11/2026.', 'simple-limit');
  bottom.append(days, loadStatus, fresh, limit);
  scene.append(panel, legend, bottom);
  if (typeof ResizeObserver !== 'undefined') {
    const syncHeights = () => {
      const bottomH = Math.ceil(bottom.getBoundingClientRect().height);
      const legendH = Math.ceil(legend.getBoundingClientRect().height);
      if (bottomH > 0) scene.style.setProperty('--simple-bottom-h', `${bottomH}px`);
      if (legendH > 0) scene.style.setProperty('--simple-legend-h', `${legendH}px`);
    };
    const ro = new ResizeObserver(syncHeights);
    ro.observe(bottom);
    ro.observe(legend);
    queueMicrotask(syncHeights);
  }

  function paint() {
    for (const card of cards.children) card.setAttribute('aria-pressed', String(card.dataset.preset === preset));
    legend.replaceChildren(...[...PRESET_INFO[preset].levels.map((text, i) => [['safe', 'caution', 'risk'][i], `${text} (g/L)`]),
      ['unknown', 'Chưa đủ dữ liệu để ước tính']].map(([level, text]) => node('li', text, `level-${level}`)));
    answer.textContent = chosen ? placeSentence(chosen, stations, ADVISORY_PRESETS[preset]) : '';
  }
  function refreshPlaces() {
    list.replaceChildren(...[...communes, ...stations.filter(s => s.coordinate)].map(item => {
      const option = node('option'); option.value = item.name; return option;
    }));
  }
  search.addEventListener('change', () => {
    const wanted = search.value.trim().toLocaleLowerCase('vi');
    const place = [...communes, ...stations].find(item => item.name.toLocaleLowerCase('vi') === wanted);
    const points = place ? place.points || (place.coordinate ? [place.coordinate] : []) : [];
    if (!points.length) { chosen = null; answer.textContent = wanted ? 'Không tìm thấy xã hoặc trạm này.' : ''; return; }
    const mid = index => (Math.min(...points.map(p => p[index])) + Math.max(...points.map(p => p[index]))) / 2;
    chosen = [mid(0), mid(1)];
    map.focusArea(points);
    paint();
  });

  let openedToday = false;
  window.addEventListener('workspace:simulation-loading', () => {
    if (!stations.length) {
      loadStatus.hidden = false;
      loadStatus.classList.remove('is-error');
      loadStatusText.textContent = 'Đang tải bản đồ độ mặn…';
      retryBtn.hidden = true;
    }
  });
  window.addEventListener('workspace:simulation-error', event => {
    loadStatus.hidden = false;
    loadStatus.classList.add('is-error');
    loadStatusText.textContent = event.detail?.message || 'Chưa tải được dữ liệu ngày.';
    retryBtn.hidden = false;
  });
  window.addEventListener('workspace:simulation-frame', event => {
    const frame = event.detail;
    loadStatus.hidden = true;
    loadStatus.classList.remove('is-error');
    retryBtn.hidden = true;
    if (pendingDay) {
      const wanted = pendingDay;
      pendingDay = null;
      if (frame?.observation_date && wanted !== frame.observation_date) {
        const targetBtn = [...days.children].find(b => b.dataset.day === wanted);
        if (targetBtn) queueMicrotask(() => targetBtn.click());
      }
    }
    if (!openedToday && frame?.observation_date) {
      openedToday = true;   // the map opens on today, not on the server's first forecast day
      if (frame.observation_date !== days.firstChild.dataset.day) queueMicrotask(() => days.firstChild.click());
    }
    stations = frame?.daily_station_observations || [];
    for (const button of days.children) button.setAttribute('aria-pressed', String(button.dataset.day === frame?.observation_date));
    refreshPlaces(); paint();
  });

  let latest = null;
  async function refreshFreshness() {
    try {
      const data = await workspaceAPI('/data-freshness');
      const key = `${data.date}|${data.stations}`;
      fresh.textContent = freshnessText(data);
      fresh.classList.toggle('is-stale', Boolean(data.stale));
      if (latest && latest !== key) doc.getElementById('simulationTimeline')?.dispatchEvent(new CustomEvent('timeline:settings'));
      latest = key;
    } catch {
      fresh.textContent = 'Không kiểm tra được số đo mới nhất.';
      fresh.classList.add('is-stale');
    }
  }
  window.addEventListener('workspace:auth-changed', () => { syncLayersRole(); refreshFreshness(); });
  workspaceAPI('/communes').then(data => {
    communes = data.items || [];
    refreshPlaces();
  }).catch(() => {});
  paint(); refreshFreshness();
  setInterval(refreshFreshness, POLL_MS);
}
