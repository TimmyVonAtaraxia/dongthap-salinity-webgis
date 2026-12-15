// Pure helpers of the station page: resolution choice, ranges, query and frames. No DOM here so node can test it.
const DAY = 86_400_000;
const utc = day => Date.parse(`${day}T00:00:00Z`);
const iso = ms => new Date(ms).toISOString().slice(0, 10);

export const spanDays = (from, to) => Math.round((utc(to) - utc(from)) / DAY) + 1;

// Same rule as the server (station_page.resolve_resolution); the server's answer is what is shown.
export function chooseResolution(span, hourlyAvailable) {
  if (span <= 2 && hourlyAvailable) return 'hour';
  return span <= 62 ? 'day' : 'week';
}

export function monthRange(yearMonth) {
  const [year, month] = yearMonth.split('-').map(Number);
  return { date_from: `${yearMonth}-01`, date_to: iso(Date.UTC(year, month, 0)) };
}

export function defaultRange(endDay, days = 30) {
  return { date_from: iso(utc(endDay) - (days - 1) * DAY), date_to: endDay };
}

export function effectiveAnchorDate({ requestedDay = null, today = null, stationLast = null, staleAfterDays = 45 } = {}) {
  if (requestedDay) return requestedDay;
  const live = today || stationLast || new Date().toISOString().slice(0, 10);
  if (stationLast && live && stationLast < live && spanDays(stationLast, live) > staleAfterDays) {
    return stationLast;
  }
  return live;
}

export function addDaysIso(dayIso, deltaDays = 0) {
  if (!dayIso || !/^\d{4}-\d{2}-\d{2}$/.test(dayIso)) return dayIso;
  return iso(utc(dayIso) + deltaDays * DAY);
}

export function forecastChartEnd({ anchorToday, liveToday = null, horizonDays = 7 } = {}) {
  if (!anchorToday) return liveToday ? addDaysIso(liveToday, horizonDays) : anchorToday;
  if (liveToday && anchorToday >= liveToday) {
    const horizonEnd = addDaysIso(liveToday, horizonDays);
    return horizonEnd > anchorToday ? horizonEnd : anchorToday;
  }
  return anchorToday;
}

export const csvName = (stationId, from, to, resolution) => `${stationId}_${from}_${to}_${resolution}.csv`;

export const continuousCsvName = (stationId, from, to, resolution) => `${stationId}_${from}_${to}_${resolution}_continuous.csv`;

export function seriesQuery({ vars, from, to, resolution = 'auto', statistic = 'at_07h' }) {
  return new URLSearchParams({ date_from: from, date_to: to, vars: vars.join(','), resolution, statistic }).toString();
}

export function continuousQuery({ from, to, resolution = 'day', statistic = 'at_07h' }) {
  const params = new URLSearchParams({ resolution, statistic });
  if (from) params.set('date_from', from);
  if (to) params.set('date_to', to);
  return params.toString();
}

export function formatWindDir(deg) {
  if (!Number.isFinite(deg)) return '—';
  const dirs = ['B', 'ĐB', 'Đ', 'ĐN', 'N', 'TN', 'T', 'TB'];
  const idx = Math.round((((deg % 360) + 360) % 360) / 45) % 8;
  return `${Math.round(deg)}° (${dirs[idx]})`;
}

export function bucketValueLabel(resolution) {
  if (resolution === 'month') return 'Đỉnh (Max) & TB tháng';
  if (resolution === 'week') return 'Đỉnh (Max) & TB tuần';
  return 'Giá trị ngày';
}

export const PERIOD_PRESETS = {
  year: { id: 'year', label: 'Năm', days: 365, resolution: 'month', stepDays: 365 },
  month: { id: 'month', label: 'Tháng', days: 30, resolution: 'day', stepDays: 30 },
  week: { id: 'week', label: 'Tuần', days: 84, resolution: 'week', stepDays: 84 },
  day: { id: 'day', label: 'Ngày', days: 120, resolution: 'day', stepDays: 30 },
  forecast: { id: 'forecast', label: 'Dự báo', days: 30, resolution: 'day', stepDays: 30 },
};

export function periodRange(periodId, anchorDate) {
  const preset = PERIOD_PRESETS[periodId] || PERIOD_PRESETS.day;
  return { ...defaultRange(anchorDate, preset.days), resolution: preset.resolution };
}

export function shiftRange(from, to, direction, periodId, maxDate = null) {
  const preset = PERIOD_PRESETS[periodId] || PERIOD_PRESETS.day;
  const span = Math.max(1, spanDays(from, to));
  const delta = (direction >= 0 ? 1 : -1) * preset.stepDays * DAY;
  let nextToMs = utc(to) + delta;
  if (maxDate) {
    const maxMs = utc(maxDate);
    if (nextToMs > maxMs) nextToMs = maxMs;
  }
  const nextFromMs = nextToMs - (span - 1) * DAY;
  return { date_from: iso(nextFromMs), date_to: iso(nextToMs) };
}

export function paginateRows(rows, page = 1, pageSize = 25) {
  const list = Array.isArray(rows) ? rows : [];
  const total = list.length;
  const size = Math.max(1, Number(pageSize) || 25);
  const totalPages = Math.max(1, Math.ceil(total / size));
  const safePage = Math.min(totalPages, Math.max(1, Math.floor(Number(page) || 1)));
  const start = (safePage - 1) * size;
  const items = list.slice(start, start + size);
  return {
    items,
    total,
    page: safePage,
    totalPages,
    startIndex: total ? start + 1 : 0,
    endIndex: total ? start + items.length : 0,
  };
}

// One chart frame per physical unit so values of different units never share an axis.
export function unitFrames(variables) {
  const frames = [];
  const withheld = [];
  for (const variable of variables) {
    if (variable.withheld) { withheld.push(variable); continue; }
    const frame = frames.find(f => f.unit === variable.unit);
    if (frame) frame.variables.push(variable); else frames.push({ unit: variable.unit, variables: [variable] });
  }
  return { frames, withheld };
}

// Runs of real values; a day without a value ends the run and is listed as a gap (never plotted as zero).
export function segments(points) {
  const runs = [];
  const gaps = [];
  let current = [];
  for (const point of points) {
    if (point.status === 'OK' && Number.isFinite(point.value)) { current.push({ t: utc(point.time.slice(0, 10)) + (point.time.length > 10 ? Date.parse(`1970-01-01T${point.time.slice(11, 16)}:00Z`) : 0), v: point.value, time: point.time }); continue; }
    if (current.length) { runs.push(current); current = []; }
    gaps.push({ time: point.time, status: point.status });
  }
  if (current.length) runs.push(current);
  return { segments: runs, gaps };
}

// Horizontal pointer ratio [0, 1] over the actual rendered plot rect (ignores SVG letterbox margins).
export function plotPointerRatio(clientX, clientY, plotRect, padX = 12, padY = 8) {
  if (!plotRect || plotRect.width <= 0) return null;
  if (clientX < plotRect.left - padX || clientX > plotRect.right + padX) return null;
  if (clientY < plotRect.top - padY || clientY > plotRect.bottom + padY) return null;
  return Math.min(1, Math.max(0, (clientX - plotRect.left) / plotRect.width));
}
