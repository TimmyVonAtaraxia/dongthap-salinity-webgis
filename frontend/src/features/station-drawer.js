// Card for the station picked on the map: one big number, one sentence, one chart; other topics stay closed.
import { node } from '../shared/ui.js';
import { chartLegend } from '../shared/chart-legend.js';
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

export function salinityTrend(series, forecast, anchor) {
  const items = salinityItems(series, forecast, anchor).filter(i => Number.isFinite(i.value));
  const now = headline(series, forecast, anchor);
  const current = now.measured?.day === anchor ? now.measured : now.forecast || now.measured;
  if (!current) return { dir: 'none', label: '' };
  const idx = items.findIndex(i => i.x === current.day);
  let ref = null;
  if (idx > 0) ref = items[idx - 1];
  else if (idx >= 0 && idx + 1 < items.length) ref = items[idx + 1];
  if (!ref) return { dir: 'none', label: '' };
  const delta = idx > 0 ? current.value - ref.value : ref.value - current.value;
  if (delta >= 0.15) return { dir: 'up', label: 'Xu hướng tăng ↑' };
  if (delta <= -0.15) return { dir: 'down', label: 'Xu hướng giảm ↓' };
  return { dir: 'flat', label: 'Xu hướng ổn định →' };
}

export function measuredText(day, statistic, today) {
  if (day !== today) return `Đo ngày ${shortDate(day)}`;
  return statistic === 'at_07h' ? 'Đo lúc 07h hôm nay' : 'Đo hôm nay';
}

const SVG_NS = 'http://www.w3.org/2000/svg';

function svgNode(doc, tag, attrs = {}, text = null) {
  const el = doc.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v != null) el.setAttribute(k, String(v));
  }
  if (text != null) el.textContent = text;
  return el;
}

function catmullRomPath(coords, minY, maxY) {
  if (!coords.length) return '';
  if (coords.length === 1) return `M ${coords[0][0].toFixed(1)} ${coords[0][1].toFixed(1)}`;
  const clampY = y => Math.max(minY, Math.min(maxY, y));
  let d = `M ${coords[0][0].toFixed(1)} ${coords[0][1].toFixed(1)}`;
  for (let i = 0; i < coords.length - 1; i += 1) {
    const p0 = coords[Math.max(0, i - 1)];
    const p1 = coords[i];
    const p2 = coords[i + 1];
    const p3 = coords[Math.min(coords.length - 1, i + 2)];
    const c1x = p1[0] + (p2[0] - p0[0]) / 6;
    const c1y = clampY(p1[1] + (p2[1] - p0[1]) / 6);
    const c2x = p2[0] - (p3[0] - p1[0]) / 6;
    const c2y = clampY(p2[1] - (p3[1] - p1[1]) / 6);
    d += ` C ${c1x.toFixed(1)},${c1y.toFixed(1)} ${c2x.toFixed(1)},${c2y.toFixed(1)} ${p2[0].toFixed(1)},${p2[1].toFixed(1)}`;
  }
  return d;
}

export function intradayWaveChart(doc, data, { marks = [] } = {}) {
  const pts = (data?.points || []).filter(p => Number.isFinite(p?.salinity_g_L));
  if (!pts.length) return null;

  const W = 280;
  const H = 124;
  const padL = 30;
  const padR = 10;
  const padT = 10;
  const padB = 20;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;
  const baseBottom = padT + plotH;

  const maxS = Math.max(1.4, Number(data.stage1_peak_g_L) || 0, ...pts.map(p => p.salinity_g_L)) * 1.12;
  const xAt = (p, i) => (Number.isFinite(p.hour)
    ? padL + ((Math.max(1, Math.min(23, p.hour)) - 1) / 22) * plotW
    : padL + (pts.length > 1 ? i / (pts.length - 1) : 0.5) * plotW);
  const yS = val => padT + plotH - (Math.max(0, Math.min(val, maxS)) / maxS) * plotH;

  const svg = svgNode(doc, 'svg', {
    viewBox: `0 0 ${W} ${H}`,
    class: 'drawer-wave-svg',
    role: 'img',
    'aria-label': `Đường sóng mặn 24 giờ ngày ${data.target_day || ''}`,
  });

  const yOne = yS(Math.min(1.0, maxS));
  svg.append(svgNode(doc, 'rect', {
    x: padL,
    y: yOne.toFixed(1),
    width: plotW,
    height: Math.max(0, baseBottom - yOne).toFixed(1),
    fill: 'rgba(8, 123, 128, 0.08)',
  }));

  svg.append(svgNode(doc, 'line', {
    x1: padL,
    y1: baseBottom,
    x2: padL + plotW,
    y2: baseBottom,
    stroke: '#cbd5e1',
    'stroke-width': 1,
  }));

  if (maxS >= 1.0) {
    svg.append(svgNode(doc, 'line', {
      x1: padL,
      y1: yS(1.0).toFixed(1),
      x2: padL + plotW,
      y2: yS(1.0).toFixed(1),
      stroke: '#087b80',
      'stroke-width': 1,
      'stroke-dasharray': '3 3',
    }));
  }

  for (const m of marks) {
    const val = typeof m === 'number' ? m : m?.value;
    if (!Number.isFinite(val) || val <= 0 || val > maxS || Math.abs(val - 1.0) <= 0.05) continue;
    const ym = yS(val).toFixed(1);
    svg.append(svgNode(doc, 'line', {
      x1: padL,
      y1: ym,
      x2: padL + plotW,
      y2: ym,
      class: 'spark-mark',
    }));
  }

  const tidePts = pts.filter(p => Number.isFinite(p.tide_cm));
  if (tidePts.length >= 2) {
    const tMin = Math.min(...tidePts.map(p => p.tide_cm));
    const tMax = Math.max(...tidePts.map(p => p.tide_cm));
    const tSpan = Math.max(10, tMax - tMin);
    const tideCoords = tidePts.map((p, i) => [
      xAt(p, pts.indexOf(p) >= 0 ? pts.indexOf(p) : i),
      padT + plotH - ((p.tide_cm - tMin) / tSpan) * (plotH * 0.72) - plotH * 0.12,
    ]);
    svg.append(svgNode(doc, 'path', {
      d: catmullRomPath(tideCoords, padT, baseBottom),
      fill: 'none',
      stroke: '#94a3b8',
      'stroke-width': 1.2,
      'stroke-dasharray': '3 3',
      opacity: 0.75,
    }));
  }

  const salCoords = pts.map((p, i) => [xAt(p, i), yS(p.salinity_g_L)]);
  const curveD = catmullRomPath(salCoords, padT, baseBottom);
  const firstX = salCoords[0][0].toFixed(1);
  const lastX = salCoords[salCoords.length - 1][0].toFixed(1);
  svg.append(svgNode(doc, 'path', {
    d: `${curveD} L ${lastX},${baseBottom} L ${firstX},${baseBottom} Z`,
    fill: 'rgba(3, 105, 161, 0.10)',
  }));
  svg.append(svgNode(doc, 'path', {
    d: curveD,
    fill: 'none',
    stroke: '#0369a1',
    'stroke-width': 2.2,
    'stroke-linecap': 'round',
  }));

  pts.forEach((p, i) => {
    const [cx, cy] = salCoords[i];
    const color = p.salinity_g_L >= 4 ? '#c34b3d' : p.salinity_g_L >= 1 ? '#9b5c10' : '#087b80';
    const circle = svgNode(doc, 'circle', {
      cx: cx.toFixed(1),
      cy: cy.toFixed(1),
      r: 3.2,
      fill: color,
      stroke: '#ffffff',
      'stroke-width': 1,
    });
    const hh = p.time || `${String(p.hour).padStart(2, '0')}:00`;
    const tideNote = Number.isFinite(p.tide_cm) ? ` · Triều ${(p.tide_cm / 100).toFixed(2)} m` : '';
    circle.append(svgNode(doc, 'title', {}, `${hh}: ${fmtSalinity(p.salinity_g_L)} g/L${tideNote}`));
    svg.append(circle);
  });

  const yLabels = [
    { val: 0, text: '0', y: baseBottom },
    ...(maxS >= 1.25 ? [{ val: 1, text: '1', y: yS(1.0) + 3 }] : []),
    { val: maxS, text: fmtSalinity(maxS), y: padT + 6 },
  ];
  for (const yl of yLabels) {
    svg.append(svgNode(doc, 'text', {
      x: padL - 4,
      y: yl.y.toFixed(1),
      'text-anchor': 'end',
      'font-size': 9,
      fill: '#64748b',
    }, yl.text));
  }

  for (const h of [1, 7, 13, 19, 23]) {
    const x = padL + ((h - 1) / 22) * plotW;
    svg.append(svgNode(doc, 'text', {
      x: x.toFixed(1),
      y: H - 5,
      'text-anchor': h === 1 ? 'start' : h === 23 ? 'end' : 'middle',
      'font-size': 9,
      fill: '#64748b',
    }, `${String(h).padStart(2, '0')}h`));
  }

  return svg;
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
    const hasDashed = items.some(i => i.style === 'dashed');
    const hasHeld = items.some(i => i.style === 'held');
    const legendItems = [
      { kind: 'bar', color: '#0f766e', label: 'Đã đo' },
      ...(hasDashed || !hasHeld ? [{ kind: 'bar', color: '#99d5cf', label: 'Dự báo' }] : []),
      ...(hasHeld ? [{ kind: 'bar-held', color: '#0f766e', fill: '#e6f4f2', label: 'Dự báo giữ số đo cuối' }] : []),
      ...(marks.length ? [{ kind: 'dashed', color: '#b91c1c', label: `Mốc đang chọn (${marks.map(v => fmtSalinity(v)).join(' & ')} g/L)` }] : []),
    ];
    return [chart(barChart, 'Độ mặn (g/L)', items, { format: fmtSalinity, lines: marks }, 'Trạm chưa có số đo trong 7 ngày này.'),
      chartLegend(doc, legendItems)];
  }

  async function tide() {
    if (internal) {
      const hourly = await series({ vars: 'tide_hourly', date_from: anchor, date_to: addDays(anchor, 1), resolution: 'hour' }).catch(() => null);
      const hours = (variableOf(hourly, 'tide_hourly')?.points || []).slice(0, 25).map(p => ({ x: p.time, value: p.value }));
      if (hours.length) {
        return [chart(sparkline, 'Triều 24 giờ (m)', hours, { format: fmtTideMetres, tickLabel: t => `${t.slice(11, 13)}h ${shortDate(t)}` }, 'Chưa có số liệu triều.'),
          chartLegend(doc, [{ kind: 'line', color: '#0f766e', label: 'Mực triều 24 giờ (m)' }])];
      }
    }
    const data = await series({ vars: 'tide_max', date_from: anchor, date_to: addDays(anchor, 6), resolution: 'day' });
    return [chart(barChart, 'Đỉnh triều 7 ngày (m)', week(data, 'tide_max'), { format: fmtTideMetres }, 'Chưa có số liệu triều.'),
      chartLegend(doc, [{ kind: 'bar', color: '#0f766e', label: 'Đỉnh triều ngày (m)' }])];
  }

  async function weather() {
    const data = await series({ vars: 'meteo_precip,meteo_temp', date_from: anchor, date_to: addDays(anchor, 6), resolution: 'day' });
    const one = value => value.toLocaleString('vi-VN', { maximumFractionDigits: 1 });
    return [node('h4', 'Mưa (mm)'), chart(barChart, 'Mưa (mm)', week(data, 'meteo_precip'), { format: one }, 'Chưa có số liệu mưa.'),
      chartLegend(doc, [{ kind: 'bar', color: '#0f766e', label: 'Lượng mưa (mm)' }]),
      node('h4', 'Nhiệt độ (°C)'), chart(sparkline, 'Nhiệt độ (°C)', week(data, 'meteo_temp'), { format: one }, 'Chưa có số liệu nhiệt độ.'),
      chartLegend(doc, [{ kind: 'line', color: '#0f766e', label: 'Nhiệt độ (°C)' }])];
  }

  async function wind() {
    const data = await series({ vars: 'meteo_wind_speed,meteo_wind_dir', date_from: anchor, date_to: addDays(anchor, 6), resolution: 'day' });
    const direction = byDate(variableOf(data, 'meteo_wind_dir'));
    const items = week(data, 'meteo_wind_speed').map(i => ({ ...i, mark: windText(direction.get(i.x)).split(' ')[0] || '' }));
    return [chart(barChart, 'Tốc độ gió (m/s)', items, { format: fmtWind }, 'Chưa có số liệu gió.'),
      chartLegend(doc, [
        { kind: 'bar', color: '#0f766e', label: 'Tốc độ gió (m/s)' },
        { kind: 'mark', symbol: '→', color: '#475569', label: 'Hướng gió thổi tới' },
      ])];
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
    const trend = salinityTrend(data, ahead, anchor);
    head.append(value, node('span', `${when} · ${conclusion(value.dataset.level)}`));
    if (trend.label) {
      const trendEl = node('span', trend.label, 'drawer-trend');
      trendEl.dataset.dir = trend.dir;
      head.append(trendEl);
    }
    const fetchIntraday = async day => {
      if (day) {
        try {
          return await api(`${base}/intraday-forecast?day=${encodeURIComponent(day)}`, { timeoutMs: 60_000 });
        } catch {
          return await api(`${base}/intraday-forecast`, { timeoutMs: 60_000 });
        }
      }
      return api(`${base}/intraday-forecast`, { timeoutMs: 60_000 });
    };

    const intradayWave = async () => {
      const box = node('div', undefined, 'drawer-wave-box');
      const renderWave = res => {
        if (!res || res.status === 'NOT_SUPPORTED' || res.status === 'NOT_AVAILABLE') {
          box.replaceChildren(note(res?.reason || 'Chưa có đường sóng mặn 24 giờ cho trạm này.'));
          return;
        }
        const parts = [];
        const days = Array.isArray(res.available_days) ? res.available_days : [];
        if (days.length) {
          const dayBar = node('div', undefined, 'drawer-wave-days');
          for (const d of days) {
            const btn = node('button', shortDate(d), d === res.target_day ? 'drawer-wave-day is-active' : 'drawer-wave-day');
            btn.type = 'button';
            btn.setAttribute('aria-pressed', d === res.target_day ? 'true' : 'false');
            btn.addEventListener('click', () => {
              if (d === res.target_day) return;
              for (const b of dayBar.querySelectorAll('button')) b.disabled = true;
              api(`${base}/intraday-forecast?day=${encodeURIComponent(d)}`, { timeoutMs: 60_000 })
                .then(next => renderWave(next))
                .catch(err => box.replaceChildren(note(`Chưa tải được sóng mặn ngày ${shortDate(d)}: ${err.message}`)));
            });
            dayBar.append(btn);
          }
          parts.push(dayBar);
        }

        const peakStr = Number.isFinite(res.stage1_peak_g_L) ? `${fmtSalinity(res.stage1_peak_g_L)} g/L` : '—';
        const windowsStr = res.freshwater_windows?.length
          ? res.freshwater_windows.join(', ')
          : 'Không có khung dưới 1 g/L';
        const meta = node('div', undefined, 'drawer-wave-meta');
        meta.append(
          node('span', `Đỉnh mặn: ${peakStr}`),
          node('span', `Giờ nước ngọt (< 1 g/L): ${windowsStr}`),
        );
        parts.push(meta);

        const svg = intradayWaveChart(doc, res, { marks });
        parts.push(svg || note('Chưa có điểm sóng mặn 24 giờ cho ngày này.'));
        const hasExtraMark = marks.some(m => {
          const val = typeof m === 'number' ? m : m?.value;
          return Number.isFinite(val) && val > 0 && Math.abs(val - 1.0) > 0.05;
        });
        parts.push(chartLegend(doc, [
          { kind: 'line', color: '#0369a1', label: 'Độ mặn (2 giờ/lần)' },
          { kind: 'dashed', color: '#94a3b8', label: 'Nhịp triều' },
          { kind: 'area', color: '#087b80', fill: 'rgba(8, 123, 128, 0.14)', label: 'Vùng < 1 g/L' },
          ...(hasExtraMark ? [{ kind: 'dashed', color: '#b91c1c', label: 'Mốc ngưỡng' }] : []),
        ]));
        if (res.honesty_note) parts.push(note(res.honesty_note));
        box.replaceChildren(...parts);
      };

      const initial = await fetchIntraday(anchor);
      renderWave(initial);
      return [box];
    };

    const ec = async () => {
      const items = toEc(salinityItems(data, ahead, anchor));
      const hasForecast = items.some(i => i.style === 'dashed' || i.style === 'held');
      return [chart(sparkline, 'EC 7 ngày (mS/m)', items, { format: fmtEc }, 'Trạm chưa có số đo trong 7 ngày này.'),
        chartLegend(doc, [
          { kind: 'line', color: '#0f766e', label: 'EC đã đo (mS/m)' },
          ...(hasForecast ? [{ kind: 'dashed', color: '#c2410c', label: 'EC dự báo (mS/m)' }] : []),
        ]),
        note('EC càng cao, nước càng mặn (quy đổi từ độ mặn).')];
    };
    root.replaceChildren(head,
      topic('Độ mặn 7 ngày qua và 7 ngày tới', async () => salinity(data, ahead), true),
      topic('Sóng mặn 24 giờ theo con nước', intradayWave),
      topic('Thủy triều', tide), topic('Mưa và nhiệt độ', weather), topic('Gió', wind), topic('EC (độ dẫn điện)', ec));
  }
  load().catch(error => root.replaceChildren(note(`Chưa đọc được số liệu: ${error.message}`)));
  return root;
}
