// Card for the station picked on the map: one big number, one sentence, one chart; other topics stay closed.
import { node } from '../shared/ui.js';
import { sparkline, barChart } from '../shared/sparkline.js';
import { addDays } from '../shared/day-label.js';
import { fmtSalinity, fmtEc, fmtTideMetres, fmtWind, windText } from '../shared/format.js';

const shortDate = iso => `${iso.slice(8, 10)}/${iso.slice(5, 7)}`;
const byDate = variable => new Map((variable?.points || []).filter(p => p.status === 'OK' || p.value != null)
  .map(p => [String(p.time || p.date || p.period).slice(0, 10), p.value]));
const variableOf = (series, id) => series?.variables?.find(v => v.id === id);

// Seven measured days, then the run's forecast days. Viewing a day after the issue date keeps the whole forecast;
// a day before it is history and gets no forecast from today's run.
export function salinityItems(series, forecast, anchor) {
  const measured = byDate(variableOf(series, 'salinity'));
  const ahead = Boolean(forecast?.origin && anchor >= forecast.origin);
  const end = ahead ? forecast.origin : anchor;
  const items = Array.from({ length: 7 }, (_, i) => addDays(end, i - 6))
    .map(day => ({ x: day, value: measured.get(day) ?? null, style: 'solid' }));
  if (ahead) {
    for (const d of forecast.days || []) {
      if (d.date > end) items.push({ x: d.date, value: d.value, style: d.source === 'PERSISTENCE' ? 'held' : 'dashed' });
    }
  }
  while (items.length && !Number.isFinite(items[0].value)) items.shift();
  return items;
}

const toEc = items => items.map(i => ({ ...i, value: Number.isFinite(i.value) ? i.value / 0.0064 : null }));

/** Newest measured value up to the viewed day, and the forecast for that day or the next one. */
export function headline(series, forecast, anchor) {
  const items = salinityItems(series, forecast, anchor);
  const measured = items.filter(i => i.style === 'solid' && i.x <= anchor && Number.isFinite(i.value)).at(-1) || null;
  const usable = forecast?.origin && anchor >= forecast.origin ? forecast.days || [] : [];
  const next = usable.find(d => d.date >= anchor && Number.isFinite(d.value));
  return { measured: measured && { day: measured.x, value: measured.value }, forecast: next ? { day: next.date, value: next.value } : null };
}

export const conclusion = level => ({ safe: 'Chưa mặn', caution: 'Đã nhiễm mặn', risk: 'Mặn cao' })[level] || 'Chưa đủ dữ liệu';

export function measuredText(day, statistic, today) {
  if (day !== today) return `Đo ngày ${shortDate(day)}`;
  return statistic === 'at_07h' ? 'Đo lúc 07h hôm nay' : 'Đo hôm nay';
}

export function createStationDrawer({ api, stationId, anchor, statistic, internal, level = () => 'unknown', marks = [], doc = document }) {
  const root = node('div', undefined, 'drawer-charts');
  const note = text => node('p', text, 'drawer-note');
  root.append(note('Đang tải…'));
  const base = `/station-research/stations/${encodeURIComponent(stationId)}`;
  const series = params => api(`${base}/series?${new URLSearchParams({ statistic, ...params })}`, { timeoutMs: 60_000 });
  const chart = (draw, title, items, options, empty) => draw(doc, items, { label: title, tickLabel: shortDate, ...options }) || note(empty);
  const week = (data, id, offset = 0) => {
    const values = byDate(variableOf(data, id));
    return Array.from({ length: 7 }, (_, i) => addDays(anchor, i + offset)).map(x => ({ x, value: values.get(x) ?? null }));
  };

  // Closed topics ask the server only when first opened; the shared `name` keeps one open at a time.
  function topic(title, build, open = false) {
    const details = node('details', undefined, 'drawer-topic');
    details.name = `drawer-${stationId}`;
    const body = node('div');
    details.append(node('summary', title), body);
    let loaded = false;
    const load = () => {
      if (loaded || !details.open) return;
      loaded = true;
      body.replaceChildren(note('Đang tải…'));
      build().then(parts => body.replaceChildren(...parts))
        .catch(error => { loaded = false; body.replaceChildren(note(`Chưa đọc được số liệu: ${error.message}`)); });
    };
    details.addEventListener('toggle', load);
    if (open) { details.open = true; load(); }
    return details;
  }

  function salinity(data, ahead) {
    const items = salinityItems(data, ahead, anchor);
    const parts = [chart(barChart, 'Độ mặn (g/L)', items, { format: fmtSalinity, lines: marks }, 'Trạm chưa có số đo trong 7 ngày này.'),
      note('Cột đậm: đã đo. Cột nhạt: dự báo. Vạch đứt: mốc đang chọn.')];
    if (items.some(i => i.style === 'held')) parts.push(note('Cột viền đứt: dự báo đang giữ số đo cuối.'));
    return parts;
  }

  async function tide() {
    if (internal) {
      const hourly = await series({ vars: 'tide_hourly', date_from: anchor, date_to: addDays(anchor, 1), resolution: 'hour' }).catch(() => null);
      const hours = (variableOf(hourly, 'tide_hourly')?.points || []).slice(0, 25).map(p => ({ x: p.time, value: p.value }));
      if (hours.length) {
        return [chart(sparkline, 'Triều 24 giờ (m)', hours, { format: fmtTideMetres, tickLabel: t => `${t.slice(11, 13)}h ${shortDate(t)}` }, 'Chưa có số liệu triều.')];
      }
    }
    const data = await series({ vars: 'tide_max', date_from: anchor, date_to: addDays(anchor, 6), resolution: 'day' });
    return [chart(barChart, 'Đỉnh triều 7 ngày (m)', week(data, 'tide_max'), { format: fmtTideMetres }, 'Chưa có số liệu triều.')];
  }

  async function weather() {
    const data = await series({ vars: 'meteo_precip,meteo_temp', date_from: anchor, date_to: addDays(anchor, 6), resolution: 'day' });
    const one = value => value.toLocaleString('vi-VN', { maximumFractionDigits: 1 });
    return [node('h4', 'Mưa (mm)'), chart(barChart, 'Mưa (mm)', week(data, 'meteo_precip'), { format: one }, 'Chưa có số liệu mưa.'),
      node('h4', 'Nhiệt độ (°C)'), chart(sparkline, 'Nhiệt độ (°C)', week(data, 'meteo_temp'), { format: one }, 'Chưa có số liệu nhiệt độ.')];
  }

  async function wind() {
    const data = await series({ vars: 'meteo_wind_speed,meteo_wind_dir', date_from: anchor, date_to: addDays(anchor, 6), resolution: 'day' });
    const direction = byDate(variableOf(data, 'meteo_wind_dir'));
    const items = week(data, 'meteo_wind_speed').map(i => ({ ...i, mark: windText(direction.get(i.x)).split(' ')[0] || '' }));
    return [chart(barChart, 'Tốc độ gió (m/s)', items, { format: fmtWind }, 'Chưa có số liệu gió.'),
      note('Mũi tên chỉ hướng gió thổi tới.')];
  }

  async function load() {
    const [data, ahead] = await Promise.all([
      series({ vars: 'salinity', date_from: addDays(anchor, -20), date_to: addDays(anchor, 6), resolution: 'day' }),
      api(`${base}/forecast7`, { timeoutMs: 60_000 }).catch(() => null),
    ]);
    const now = headline(data, ahead, anchor);
    const current = now.measured?.day === anchor ? now.measured : now.forecast || now.measured;
    const head = node('div', undefined, 'drawer-big');
    const value = node('strong', current ? `${fmtSalinity(current.value)} g/L` : '—', 'map-reading-value');
    value.dataset.level = current ? level(current.value) : 'unknown';
    const when = !current ? 'Chưa có số đo'
      : current === now.measured ? measuredText(current.day, statistic, anchor) : `Dự báo ngày ${shortDate(current.day)}`;
    head.append(value, node('span', `${when} · ${conclusion(value.dataset.level)}`));
    const ec = async () => [chart(sparkline, 'EC 7 ngày (mS/m)', toEc(salinityItems(data, ahead, anchor)), { format: fmtEc }, 'Trạm chưa có số đo trong 7 ngày này.'),
      note('EC càng cao, nước càng mặn. EC quy đổi từ độ mặn.')];
    root.replaceChildren(head,
      topic('Độ mặn 7 ngày qua và 7 ngày tới', async () => salinity(data, ahead), true),
      topic('Thủy triều', tide), topic('Mưa và nhiệt độ', weather), topic('Gió', wind), topic('EC (độ dẫn điện)', ec));
  }
  load().catch(error => root.replaceChildren(note(`Chưa đọc được số liệu: ${error.message}`)));
  return root;
}
