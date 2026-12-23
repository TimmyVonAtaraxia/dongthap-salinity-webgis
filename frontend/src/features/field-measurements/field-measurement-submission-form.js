import { node, num } from '../../shared/ui.js';
import { createLocationMap, googleMapsUrl, parseMapLocation } from '../../shared/location-picker.js';
import { convertEcToMsPerM, convertMsPerMToSalinity } from './ec-unit-conversion.js';
import { submitFieldMeasurement } from './field-measurement-api.js';
import { createStructurePicker, hasPosition } from './structure-picker.js';

export function createFieldMeasurementSubmissionForm(host, onSubmitted = () => {}) {
  const form = node('form', undefined, 'field-grid');
  const controls = {};
  function field(name, label, type = 'text', options) {
    const input = options ? node('select') : node('input');
    input.name = name;
    if (!options) input.type = type;
    if (options) for (const entry of options) {
      const [value, text] = Array.isArray(entry) ? entry : [entry, entry];
      const option = node('option', text); option.value = value; input.append(option);
    }
    if (type === 'number') input.step = 'any';
    if (['longitude', 'latitude', 'ec', 'observed_at', 'device'].includes(name)) input.required = true;
    const wrapper = node('label', label); wrapper.append(input); form.append(wrapper);
    controls[name] = input;
    return input;
  }

  // Value & unit (default: Độ mặn g/L)
  field('ec', 'Giá trị đo', 'number');
  field('unit', 'Đơn vị đo', 'text', [
    ['g/L', 'Độ mặn (g/L)'],
    ['mS/m', 'EC (mS/m)'],
    ['µS/cm', 'EC (µS/cm)'],
    ['dS/m', 'EC (dS/m)'],
    ['mS/cm', 'EC (mS/cm)'],
  ]);
  let filled = null;
  const structure = createStructurePicker({ onSelect: gate => {
    // a position filled in from the previous structure must not be sent for another one
    if (filled && controls.latitude.value === filled[0] && controls.longitude.value === filled[1]) {
      controls.latitude.value = controls.longitude.value = '';
      pickerMap.clearPoint();
      syncGmapLink();
      locMsg.textContent = 'Bấm trực tiếp trên bản đồ để ghim vị trí đo, hoặc dán link từ Google Maps.';
    }
    filled = null;
    if (!gate) return;
    if (hasPosition(gate)) {
      applyCoords(gate.lat, gate.lon, `Vị trí ${gate.name}`);
      filled = [controls.latitude.value, controls.longitude.value];
    } else locMsg.textContent = `Đã chọn ${gate.name}. Hãy bấm trên bản đồ, dán link Google Maps hoặc lấy vị trí GPS để ghim điểm đo.`;
  } });
  form.append(structure.element);
  field('observed_at', 'Thời điểm đo (GMT+7)', 'datetime-local');
  field('position_kind', 'Loại vị trí', 'text', [['RIVER', 'Trên sông'], ['FIELD', 'Nội đồng']]);
  field('device', 'Mã thiết bị');
  field('ec_basis', 'Cơ sở đo', 'text', [['UNKNOWN', 'Chưa rõ'], ['EC25', 'Chuẩn hóa 25°C'], ['RAW', 'Đo trực tiếp']]);
  field('calibrated_at', 'Ngày hiệu chuẩn', 'date');
  field('calibration_reference', 'Mã biên bản hiệu chuẩn (nếu có)');
  field('water_temp_degC', 'Nhiệt độ nước (°C, nếu có)', 'number');

  // Location picker: Google Maps link/coords, GPS, interactive map, lat/lon inputs
  field('latitude', 'Vĩ độ', 'number');
  field('longitude', 'Kinh độ', 'number');

  const locBox = node('div', undefined, 'wide loc-picker-wrap');
  const locTools = node('div', undefined, 'loc-picker-tools');
  const pasteInput = node('input');
  pasteInput.type = 'text';
  pasteInput.placeholder = 'Dán link Google Maps hoặc tọa độ (ví dụ: 10.3512, 106.3523)';
  pasteInput.setAttribute('aria-label', 'Dán link Google Maps hoặc tọa độ');
  const applyBtn = node('button', 'Áp dụng', 'secondary');
  applyBtn.type = 'button';
  const gpsBtn = node('button', 'Lấy vị trí GPS', 'secondary');
  gpsBtn.type = 'button';
  const gmapLink = node('a', 'Mở trên Google Maps ↗', 'loc-gmap-link');
  gmapLink.href = googleMapsUrl(null, null);
  gmapLink.target = '_blank';
  gmapLink.rel = 'noopener';
  const locMsg = node('p', 'Bấm trực tiếp trên bản đồ để ghim vị trí đo, hoặc dán link từ Google Maps.', 'subtle');
  locTools.append(pasteInput, applyBtn, gpsBtn, gmapLink);
  const mapDiv = node('div', undefined, 'loc-picker-map');
  mapDiv.setAttribute('aria-label', 'Bấm trên bản đồ để chọn vị trí đo');
  locBox.append(locTools, locMsg, mapDiv);

  const converted = node('p', 'Quy đổi: —', 'wide subtle');
  const button = node('button', 'Gửi phiếu chờ duyệt'); button.type = 'submit';
  const status = node('p', '', 'wide subtle'); status.setAttribute('role', 'status');
  form.append(locBox, converted, button, status);
  host.append(form);

  function syncGmapLink() {
    gmapLink.href = googleMapsUrl(controls.latitude.value, controls.longitude.value);
  }

  const pickerMap = createLocationMap(mapDiv, {
    zoom: 10,
    interactive: true,
    onPick({ lat, lon }) {
      controls.latitude.value = lat.toFixed(6);
      controls.longitude.value = lon.toFixed(6);
      syncGmapLink();
      locMsg.textContent = `Đã chọn: ${lat.toFixed(6)}, ${lon.toFixed(6)}`;
    },
  });

  function applyCoords(lat, lon, sourceText) {
    controls.latitude.value = lat.toFixed(6);
    controls.longitude.value = lon.toFixed(6);
    pickerMap.setPoint(lat, lon, { recenter: true, nextZoom: 15 });
    syncGmapLink();
    locMsg.textContent = `${sourceText}: ${lat.toFixed(6)}, ${lon.toFixed(6)}`;
  }

  function handlePasteOrApply() {
    const parsed = parseMapLocation(pasteInput.value);
    if (!parsed) {
      if (pasteInput.value.trim()) locMsg.textContent = 'Không đọc được tọa độ. Hãy dán link Google Maps có chứa tọa độ hoặc dạng "vĩ độ, kinh độ".';
      return;
    }
    applyCoords(parsed.lat, parsed.lon, 'Đã lấy từ Google Maps');
  }

  applyBtn.addEventListener('click', handlePasteOrApply);
  pasteInput.addEventListener('change', handlePasteOrApply);
  pasteInput.addEventListener('paste', () => {
    setTimeout(handlePasteOrApply, 0);
  });

  gpsBtn.addEventListener('click', () => {
    if (!globalThis.navigator?.geolocation) {
      locMsg.textContent = 'Trình duyệt không hỗ trợ lấy vị trí GPS.';
      return;
    }
    gpsBtn.disabled = true;
    locMsg.textContent = 'Đang lấy vị trí GPS…';
    globalThis.navigator.geolocation.getCurrentPosition(
      pos => {
        gpsBtn.disabled = false;
        applyCoords(pos.coords.latitude, pos.coords.longitude, 'Vị trí GPS');
      },
      err => {
        gpsBtn.disabled = false;
        locMsg.textContent = `Không lấy được vị trí GPS: ${err.message}`;
      },
      { enableHighAccuracy: true, timeout: 10000 },
    );
  });

  const syncFromInputs = () => {
    const lat = Number(controls.latitude.value);
    const lon = Number(controls.longitude.value);
    if (controls.latitude.value !== '' && controls.longitude.value !== '' && Number.isFinite(lat) && Number.isFinite(lon)) {
      pickerMap.setPoint(lat, lon, { recenter: true });
    }
    syncGmapLink();
  };
  controls.latitude.addEventListener('change', syncFromInputs);
  controls.longitude.addEventListener('change', syncFromInputs);

  const update = () => {
    const ecMsM = convertEcToMsPerM(controls.ec.value, controls.unit.value);
    if (ecMsM === null) {
      converted.textContent = 'Quy đổi: —';
      return;
    }
    const sal = convertMsPerMToSalinity(ecMsM);
    if (controls.unit.value === 'g/L') {
      converted.textContent = `Độ mặn: ${num(Number(controls.ec.value))} g/L · tương đương EC ${num(ecMsM)} mS/m`;
    } else {
      converted.textContent = `EC quy đổi: ${num(ecMsM)} mS/m · tương đương độ mặn ${num(sal)} g/L`;
    }
  };
  controls.ec.addEventListener('input', update);
  controls.unit.addEventListener('change', update);

  const selected = event => {
    const coordinate = event.detail?.coordinate;
    if (!Array.isArray(coordinate) || coordinate.length < 2) return;
    applyCoords(coordinate[1], coordinate[0], 'Đã chọn trên bản đồ mặn');
  };
  const onViewChange = event => {
    if (event.detail?.view === 'field-intake') {
      structure.load();
      if (typeof globalThis.requestAnimationFrame === 'function') globalThis.requestAnimationFrame(() => pickerMap.updateSize());
      else pickerMap.updateSize();
    }
  };
  window.addEventListener('workspace:field-point-selected', selected);
  window.addEventListener('workspace:viewchange', onViewChange);

  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (!form.reportValidity()) return;
    if (convertEcToMsPerM(controls.ec.value, controls.unit.value) === null) { status.textContent = 'Giá trị đo hoặc đơn vị không hợp lệ.'; return; }
    const observed = controls.observed_at.value;
    const payload = {
      ec: Number(controls.ec.value), unit: controls.unit.value,
      observed_at: observed ? `${observed.length === 16 ? observed + ':00' : observed}+07:00` : '',
      longitude: Number(controls.longitude.value), latitude: Number(controls.latitude.value),
      position_kind: controls.position_kind.value, device: controls.device.value,
      ec_basis: controls.ec_basis.value, calibrated_at: controls.calibrated_at.value || null,
      calibration_reference: controls.calibration_reference.value || null,
      water_temp_degC: controls.water_temp_degC.value === '' ? null : Number(controls.water_temp_degC.value),
      structure_id: structure.value(),
    };
    button.disabled = true;
    try {
      const saved = await submitFieldMeasurement(payload);
      const sal = convertMsPerMToSalinity(saved.ec_mS_m);
      status.textContent = `Đã gửi phiếu đo (${num(sal)} g/L · ${num(saved.ec_mS_m)} mS/m) · đang chờ duyệt.`;
      onSubmitted();
    } catch (error) { status.textContent = error.message; }
    finally { button.disabled = false; }
  });
  update();
  if (globalThis.location?.hash === '#field-intake') structure.load();
  return () => {
    window.removeEventListener('workspace:field-point-selected', selected);
    window.removeEventListener('workspace:viewchange', onViewChange);
    structure.destroy?.();
    pickerMap.destroy();
  };
}
