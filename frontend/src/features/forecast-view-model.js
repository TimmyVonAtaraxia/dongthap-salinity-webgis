// Presentation rules for the multi-station research tab. Pure: no DOM, no network. The numbers come from the API unchanged.
export const horizonLabel = h => `D + ${h}`;

export const CONFIG_INFO = {
  M1: { title: 'M1 · Lịch sử & Mùa', detail: 'Độ mặn các ngày trước, chu kỳ mùa' },
  M2: { title: 'M2 · Thêm thủy văn', detail: 'Thêm triều, lưu lượng, mực nước' },
  M3: { title: 'M3 · Thêm khí tượng', detail: 'Thêm gió, khí áp, mưa (ERA5)' },
  M4: { title: 'M4 · Thêm vị trí', detail: 'Thêm vị trí dọc sông và trạm lân cận' },
  M5: { title: 'M5 · Không dùng lịch sử', detail: 'Không cần số đo mặn tại trạm' }
};

// Raw variable code -> business group. Order = display order.
export const MISSING_GROUPS = [
  { key: 'salinity', label: 'Thiếu số đo mặn hiện tại', tone: 'bad', codes: ['y0'] },
  { key: 'hydro', label: 'Thiếu lưu lượng / mực nước', tone: 'warn', codes: ['q1', 'q7', 'wl1', 'wl7'] },
  { key: 'tide', label: 'Thiếu triều', tone: 'warn', codes: ['tide_range', 'tide_max'] },
  { key: 'meteo', label: 'Chờ khí tượng ERA5 (trễ ~5 ngày)', tone: 'wait', codes: ['rain1', 'rain7', 'onshore1', 'along1', 'msl1', 'onshore3', 'along3', 'msl3'] },
  { key: 'spatial', label: 'Thiếu tọa độ tuyến sông', tone: 'muted', codes: ['research_route_and_chainage'] }
];
const GROUP_OF = new Map(MISSING_GROUPS.flatMap(g => g.codes.map(code => [code, g])));

/** Missing variable codes -> business badges in fixed order; unknown codes go to one "other" badge so nothing is dropped. */
export function missingBadges(codes) {
  const list = Array.isArray(codes) ? codes : [];
  const found = new Set(), other = [];
  for (const code of list) { const g = GROUP_OF.get(code); if (g) found.add(g.key); else other.push(code); }
  const badges = MISSING_GROUPS.filter(g => found.has(g.key)).map(({ key, label, tone }) => ({ key, label, tone }));
  if (other.length) badges.push({ key: 'other', label: 'Thiếu biến khác', tone: 'muted' });
  return badges;
}

/** Configs with the same set of badges are merged: [{ configs: ['M2','M3'], badges, codes }]. */
export function missingByConfigBadges(missingByConfig) {
  const merged = new Map();
  for (const [config, codes] of Object.entries(missingByConfig || {})) {
    const list = Array.isArray(codes) ? codes : [];
    const badges = missingBadges(list);
    const signature = badges.map(b => b.key).join('|');
    if (!merged.has(signature)) merged.set(signature, { configs: [], badges, codes: [] });
    const entry = merged.get(signature);
    entry.configs.push(config);
    for (const code of list) if (!entry.codes.includes(code)) entry.codes.push(code);
  }
  return [...merged.values()];
}

/**
 * Release state of one configuration on the issue day, from the blocked-input records.
 * red: needs a source that is published late (ERA5); yellow: waits for the daily bulletin / hydrology load; green: every input present.
 */
export function configStatus(config, records) {
  const lists = (records || []).map(r => r?.missing_by_config?.[config]).filter(Array.isArray);
  const union = new Set(lists.flat());
  const groups = new Set([...union].map(code => GROUP_OF.get(code)?.key).filter(Boolean));
  const ready = lists.filter(l => !l.length).length;
  if (!lists.length) return { tone: 'muted', label: 'Chưa có lần kiểm tra', reason: '', ready: 0, checked: 0 };
  if (!union.size) return { tone: 'ok', label: 'Sẵn sàng', reason: 'Đủ nguồn dữ liệu tại ngày phát', ready, checked: lists.length };
  if (groups.has('meteo')) return { tone: 'bad', label: 'Tạm khóa · Trễ nguồn ERA5', reason: 'ERA5 công bố trễ ~5 ngày', ready, checked: lists.length };
  return { tone: 'wait', label: 'Chờ nạp dữ liệu ngày', reason: 'Thiếu bản tin hoặc số đo ngày phát hành', ready, checked: lists.length };
}

/** Sign of "improvement over persistence" -> tone. */
export function improvementTone(value) {
  if (!Number.isFinite(value)) return 'muted';
  return value > 0 ? 'ok' : value < 0 ? 'bad' : 'muted';
}

const VERDICT_TONE = { PASS: 'ok', EXPERIMENTAL: 'wait', WORSE: 'bad', TOO_FEW: 'muted', NO_TEST: 'muted' };
export const verdictTone = verdict => VERDICT_TONE[verdict] || 'muted';

export const GROUP_TONE = { A: 'ok', B: 'info', C: 'wait', D: 'muted' };

/** % improvement of a model MAE over the persistence MAE of the same rows (positive = better). */
export function improvementOver(mae, baselineMae) {
  if (!Number.isFinite(mae) || !Number.isFinite(baselineMae) || baselineMae === 0) return null;
  return (baselineMae - mae) / baselineMae * 100;
}

export const MODEL_LABEL = { persistence: 'Mức chuẩn cơ sở (Persistence)', RF: 'Random Forest', MLP: 'MLP' };
