import { node } from '../shared/ui.js';
import { splitStationPickerGroups, stationOptionLabel } from './map-reading.js';
import { mountStationData } from './station-page.js';

// Section under the map: pick a station, read its latest values and draw its history. Reuses the 4-layer station panel.
export function createStationDock(host, stations) {
  if (!host) return { show() {} };
  const picker = node('select'); picker.id = 'stationDockPickerPlaceholder'; picker.setAttribute('aria-label', 'Chọn trạm để xem dữ liệu và biểu đồ');
  const blank = node('option', 'Chọn trạm…'); blank.value = ''; picker.append(blank);
  const { primary, secondary } = splitStationPickerGroups(stations);
  const addGroup = (label, list) => {
    if (!list.length) return;
    const grp = node('optgroup'); grp.label = label;
    for (const s of list) {
      const dup = stations.filter(o => o.name === s.name && o.branch === s.branch).length > 1;
      const option = node('option', stationOptionLabel(s, dup)); option.value = s.station_id; grp.append(option);
    }
    picker.append(grp);
  };
  addGroup('Trạm đủ dữ liệu', primary);
  addGroup('Trạm ít dữ liệu & điểm bổ sung', secondary);
  const label = node('label', undefined, 'station-dock-pick'); label.append(node('span', 'Trạm'), picker);
  const body = node('div', undefined, 'station-main station-dock-body');
  body.append(node('p', 'Chọn một trạm trên bản đồ hoặc từ danh sách trên để xem KPI, biểu đồ 5 thông số, bảng dữ liệu liên tục và xuất CSV.', 'station-small'));
  const heading = node('h2', 'Chi tiết trạm & Kho dữ liệu');
  host.replaceChildren(heading, label, body);
  let day = null;
  let activeKey = null;
  const load = id => {
    if (!id) return;
    const key = `${id}|${day || ''}`;
    if (key === activeKey) return;
    activeKey = key;
    label.hidden = true;
    body.replaceChildren(node('p', 'Đang đọc dữ liệu trạm…'));
    mountStationData(body, id, day, {
      stations,
      onSelectStation: nextId => {
        day = null;
        activeKey = null;
        load(nextId);
        window.dispatchEvent(new CustomEvent('workspace:read-station', { detail: { station_id: nextId } }));
      },
    });
  };
  picker.addEventListener('change', () => { day = null; activeKey = null; load(picker.value); });
  return {
    show(id, viewedDay, { scroll = true } = {}) {
      if (!stations.some(s => s.station_id === id)) return;
      picker.value = id; day = viewedDay || null; load(id);
      if (scroll) host.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
  };
}
