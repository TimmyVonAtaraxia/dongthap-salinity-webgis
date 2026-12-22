import { sharedJSON } from '../../api.js';
import { node } from '../../shared/ui.js';

const LIMIT = 100;
const plain = text => String(text || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').replace(/đ/gi, 'd').toLowerCase();

/** A placeholder or rejected point is not the position of the structure. */
export const hasPosition = gate => Number.isFinite(gate?.lat) && Number.isFinite(gate?.lon) && !gate.placeholder && !gate.location_rejected;

/** Structures matching every typed word (accents optional), those with a position first. Pure. */
export function matchStructures(gates, text = '') {
  const words = plain(text).split(/\s+/).filter(Boolean);
  return gates.filter(gate => gate.group !== 'REJECTED')
    .filter(gate => { const hay = plain(`${gate.name} ${gate.locality} ${gate.gate_id}`); return words.every(word => hay.includes(word)); })
    .sort((a, b) => Number(hasPosition(b)) - Number(hasPosition(a)) || a.name.localeCompare(b.name, 'vi'));
}

/** Optional link between a field sheet and a structure of the catalogue. */
export function createStructurePicker({ onSelect = () => {}, load: read = () => sharedJSON('/gate-review') } = {}) {
  const element = node('div', undefined, 'wide structure-picker');
  const searchLabel = node('label', 'Tìm cống hoặc công trình');
  const search = node('input'); search.type = 'search'; search.placeholder = 'Gõ tên, xã hoặc mã, ví dụ: vam giong';
  searchLabel.append(search);
  const selectLabel = node('label', 'Cống hoặc công trình (nếu có)');
  const select = node('select'); select.name = 'structure_id';
  selectLabel.append(select);
  const hint = node('p', '', 'subtle'); hint.setAttribute('role', 'status');
  element.append(searchLabel, selectLabel, hint);
  let gates = [], chosen = null, pending = null;

  function option(value, text) { const item = node('option', text); item.value = value; return item; }
  function render() {
    const found = matchStructures(gates, search.value);
    const shown = found.slice(0, LIMIT);
    if (chosen && !shown.includes(chosen)) shown.unshift(chosen);
    select.replaceChildren(option('', 'Không gắn với công trình'), ...shown.map(gate => option(gate.gate_id,
      `${gate.name} · ${gate.locality || 'chưa rõ địa bàn'}${hasPosition(gate) ? '' : ' · chưa có tọa độ'}`)));
    select.value = chosen?.gate_id || '';
    hint.textContent = !gates.length ? '' : !found.length ? 'Không tìm thấy công trình phù hợp.'
      : found.length > LIMIT ? `Có ${found.length} công trình, danh sách hiện ${LIMIT} mục đầu. Gõ thêm để thu hẹp.`
        : `Có ${found.length} công trình phù hợp.`;
  }
  function load() {
    pending ||= Promise.resolve().then(read).then(data => { gates = data.gates || []; render(); })
      .catch(error => { pending = null; hint.textContent = `Chưa đọc được danh mục công trình: ${error.message}. Vẫn gửi phiếu được bằng tọa độ.`; });
    return pending;
  }
  search.addEventListener('input', render);
  search.addEventListener('focus', load);
  // Enter in the search box must not send the sheet
  search.addEventListener('keydown', event => { if (event.key === 'Enter') event.preventDefault(); });
  select.addEventListener('focus', load);
  select.addEventListener('change', () => {
    chosen = gates.find(gate => gate.gate_id === select.value) || null;
    onSelect(chosen);
  });
  render();
  return { element, load, value: () => chosen?.gate_id || null };
}
