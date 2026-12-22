// Citizen submissions about irrigation structures: send, supplement, follow by code; reviewers handle the queue.
import OLMap from 'ol/Map.js';
import View from 'ol/View.js';
import Feature from 'ol/Feature.js';
import Point from 'ol/geom/Point.js';
import TileLayer from 'ol/layer/Tile.js';
import VectorLayer from 'ol/layer/Vector.js';
import VectorSource from 'ol/source/Vector.js';
import OSM from 'ol/source/OSM.js';
import { fromLonLat, toLonLat } from 'ol/proj.js';
import { requestJSON } from '../api.js';
import { getAuthorizationHeader } from '../auth/auth-service.js';
import { node } from '../shared/ui.js';
import { createLocationMap, googleMapsUrl } from '../shared/location-picker.js';

export const STATUS_TEXT = { PENDING: 'Chờ duyệt', NEEDS_INFO: 'Cần bổ sung', APPROVED: 'Đã chấp nhận làm tư liệu đối soát', REJECTED: 'Không chấp nhận' };
const ACTION_TEXT = { CONTACT_REMOVED: 'Xóa thông tin liên hệ', RETENTION_PURGE: 'Xóa theo thời hạn lưu', SUBMITTED: 'Gửi hồ sơ', SUPPLEMENTED: 'Bổ sung', FILE_ADDED: 'Đính kèm tệp', APPROVE: 'Chấp nhận', REJECT: 'Từ chối', REQUEST_INFO: 'Yêu cầu bổ sung' };
const MAX_BYTES = 4 * 1024 * 1024;

/** Form values to the API body; throws a message the person can act on. Pure. */
export function submissionPayload(values) {
  const text = key => String(values[key] || '').trim();
  const lat = text('latitude'), lon = text('longitude');
  if (Boolean(lat) !== Boolean(lon)) throw new Error('Nhập đủ cả vĩ độ và kinh độ, hoặc để trống cả hai.');
  if (lat && !(Number(lat) >= 8 && Number(lat) <= 12 && Number(lon) >= 104 && Number(lon) <= 108)) throw new Error('Tọa độ nằm ngoài khu vực (vĩ độ 8–12, kinh độ 104–108).');
  if (text('gate_name').length < 2) throw new Error('Nhập tên công trình.');
  if (text('locality').length < 2) throw new Error('Nhập địa bàn.');
  if (text('description').length < 10) throw new Error('Mô tả hiện trạng ít nhất 10 ký tự.');
  return { kind: values.gate_id ? 'SUPPLEMENT' : 'NEW', gate_id: values.gate_id || null, gate_name: text('gate_name'), locality: text('locality'),
    latitude: lat ? Number(lat) : null, longitude: lon ? Number(lon) : null, description: text('description'), contact: text('contact') || null };
}

async function upload(code, file) {
  const response = await fetch(`/api/v1/gate-submissions/files?name=${encodeURIComponent(file.name)}`, {
    method: 'POST', body: file, headers: { 'Content-Type': 'application/octet-stream', 'X-Tracking-Code': code },
  });
  if (!response.ok) throw new Error((await response.json().catch(() => ({}))).detail || `Tải tệp lỗi (HTTP ${response.status}).`);
}

const field = (label, element) => { const wrap = node('label', label); wrap.append(element); return wrap; };
const input = (name, attributes = {}, tag = 'input') => { const element = node(tag); element.name = name; for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value); return element; };
const history = items => { const list = node('ul'); list.append(...items.map(h => node('li', `${h.at.slice(0, 16).replace('T', ' ')} UTC · ${h.actor} · ${ACTION_TEXT[h.action] || h.action}${h.note ? `: ${h.note}` : ''}`))); return list; };

export function createGateSubmissions(host, { role = 'PUBLIC' } = {}) {
  if (!host) return null;
  const card = node('article', undefined, 'panel gate-submit');
  const open = node('button', 'Gửi thông tin công trình'), follow = node('button', 'Theo dõi hồ sơ đã gửi', 'secondary');
  open.type = follow.type = 'button';
  const supplementSelected = node('button', 'Bổ sung hồ sơ cống đang chọn', 'secondary'); supplementSelected.type = 'button';
  const body = node('div');
  card.append(node('h3', 'Gửi thông tin công trình'), open, supplementSelected, follow, body);
  host.replaceChildren(card);
  let miniMap = null;
  const reviewMaps = [];
  const dropMap = () => { miniMap?.setTarget(undefined); miniMap = null; };
  const dropReviewMaps = () => { while (reviewMaps.length) reviewMaps.pop()?.destroy(); };

  function form(gate) {
    dropMap();
    const element = node('form', undefined, 'filters gate-submit-form'); element.noValidate = true;
    const name = input('gate_name', { maxlength: 160 }), locality = input('locality', { maxlength: 160 });
    const latitude = input('latitude', { type: 'number', step: 'any' }), longitude = input('longitude', { type: 'number', step: 'any' });
    const description = input('description', { rows: 4, maxlength: 3000 }, 'textarea');
    const contact = input('contact', { maxlength: 160 });
    const files = input('files', { type: 'file', accept: 'image/jpeg,image/png,application/pdf', multiple: '' });
    if (gate) { name.value = gate.name || gate.gate_name || ''; locality.value = gate.locality || ''; }
    const picker = node('div', undefined, 'gate-submit-map'); picker.setAttribute('aria-label', 'Bấm trên bản đồ để chọn vị trí');
    const status = node('p'); status.setAttribute('role', 'status');
    const send = node('button', 'Gửi hồ sơ'); send.type = 'submit';
    element.append(
      node('h4', gate ? `Bổ sung hồ sơ: ${gate.name || gate.gate_id}` : 'Công trình mới'),
      field('Tên công trình', name), field('Địa bàn (xã, huyện cũ)', locality), field('Vĩ độ', latitude), field('Kinh độ', longitude),
      node('p', 'Chọn vị trí: bấm trên bản đồ bên dưới hoặc nhập số. Không chắc thì để trống.', 'subtle'), picker,
      field('Mô tả hiện trạng', description), field('Liên hệ (không bắt buộc, chỉ người duyệt xem; xóa được bằng mã theo dõi, tự xóa 180 ngày sau khi xử lý xong)', contact),
      field('Ảnh hoặc bằng chứng (JPEG, PNG, PDF; tối đa 5 tệp, 4 MB mỗi tệp; thông tin GPS trong ảnh bị xóa)', files), send, status);
    body.replaceChildren(element);

    const marker = new VectorSource();
    const initial = gate?.lat != null && !gate.placeholder ? [gate.lon, gate.lat] : [106.4, 10.4];
    miniMap = new OLMap({ target: picker, layers: [new TileLayer({ source: new OSM() }), new VectorLayer({ source: marker })],
      view: new View({ center: fromLonLat(initial), zoom: gate?.lat != null ? 13 : 9 }) });
    const place = coordinate => { marker.clear(); marker.addFeature(new Feature(new Point(coordinate))); };
    miniMap.on('singleclick', event => {
      const [lon, lat] = toLonLat(event.coordinate);
      latitude.value = lat.toFixed(6); longitude.value = lon.toFixed(6); place(event.coordinate);
    });
    for (const control of [latitude, longitude]) control.addEventListener('change', () => {
      if (latitude.value && longitude.value) { const at = fromLonLat([Number(longitude.value), Number(latitude.value)]); place(at); miniMap.getView().setCenter(at); }
    });

    element.addEventListener('submit', async event => {
      event.preventDefault();
      try {
        const chosen = [...files.files];
        if (chosen.length > 5 || chosen.some(f => f.size > MAX_BYTES)) throw new Error('Tối đa 5 tệp, mỗi tệp không quá 4 MB.');
        const payload = submissionPayload({ gate_id: gate?.gate_id, gate_name: name.value, locality: locality.value, latitude: latitude.value,
          longitude: longitude.value, description: description.value, contact: contact.value });
        send.disabled = true; status.textContent = 'Đang gửi…';
        const made = await requestJSON('/gate-submissions', { method: 'POST', body: payload });
        const failed = [];
        for (const file of chosen) { try { await upload(made.tracking_code, file); } catch (error) { failed.push(`${file.name}: ${error.message}`); } }
        dropMap();
        const code = input('code', { readonly: '' }); code.value = made.tracking_code;
        body.replaceChildren(node('h4', 'Đã ghi nhận, đang chờ duyệt'),
          field('Mã theo dõi (lưu lại ngay: hệ thống không hiện lại)', code),
          ...(failed.length ? [node('p', `Tệp chưa tải được: ${failed.join('; ')}. Mở "Theo dõi hồ sơ" để gửi lại.`)] : []));
      } catch (error) { send.disabled = false; status.textContent = error.message; }
    });
  }

  function tracker() {
    dropMap();
    const element = node('form', undefined, 'filters'); element.noValidate = true;
    const code = input('code', { maxlength: 100, autocomplete: 'off' });
    const go = node('button', 'Xem trạng thái'); go.type = 'submit';
    const output = node('div');
    element.append(field('Mã theo dõi', code), go);
    body.replaceChildren(element, output);
    const render = record => {
      const parts = [node('h4', `${record.fields.gate_name} · ${STATUS_TEXT[record.status]}`), history(record.history),
        node('p', `${record.files.length} tệp đính kèm.`)];
      if (record.status === 'PENDING' || record.status === 'NEEDS_INFO') {
        const note = input('note', { rows: 3, maxlength: 3000 }, 'textarea');
        const file = input('file', { type: 'file', accept: 'image/jpeg,image/png,application/pdf' });
        const add = node('button', 'Gửi bổ sung'); add.type = 'button';
        const message = node('p'); message.setAttribute('role', 'status');
        add.addEventListener('click', async () => {
          try {
            if (!file.files.length && note.value.trim().length < 5) throw new Error('Ghi nội dung bổ sung (từ 5 ký tự) hoặc chọn tệp.');
            if (file.files.length) await upload(code.value.trim(), file.files[0]);
            if (note.value.trim().length >= 5) await requestJSON('/gate-submissions/supplement', { method: 'POST', body: { tracking_code: code.value.trim(), note: note.value.trim() } });
            await load();
          } catch (error) { message.textContent = error.message; }
        });
        parts.push(field('Thông tin bổ sung', note), field('Tệp bổ sung', file), add, message);
      }
      if (record.fields.contact) {
        const forget = node('button', 'Xóa thông tin liên hệ của tôi', 'secondary'); forget.type = 'button';
        forget.addEventListener('click', async () => {
          try { render(await requestJSON('/gate-submissions/forget-contact', { method: 'POST', body: { tracking_code: code.value.trim() } })); }
          catch (error) { forget.textContent = error.message; }
        });
        parts.push(forget);
      }
      output.replaceChildren(...parts);
    };
    async function load() {
      try { render(await requestJSON('/gate-submissions/track', { method: 'POST', body: { tracking_code: code.value.trim() } })); }
      catch (error) { output.replaceChildren(node('p', error.status === 422 || error.status === 404 ? 'Mã không đúng.' : error.message)); }
    }
    element.addEventListener('submit', event => { event.preventDefault(); load(); });
  }

  async function review(queueHost) {
    dropReviewMaps();
    queueHost.replaceChildren(node('p', 'Đang đọc hàng chờ…'));
    try {
      const { items } = await requestJSON('/gate-submissions');
      queueHost.replaceChildren(node('p', `${items.length} hồ sơ.`), ...items.map(record => {
        const box = node('details'); box.append(node('summary', `${record.fields.gate_name} · ${record.fields.locality} · ${STATUS_TEXT[record.status]}`));
        const f = record.fields;
        const coordLine = node('p');
        if (f.latitude != null && f.longitude != null) {
          coordLine.append(document.createTextNode(`Tọa độ đề xuất: ${f.latitude}, ${f.longitude} · `));
          const gmap = node('a', 'Mở trên Google Maps ↗', 'loc-gmap-link');
          gmap.href = googleMapsUrl(f.latitude, f.longitude);
          gmap.target = '_blank';
          gmap.rel = 'noopener';
          coordLine.append(gmap);
        } else {
          coordLine.textContent = 'Không gửi tọa độ.';
        }
        box.append(node('p', f.description), coordLine);
        if (f.latitude != null && f.longitude != null) {
          const mapEl = node('div', undefined, 'gate-review-map');
          mapEl.setAttribute('aria-label', 'Bản đồ vị trí công trình đề xuất');
          box.append(mapEl);
          let mapInstance = null;
          box.addEventListener('toggle', () => {
            if (!box.open) return;
            if (!mapInstance) {
              mapInstance = createLocationMap(mapEl, {
                lat: Number(f.latitude),
                lon: Number(f.longitude),
                zoom: 15,
                interactive: false,
              });
              reviewMaps.push(mapInstance);
            } else {
              mapInstance.updateSize();
            }
          });
        }
        box.append(
          node('p', f.gate_id ? `Bổ sung hồ sơ cho công trình: ${f.gate_name || f.gate_id}` : 'Công trình mới: kiểm tra trùng với danh mục trước khi chấp nhận.'),
          node('p', f.contact ? `Liên hệ: ${f.contact}` : 'Không để lại liên hệ.'), history(record.history));
        for (const file of record.files) {
          const get = node('button', `Tải ${file.name}`, 'text-button'); get.type = 'button';
          get.addEventListener('click', async () => {
            const response = await fetch(`/api/v1/gate-submissions/${record.id}/files/${file.stored}`, { headers: getAuthorizationHeader() });
            if (!response.ok) { get.textContent = `Không tải được (HTTP ${response.status})`; return; }
            const url = URL.createObjectURL(await response.blob()); const anchor = node('a'); anchor.href = url; anchor.download = file.name; anchor.click();
            setTimeout(() => URL.revokeObjectURL(url), 1000);
          });
          box.append(get);
        }
        if (record.status === 'PENDING' || record.status === 'NEEDS_INFO') {
          const note = input('note', { maxlength: 2000 });
          const message = node('p'); message.setAttribute('role', 'status');
          box.append(field('Ghi chú (người gửi đọc được)', note));
          for (const [decision, label] of [['APPROVE', 'Chấp nhận'], ['REQUEST_INFO', 'Yêu cầu bổ sung'], ['REJECT', 'Từ chối']]) {
            const button = node('button', label); button.type = 'button';
            button.addEventListener('click', async () => {
              try { await requestJSON(`/gate-submissions/${record.id}/review`, { method: 'POST', body: { decision, note: note.value.trim() } }); await review(queueHost); }
              catch (error) { message.textContent = error.message; }
            });
            box.append(button);
          }
          box.append(message);
        }
        return box;
      }));
    } catch (error) { queueHost.replaceChildren(node('p', error.message)); }
  }

  let selected = null;
  open.addEventListener('click', () => form(null));
  supplementSelected.addEventListener('click', () => {
    if (selected) return form(selected);
    const select = host.ownerDocument.getElementById('gateSelect');
    const code = select?.value;
    if (!code) return body.replaceChildren(node('p', 'Chọn một cống trong danh mục trước.'));
    return form({ gate_id: code, name: select.selectedOptions[0]?.textContent.replace(/ · (GIS|danh mục lưu trữ)$/, '') });
  });
  follow.addEventListener('click', tracker);
  const onSubmit = event => { selected = event.detail?.gate || null; form(selected); card.scrollIntoView?.({ block: 'start' }); };
  window.addEventListener('workspace:gate-submit', onSubmit);

  if (role === 'INSPECTOR') {
    const queue = node('details'); queue.append(node('summary', 'Hàng chờ duyệt hồ sơ người dân'));
    const queueHost = node('div'); queue.append(queueHost);
    queue.addEventListener('toggle', () => { if (queue.open) review(queueHost); });
    card.append(queue);
  }
  return { destroy() { dropMap(); dropReviewMaps(); window.removeEventListener('workspace:gate-submit', onSubmit); } };
}
