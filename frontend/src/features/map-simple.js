// Simple map for everyone: one search box, three threshold cards, day buttons, one legend, data freshness.
// It drives the existing controls; those stay available behind "Lớp bản đồ".
import { workspaceAPI } from '../shared/workspace-api.js';
import { node } from '../shared/ui.js';
import { ADVISORY_PRESETS, PRESET_INFO } from '../shared/water-advisory.js';
import { dayChoices, freshnessText, placeSentence } from '../shared/map-simple-text.js';

const POLL_MS = 600_000;

export function createMapSimple(doc, { map }) {
  const scene = doc.querySelector('.map-scene'), dateInput = () => doc.getElementById('simulationDateInput');
  if (!scene) return;
  scene.classList.add('simple-map');
  const panel = node('div', undefined, 'simple-panel');
  const toggle = node('button', 'Tìm và chọn mốc', 'simple-panel-toggle'); toggle.type = 'button';
  toggle.setAttribute('aria-expanded', 'false');
  toggle.addEventListener('click', () => toggle.setAttribute('aria-expanded', String(panel.classList.toggle('is-open'))));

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
  const layers = node('button', 'Lớp bản đồ', 'simple-layers'); layers.type = 'button';
  layers.addEventListener('click', () => {
    const open = scene.classList.toggle('layers-open');
    layers.setAttribute('aria-pressed', String(open));
    layers.textContent = open ? 'Bản đồ đơn giản' : 'Lớp bản đồ';
  });
  const body = node('div', undefined, 'simple-panel-body');
  body.append(search, list, answer, cards, layers);
  panel.append(toggle, body);

  const legend = node('ul', undefined, 'simple-legend'); legend.setAttribute('aria-label', 'Chú giải độ mặn');
  const bottom = node('div', undefined, 'simple-bottom');
  const days = node('div', undefined, 'simple-days'); days.setAttribute('role', 'group'); days.setAttribute('aria-label', 'Chọn ngày');
  for (const { day, label } of dayChoices()) {
    const button = node('button', label); button.type = 'button'; button.dataset.day = day;
    button.addEventListener('click', () => {
      const input = dateInput();
      if (!input || input.disabled) return;
      input.value = day; input.dispatchEvent(new Event('change', { bubbles: true }));
    });
    days.append(button);
  }
  const fresh = node('p', '', 'simple-fresh'); fresh.setAttribute('role', 'status');
  const limit = node('p', 'Màu trong kênh là số ước tính, tính như mọi cống đang mở. Bản tin SIWRR ngày 02/12/2026 khuyến nghị đóng các cống phía biển Gò Công từ tháng 11/2026.', 'simple-limit');
  bottom.append(days, fresh, limit);
  scene.append(panel, legend, bottom);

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
  window.addEventListener('workspace:simulation-frame', event => {
    const frame = event.detail;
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
  window.addEventListener('workspace:auth-changed', refreshFreshness);
  workspaceAPI('/communes').then(data => {
    communes = data.items || [];
    refreshPlaces();
  }).catch(() => {});
  paint(); refreshFreshness();
  setInterval(refreshFreshness, POLL_MS);
}
