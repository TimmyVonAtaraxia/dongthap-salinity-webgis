// Card for the station picked on the map: measured and forecast, one salinity chart with the tide, one weather line.
import { node } from '../shared/ui.js';
import { sparkline } from '../shared/sparkline.js';
import { addDays } from '../shared/day-label.js';
import { fmtSalinity, fmtEc, fmtTideMetres, windText } from '../shared/format.js';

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

export function createStationDrawer({ api, stationId, anchor, statistic, internal, unit = 'salinity', level = () => 'unknown', doc = document }) {
  const root = node('div', undefined, 'drawer-charts');
  const note = text => node('p', text, 'drawer-note');
  root.append(note('Đang tải…'));
  const base = `/station-research/stations/${encodeURIComponent(stationId)}`;
  const series = params => api(`${base}/series?${new URLSearchParams({ statistic, ...params })}`, { timeoutMs: 60_000 });
  const ec = unit === 'ec';
  const show = value => ec ? `${fmtEc(value / 0.0064)} mS/m` : `${fmtSalinity(value)} g/L`;
  const chart = (title, items, options, empty) => {
    const svg = sparkline(doc, items, { label: title, tickLabel: shortDate, ...options });
    return [node('h4', title), svg || note(empty)];
  };
  const big = (title, entry) => {
    const box = node('div', undefined, 'drawer-big');
    const value = node('strong', entry ? show(entry.value) : '—', 'map-reading-value');
    value.dataset.level = entry ? level(entry.value) : 'unknown';
    box.append(node('span', entry ? `${title} ${shortDate(entry.day)}` : title), value);
    return box;
  };

  async function load() {
    const vars = `salinity,tide_max,meteo_temp,meteo_precip,meteo_wind_speed,meteo_wind_dir${internal ? ',q_kratie,wl_tanchau' : ''}`;
    const [data, ahead, hourly] = await Promise.all([
      series({ vars, date_from: addDays(anchor, -20), date_to: addDays(anchor, 6), resolution: 'day' }),
      api(`${base}/forecast7`, { timeoutMs: 60_000 }).catch(() => null),
      internal ? series({ vars: 'tide_hourly', date_from: anchor, date_to: addDays(anchor, 1), resolution: 'hour' }).catch(() => null) : null,
    ]);
    const now = headline(data, ahead, anchor);
    const duo = node('div', undefined, 'drawer-duo'); duo.append(big('Thực đo', now.measured), big('Dự báo', now.forecast));
    const items = salinityItems(data, ahead, anchor);
    const out = [duo, ...chart(ec ? 'Độ mặn (EC, mS/m)' : 'Độ mặn (g/L)', ec ? toEc(items) : items,
      { format: ec ? fmtEc : fmtSalinity }, 'Trạm chưa có số đo trong 7 ngày này.')];
    if (items.some(i => i.style !== 'solid')) {
      out.push(note(`Nét liền: đã đo. Nét đứt: dự báo.${items.some(i => i.style === 'held') ? ' Chấm rỗng: giữ số đo cuối.' : ''}`));
    }
    const hours = (variableOf(hourly, 'tide_hourly')?.points || []).slice(0, 25).map(p => ({ x: p.time, value: p.value }));
    out.push(...(hours.length
      ? chart('Triều 24 giờ (m)', hours, { format: fmtTideMetres, tickLabel: t => `${t.slice(11, 13)}h ${shortDate(t)}` }, 'Chưa có số liệu triều.')
      : chart('Đỉnh triều 7 ngày (m)', Array.from({ length: 7 }, (_, i) => addDays(anchor, i)).map(day => ({ x: day, value: byDate(variableOf(data, 'tide_max')).get(day) ?? null })),
        { format: fmtTideMetres }, 'Chưa có số liệu triều.')));
    const on = id => byDate(variableOf(data, id)).get(anchor);
    const one = value => value.toLocaleString('vi-VN', { maximumFractionDigits: 1 });
    const parts = [
      Number.isFinite(on('tide_max')) && `Đỉnh triều ${one(on('tide_max') / 100)} m`,
      Number.isFinite(on('meteo_precip')) && `Mưa ${one(on('meteo_precip'))} mm`,
      Number.isFinite(on('meteo_temp')) && `${one(on('meteo_temp'))} °C`,
      windText(on('meteo_wind_dir'), on('meteo_wind_speed')),
    ].filter(Boolean);
    if (parts.length) out.push(node('p', parts.join(' · '), 'drawer-weather'));
    if (internal) {
      const latest = id => [...byDate(variableOf(data, id))].filter(([day, value]) => day <= anchor && Number.isFinite(value)).sort().at(-1);
      const staff = [['q_kratie', 'Lưu lượng Kratie', 'm³/s'], ['wl_tanchau', 'Mực nước Tân Châu', 'm']].flatMap(([id, label, u]) => {
        const found = latest(id);
        return found ? [node('p', `${label} ${shortDate(found[0])}: ${found[1].toLocaleString('vi-VN', { maximumFractionDigits: 2 })} ${u}`, 'drawer-note')] : [];
      });
      if (staff.length) out.push(node('h4', 'Cán bộ'), ...staff);
    }
    root.replaceChildren(...out);
  }
  load().catch(error => root.replaceChildren(note(`Chưa đọc được số liệu: ${error.message}`)));
  return root;
}
