import { node } from '../shared/ui.js';
import { sortStationsByCoverage, splitStationPickerGroups, stationOptionLabel } from './map-reading.js';
import { mountStationData } from './station-page.js';

// Section under the map: pick a station, read its latest values and draw its history. Reuses the 4-layer station panel.
export function createStationDock(host, stations) {
  if (!host) return { show() {}, isOpen: () => false, getActiveId: () => null };
  const picker = node('select'); picker.id = 'stationDockPickerPlaceholder'; picker.setAttribute('aria-label', 'Chọn trạm để xem dữ liệu và biểu đồ');
  let showAllStations = false;
  let day = null;
  let activeKey = null;
  let currentId = null;

  const { primary, secondary } = splitStationPickerGroups(stations);
  const sortedPrimary = sortStationsByCoverage(primary);
  const sortedSecondary = sortStationsByCoverage(secondary);

  function fillPicker(target, activeValue = '') {
    const blank = node('option', 'Chọn trạm…'); blank.value = '';
    target.replaceChildren(blank);
    const addGroup = (groupLabel, list) => {
      if (!list.length) return;
      const grp = node('optgroup'); grp.label = groupLabel;
      for (const s of list) {
        const dup = stations.filter(o => o.name === s.name && o.branch === s.branch).length > 1;
        const option = node('option', stationOptionLabel(s, dup)); option.value = s.station_id; grp.append(option);
      }
      target.append(grp);
    };
    addGroup('Trạm đủ dữ liệu', sortedPrimary);
    if (showAllStations) addGroup('Trạm ít dữ liệu & điểm bổ sung', sortedSecondary);
    else if (activeValue && sortedSecondary.some(s => s.station_id === activeValue)) {
      addGroup('Trạm đang xem', sortedSecondary.filter(s => s.station_id === activeValue));
    }
    if (activeValue) target.value = activeValue;
  }

  fillPicker(picker);
  const label = node('label', undefined, 'station-dock-pick'); label.append(node('span', 'Trạm'), picker);
  const body = node('div', undefined, 'station-main station-dock-body');
  body.append(node('p', 'Chọn một trạm trên bản đồ hoặc từ danh sách trên để xem KPI, biểu đồ 5 thông số, bảng dữ liệu liên tục và xuất CSV.', 'station-small'));
  const heading = node('h2', 'Chi tiết trạm & Kho dữ liệu');
  host.replaceChildren(heading, label, body);

  const load = id => {
    if (!id) return;
    const key = `${id}|${day || ''}`;
    if (key === activeKey) return;
    activeKey = key;
    currentId = id;
    label.hidden = true;
    body.replaceChildren(node('p', 'Đang đọc dữ liệu trạm…'));
    mountStationData(body, id, day, {
      stations,
      showAllStations,
      onSelectStation: nextId => {
        day = null;
        activeKey = null;
        load(nextId);
        window.dispatchEvent(new CustomEvent('workspace:read-station', { detail: { station_id: nextId } }));
      },
    });
  };
  picker.addEventListener('change', () => {
    day = null;
    activeKey = null;
    load(picker.value);
    if (picker.value) window.dispatchEvent(new CustomEvent('workspace:read-station', { detail: { station_id: picker.value } }));
  });
  window.addEventListener('workspace:station-scope-changed', event => {
    showAllStations = Boolean(event.detail?.showAll);
    fillPicker(picker, currentId || picker.value);
    const inner = document.getElementById('stationDockPicker');
    if (inner) fillPicker(inner, currentId);
  });
  return {
    show(id, viewedDay, { scroll = true } = {}) {
      if (!stations.some(s => s.station_id === id)) return;
      picker.value = id; day = viewedDay || null; load(id);
      if (scroll) host.scrollIntoView({ behavior: 'smooth', block: 'start' });
    },
    isOpen: () => Boolean(currentId),
    getActiveId: () => currentId,
  };
}
