import { node } from '../shared/ui.js';
import { mountStationData } from './station-page.js';

// Section under the map: pick a station, read its latest values and draw its history. Reuses the station page content.
export function createStationDock(host, stations) {
  if (!host) return { show() {} };
  const picker = node('select'); picker.id = 'stationDockPicker'; picker.setAttribute('aria-label', 'Chọn trạm để xem dữ liệu và biểu đồ');
  const blank = node('option', 'Chọn trạm…'); blank.value = ''; picker.append(blank);
  for (const s of stations.slice().sort((a, b) => a.name.localeCompare(b.name, 'vi'))) {
    const option = node('option', `${s.name}${s.branch ? ` · ${s.branch}` : ''}`); option.value = s.station_id; picker.append(option);
  }
  const label = node('label', undefined, 'station-dock-pick'); label.append(node('span', 'Trạm'), picker);
  const body = node('div', undefined, 'station-main station-dock-body');
  body.append(node('p', 'Chọn một trạm để xem số liệu gần nhất, biểu đồ lịch sử và tải CSV.', 'station-small'));
  host.replaceChildren(node('h2', 'Dữ liệu trạm'), label, body);
  let day = null;
  let activeKey = null;
  const load = () => {
    if (!picker.value) return;
    const key = `${picker.value}|${day || ''}`;
    if (key === activeKey) return;
    activeKey = key;
    body.replaceChildren(node('p', 'Đang đọc dữ liệu trạm…'));
    mountStationData(body, picker.value, day);
  };
  picker.addEventListener('change', () => { day = null; activeKey = null; load(); });
  return {
    show(id, viewedDay, { scroll = true } = {}) {
      if (!stations.some(s => s.station_id === id)) return;
      picker.value = id; day = viewedDay || null; load();
      if (scroll) host.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  };
}
