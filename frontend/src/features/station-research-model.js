// Pure helpers of the research catalogue (tested without a map or a DOM).
export const CAPABILITY_TEXT = {
  A: 'hiển thị danh tính', B: 'hiển thị vị trí đại diện', C: 'tra cứu quan trắc', D: 'nghiên cứu không gian',
  E: 'làm neo nội suy (nghiên cứu)', F: 'có mô hình nghiệp vụ trong registry hiện hành', G: 'đủ thông tin xét vận hành cống',
};
export const STATISTIC_TEXT = {
  fixed_time_07h: 'Lúc 07h', tidal_peak_am: 'Đỉnh triều sáng', tidal_peak_pm: 'Đỉnh triều chiều', max_to_morning: 'Cao nhất tính tới sáng',
  period_max: 'Cực đại theo kỳ', monthly_sample: 'Mẫu tháng', instantaneous_2hourly: 'Đo 2 giờ', daily_max_derived_from_2hourly: 'Cực đại ngày (dẫn xuất)', app_daily_max: 'Cực đại ngày theo app ĐBSCL V2 (chưa xác minh)', campaign_sample: 'Mẫu đợt khảo sát', app_instant: 'Số đọc tức thời (app MEKONG)',
};
// largest step, in hours, still drawn as a continuous line for each kind of series
const MAX_STEP_HOURS = { instantaneous_2hourly: 2.5, monthly_sample: 45 * 24, period_max: 0, app_daily_max: 26, campaign_sample: 0, app_instant: 26 };

const plain = value => String(value || '').normalize('NFD').replace(/[̀-ͯ]/g, '').replace(/đ/g, 'd').replace(/Đ/g, 'D').toLowerCase();

export function stationMatches(station, { scope = 'all', branch = '', text = '' } = {}) {
  if (scope === 'dongthap' && station.location && station.location.province === 'OUTSIDE') return false;
  // without a coordinate the province is unknown: keep the station on the river systems of the new Dong Thap only
  // points without coordinates whose source lists them under Đồng Tháp / Tiền Giang (both in the new Đồng Tháp) stay in scope
  const listedInProvince = /Đồng Tháp|Tiền Giang/.test(station.province_doc || '');
  if (scope === 'dongthap' && !station.location && !listedInProvince && !['Sông Tiền', 'Cửa Tiểu', 'Cửa Đại', ''].includes(station.branch)) return false;
  if (branch && station.branch !== branch) return false;
  return !text || plain(`${station.name} ${station.station_id}`).includes(plain(text));
}

/** Map counter line, computed from the data of the view: markers shown and the anchors of the selected day. Pure. */
export function mapCounts(all, shown, frame) {
  const placed = shown.filter(s => s.location).length;
  let text = `${placed} trạm hiển thị`;
  if (!frame?.observation_date || !Array.isArray(frame.daily_station_observations)) return `${text} · chế độ tháng (chọn "Ngày" để xem neo)`;
  const anchors = (frame.routes || []).reduce((sum, r) => sum + (r.n_anchors || 0), 0);
  const c = frame.counts || { observed_anchors: anchors, model_anchors: 0, total_anchors: anchors, observed_stations: frame.daily_station_observations.length, model_stations: 0 };
  text += ` · ${c.observed_anchors} neo thực đo · ${c.model_anchors} neo mô hình · ${c.total_anchors} neo nội suy`;
  return `${text} · ${c.observed_stations} trạm có thực đo, ${c.model_stations} có giá trị mô hình`;
}

// source times come as HH:MM or HH:MM:SS; anything else counts as the start of the day
const clock = value => /^\d{2}:\d{2}/.exec(value || '')?.[0] || '00:00';
const stamp = row => Date.parse(`${row.day}T${clock(row.observation_time_local)}:00Z`);

export function splitSeries(items) {
  const useEc = items.every(r => Number.isFinite(r.value_ec_mS_m_in_ec_unified));
  const unit = useEc ? 'mS/m' : items[0]?.unit_native || '';
  const points = items.map(r => ({ t: stamp(r), v: useEc ? r.value_ec_mS_m_in_ec_unified : r.value_native, statistic: r.statistic }))
    .filter(p => Number.isFinite(p.t) && Number.isFinite(p.v)).sort((a, b) => a.t - b.t);
  const segments = [];
  for (const point of points) {
    const last = segments.at(-1)?.at(-1);
    const limit = MAX_STEP_HOURS[point.statistic] ?? 36;
    if (last && last.statistic === point.statistic && (point.t - last.t) / 3_600_000 <= limit) segments.at(-1).push(point);
    else segments.push([point]);
  }
  return { segments, unit };
}

export function seriesChart(doc, segments, unit) {
  const ns = 'http://www.w3.org/2000/svg';
  const svg = doc.createElementNS(ns, 'svg');
  const all = segments.flat();
  const [t0, t1] = [Math.min(...all.map(p => p.t)), Math.max(...all.map(p => p.t))];
  const top = Math.max(...all.map(p => p.v), 1e-9);
  const x = t => 30 + (t1 === t0 ? 0.5 : (t - t0) / (t1 - t0)) * 300;
  const y = v => 110 - (v / top) * 100;
  svg.setAttribute('viewBox', '0 0 340 128'); svg.setAttribute('class', 'research-chart'); svg.setAttribute('role', 'img');
  svg.setAttribute('aria-label', `Chuỗi ${all.length} quan trắc, ${segments.length} đoạn rời, cao nhất ${top.toFixed(1)} ${unit}`);
  const add = (tag, attributes, text) => {
    const element = doc.createElementNS(ns, tag);
    for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
    if (text) element.textContent = text;
    svg.append(element);
  };
  add('line', { x1: 30, y1: 110, x2: 330, y2: 110, stroke: '#94a3b8' });
  add('text', { x: 2, y: 12, 'font-size': 8 }, `${top.toFixed(top < 10 ? 2 : 0)} ${unit}`);
  add('text', { x: 30, y: 122, 'font-size': 8 }, new Date(t0).toISOString().slice(0, 10));
  add('text', { x: 330, y: 122, 'font-size': 8, 'text-anchor': 'end' }, new Date(t1).toISOString().slice(0, 10));
  for (const segment of segments) {
    if (segment.length > 1) add('polyline', { fill: 'none', stroke: '#0d9488', 'stroke-width': 0.8, points: segment.map(p => `${x(p.t).toFixed(2)},${y(p.v).toFixed(2)}`).join(' ') });
    else add('circle', { cx: x(segment[0].t).toFixed(2), cy: y(segment[0].v).toFixed(2), r: 0.9, fill: '#0d9488' });
  }
  return svg;
}

// Series explorer: each series keeps its own resolution; a line is never drawn across a missing step.
const STEP_HOURS = { '2h': 2.5, hourly: 1.5, daily: 36, daily_mean: 36 };

export function splitByGap(points, resolution) {
  const limit = (STEP_HOURS[resolution] ?? 36) * 3_600_000;
  const segments = [];
  let previous = null;
  for (const [stamp, value] of points) {
    const t = Date.parse(stamp.length > 10 ? `${stamp}:00Z` : `${stamp}T00:00:00Z`);
    if (!Number.isFinite(t) || !Number.isFinite(value)) continue;
    if (previous === null || t - previous > limit) segments.push([]);
    segments.at(-1).push({ t, v: value });
    previous = t;
  }
  return segments;
}

export const seasonRange = year => ({ date_from: `${year}-01-01`, date_to: `${year}-07-31` });
