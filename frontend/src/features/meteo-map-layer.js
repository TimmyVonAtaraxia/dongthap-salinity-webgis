import Feature from 'ol/Feature.js';
import Point from 'ol/geom/Point.js';
import VectorLayer from 'ol/layer/Vector.js';
import VectorSource from 'ol/source/Vector.js';
import { Fill, Icon, RegularShape, Stroke, Style, Text } from 'ol/style.js';
import { fromLonLat } from 'ol/proj.js';
import { createRequestGate } from '../api.js';
import { workspaceAPI } from '../shared/workspace-api.js';
import { node } from '../shared/ui.js';

export const MAP_METEO_CODES = new Set(['TAN_CHAU', 'MY_THUAN', 'MY_THO', 'CUA_TIEU_OFFSHORE']);

const SHORT_NAMES = {
  CUA_TIEU_OFFSHORE: 'Cửa Tiểu',
  MY_THO: 'Mỹ Tho',
  MY_THUAN: 'Mỹ Thuận',
  TAN_CHAU: 'Tân Châu',
};

const fmt = (value, digits = 1) => Number(value).toLocaleString('vi-VN', { maximumFractionDigits: digits });
const signed = (value, digits = 1) => `${value >= 0 ? '+' : ''}${fmt(value, digits)}`;

export function formatMeteoMarkerLabel(station) {
  const name = SHORT_NAMES[station.station_code] || station.station_name || station.station_code;
  if (station.axis_role === 'OFFSHORE') {
    const parts = [name];
    if (Number.isFinite(station.onshore_ms)) parts.push(`gió ${signed(station.onshore_ms)} m/s`);
    else if (Number.isFinite(station.wind_speed_max_ms)) parts.push(`gió ${fmt(station.wind_speed_max_ms)} m/s`);
    if (Number.isFinite(station.msl_pressure_mean_hpa)) parts.push(`${fmt(station.msl_pressure_mean_hpa, 0)} hPa`);
    if (parts.length === 1 && Number.isFinite(station.temp_mean_c)) parts.push(`${fmt(station.temp_mean_c)}°C`);
    return parts.join(' · ');
  }
  const parts = [name];
  if (Number.isFinite(station.temp_mean_c)) parts.push(`${fmt(station.temp_mean_c)}°C`);
  if (Number.isFinite(station.wind_speed_mean_ms)) parts.push(`${fmt(station.wind_speed_mean_ms)} m/s`);
  if (Number.isFinite(station.precip_sum_mm) && station.precip_sum_mm > 0) parts.push(`${fmt(station.precip_sum_mm)} mm`);
  return parts.join(' · ');
}

const COMPASS_VI = ['Bắc', 'Đông Bắc', 'Đông', 'Đông Nam', 'Nam', 'Tây Nam', 'Tây', 'Tây Bắc'];

export function stationWindVisual(station) {
  if (!station) return null;
  const u = station.wind_u_ms, v = station.wind_v_ms;
  const hasUV = Number.isFinite(u) && Number.isFinite(v) && Math.hypot(u, v) > 1e-6;
  const dirFrom = Number.isFinite(station.wind_dir_dominant_deg) ? station.wind_dir_dominant_deg : null;
  let towardRad = null;
  if (hasUV) towardRad = Math.atan2(u, v);
  else if (dirFrom != null) towardRad = (((dirFrom + 180) % 360) + 360) % 360 * Math.PI / 180;
  else return null;
  const speed = Number.isFinite(station.wind_speed_mean_ms) ? station.wind_speed_mean_ms : (hasUV ? Math.hypot(u, v) : null);
  const color = Number.isFinite(speed) && speed > 6 ? '#ef4444' : Number.isFinite(speed) && speed >= 3 ? '#f59e0b' : '#38bdf8';
  return { speed, towardRad, color };
}

export function describeWind(summary) {
  if (!summary) return null;
  const u = summary.wind_u_ms, v = summary.wind_v_ms;
  const hasUV = Number.isFinite(u) && Number.isFinite(v);
  const speed = Number.isFinite(summary.wind_speed_ms) ? summary.wind_speed_ms : (hasUV ? Math.hypot(u, v) : null);
  let fromDeg = Number.isFinite(summary.wind_dir_from_deg) ? summary.wind_dir_from_deg : null;
  let towardDeg = null;
  if (hasUV && Math.hypot(u, v) > 1e-6) {
    towardDeg = (Math.atan2(u, v) * 180 / Math.PI + 360) % 360;
    if (fromDeg == null) fromDeg = (towardDeg + 180) % 360;
  } else if (fromDeg != null) {
    towardDeg = (fromDeg + 180) % 360;
  }
  if (speed == null && fromDeg == null && !Number.isFinite(summary.wind_onshore_ms)) return null;
  const fromName = fromDeg != null ? COMPASS_VI[Math.round(((fromDeg % 360) + 360) % 360 / 45) % 8] : null;
  const onshore = summary.wind_onshore_ms;
  const impact = !Number.isFinite(onshore) ? ''
    : onshore >= 2.0 ? `đẩy mạnh vào bờ ${signed(onshore)} m/s`
    : onshore > 0.3 ? `đẩy nhẹ vào bờ ${signed(onshore)} m/s`
    : onshore < -0.3 ? `thổi ra biển ${signed(onshore)} m/s`
    : `nhẹ / dọc bờ ${signed(onshore)} m/s`;
  const parts = [];
  if (fromName) parts.push(`Gió ${fromName}`);
  if (speed != null) parts.push(`${fmt(speed)} m/s`);
  const label = `${parts.join(' · ') || 'Gió'}${impact ? ` (${impact})` : ''}`;
  return { label, towardHeadingDeg: towardDeg };
}

export function formatMeteoStripText(payload) {
  if (!payload || payload.status !== 'AVAILABLE') return '';
  const s = payload.summary || {};
  const parts = [`Khí tượng ${payload.date}`];
  const wind = describeWind(s);
  if (wind) parts.push(`Cửa Tiểu: ${wind.label}${Number.isFinite(s.msl_hpa) ? `, ${fmt(s.msl_hpa, 0)} hPa` : ''}`);
  else if (Number.isFinite(s.msl_hpa)) parts.push(`Cửa Tiểu: ${fmt(s.msl_hpa, 0)} hPa`);
  const land = [];
  if (Number.isFinite(s.temp_c)) land.push(`${fmt(s.temp_c)}°C`);
  if (Number.isFinite(s.rain_mm)) land.push(`mưa ${fmt(s.rain_mm)} mm`);
  if (land.length) parts.push(`Mỹ Tho: ${land.join(', ')}`);
  if (s.source_label) parts.push(s.source_label);
  return parts.join(' · ');
}

export function dailyWindForParticles(payload) {
  if (!payload || payload.status !== 'AVAILABLE') return null;
  const s = payload.summary || (payload.stations || []).find(st => st.station_code === 'CUA_TIEU_OFFSHORE');
  if (!s) return null;
  const u = s.wind_u_ms, v = s.wind_v_ms;
  if (Number.isFinite(u) && Number.isFinite(v)) {
    return {
      available: true,
      u10: u,
      v10: v,
      speed_ms: Number.isFinite(s.wind_speed_ms) ? s.wind_speed_ms : Math.hypot(u, v),
      direction_from_deg: s.wind_dir_from_deg,
      source_label: s.source_label,
    };
  }
  if (Number.isFinite(s.wind_speed_ms) && Number.isFinite(s.wind_dir_from_deg)) {
    return {
      available: true,
      speed_ms: s.wind_speed_ms,
      direction_from_deg: s.wind_dir_from_deg,
      source_label: s.source_label,
    };
  }
  return null;
}

export function createMeteoMapLayer(map, scene, { api = workspaceAPI, onData } = {}) {
  const source = new VectorSource();
  const layer = new VectorLayer({ source, zIndex: 18, visible: true, declutter: true });
  map.addLayer(layer);

  const styles = new Map();
  const requests = createRequestGate();
  let visible = true;
  let windVisible = true;
  let loadedDay = null;
  let stripText = '';
  let currentPayload = null;

  const strip = node('div', undefined, 'map-meteo-strip');
  strip.id = 'mapMeteoStrip';
  strip.setAttribute('role', 'status');
  strip.hidden = true;
  const arrowEl = node('span', '↑', 'map-meteo-arrow');
  arrowEl.setAttribute('aria-hidden', 'true');
  arrowEl.hidden = true;
  const textEl = node('span', '', 'map-meteo-text');
  const keyEl = node('span', undefined, 'map-meteo-wind-key');
  for (const [cls, txt] of [['wk-low', '<3'], ['wk-mid', '3–6'], ['wk-high', '>6 m/s']]) {
    const item = node('span', undefined, 'wk-item');
    item.append(node('i', undefined, cls), txt);
    keyEl.append(item);
  }
  strip.append(arrowEl, textEl, keyEl);

  const detailCard = node('aside', undefined, 'meteo-detail-card');
  detailCard.setAttribute('aria-label', 'Thông số khí tượng tại điểm');
  detailCard.hidden = true;
  scene?.append(strip, detailCard);

  const iconSrcCache = new Map();
  function arrowIconSrc(color) {
    if (!iconSrcCache.has(color)) {
      const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24"><path d="M12 2L19 19L12 15L5 19Z" fill="${color}" stroke="#082f49" stroke-width="2" stroke-linejoin="round"/></svg>`;
      iconSrcCache.set(color, `data:image/svg+xml;utf8,${encodeURIComponent(svg)}`);
    }
    return iconSrcCache.get(color);
  }

  function styleFor(label, visual) {
    const rotKey = visual ? `${visual.color}:${visual.towardRad.toFixed(2)}` : 'diamond';
    const cacheKey = `${label}|${rotKey}`;
    if (!styles.has(cacheKey)) {
      styles.set(cacheKey, new Style({
        image: visual
          ? new Icon({
              src: arrowIconSrc(visual.color),
              rotation: visual.towardRad,
              rotateWithView: true,
              scale: 1.05,
            })
          : new RegularShape({
              points: 4,
              angle: 0,
              radius: 7,
              fill: new Fill({ color: '#0284c7' }),
              stroke: new Stroke({ color: '#ffffff', width: 2 }),
            }),
        text: new Text({
          text: label,
          font: '600 11px "Be Vietnam Pro", system-ui, sans-serif',
          offsetY: -22,
          fill: new Fill({ color: '#0f2937' }),
          backgroundFill: new Fill({ color: 'rgba(255, 255, 255, 0.90)' }),
          backgroundStroke: new Stroke({ color: 'rgba(15, 41, 55, 0.22)', width: 1 }),
          padding: [2, 6, 2, 6],
          overflow: false,
        }),
      }));
    }
    return styles.get(cacheKey);
  }

  function renderFeatures(payload) {
    source.clear();
    if (!payload || payload.status !== 'AVAILABLE') return;
    for (const station of payload.stations || []) {
      if (!MAP_METEO_CODES.has(station.station_code)) continue;
      if (!Number.isFinite(station.lon) || !Number.isFinite(station.lat)) continue;
      const feature = new Feature({
        geometry: new Point(fromLonLat([station.lon, station.lat])),
        meteoStation: station,
      });
      feature.setStyle(styleFor(formatMeteoMarkerLabel(station), stationWindVisual(station)));
      source.addFeature(feature);
    }
  }

  function openDetail(station) {
    if (!station) return;
    const gp = scene?.querySelector('.gate-review-panel'); if (gp) gp.hidden = true;
    const fp = scene?.querySelector('.feature-panel'); if (fp) fp.hidden = true;
    const hp = scene?.querySelector('#stationHistoryPanel'); if (hp) hp.hidden = true;

    const closeBtn = node('button', 'Đóng'); closeBtn.type = 'button';
    closeBtn.addEventListener('click', () => { detailCard.hidden = true; });
    const rows = [
      Number.isFinite(station.temp_mean_c) && ['Nhiệt độ TB / cao nhất', `${fmt(station.temp_mean_c)}°C${Number.isFinite(station.temp_max_c) ? ` / ${fmt(station.temp_max_c)}°C` : ''}`],
      Number.isFinite(station.precip_sum_mm) && ['Lượng mưa ngày', `${fmt(station.precip_sum_mm)} mm`],
      Number.isFinite(station.onshore_ms) && ['Gió vào bờ (117°)', `${signed(station.onshore_ms, 2)} m/s`],
      Number.isFinite(station.alongshore_ms) && ['Gió dọc bờ (27°)', `${signed(station.alongshore_ms, 2)} m/s`],
      Number.isFinite(station.wind_speed_max_ms) && ['Gió lớn nhất ngày', `${fmt(station.wind_speed_max_ms)} m/s`],
      Number.isFinite(station.wind_dir_dominant_deg) && ['Hướng gió thổi từ', `${Math.round(station.wind_dir_dominant_deg)}°`],
      Number.isFinite(station.msl_pressure_mean_hpa) && ['Khí áp mực biển', `${fmt(station.msl_pressure_mean_hpa, 1)} hPa`],
    ].filter(Boolean);

    detailCard.replaceChildren(
      closeBtn,
      node('h3', `${station.station_name}`),
      node('p', `Khí tượng ngày ${currentPayload?.date || ''}`),
      ...rows.map(([label, val]) => node('p', `${label}: ${val}`)),
      node('p', `Nguồn: ${station.source_label || station.source_code || 'Open-Meteo'}`, 'feature-source-badge'),
      node('small', currentPayload?.note || 'Khí tượng tại điểm/ô lưới đại diện, tách khỏi số đo độ mặn.'),
    );
    detailCard.hidden = false;
  }

  async function setDay(day) {
    if (!day) {
      loadedDay = null;
      currentPayload = null;
      stripText = '';
      strip.hidden = true;
      detailCard.hidden = true;
      source.clear();
      onData?.(null);
      return;
    }
    if (day === loadedDay && currentPayload) return;
    const req = requests.next();
    try {
      const payload = await api(`/station-research/map/meteo-day?${new URLSearchParams({ date: day })}`, req);
      if (!req.isCurrent()) return;
      loadedDay = day;
      currentPayload = payload;
      stripText = formatMeteoStripText(payload);
      textEl.textContent = stripText;
      strip.title = stripText;
      const wind = describeWind(payload?.summary);
      if (wind && Number.isFinite(wind.towardHeadingDeg)) {
        arrowEl.hidden = false;
        arrowEl.style.transform = `rotate(${Math.round(wind.towardHeadingDeg)}deg)`;
      } else {
        arrowEl.hidden = true;
      }
      strip.hidden = !(visible || windVisible) || !stripText;
      detailCard.hidden = true;
      renderFeatures(payload);
      onData?.(payload);
    } catch (error) {
      if (req.isCurrent() && error.name !== 'AbortError') {
        loadedDay = null;
        arrowEl.hidden = true;
        textEl.textContent = '';
        strip.hidden = true;
        source.clear();
        onData?.(null);
      }
    }
  }

  function setVisible(show) {
    visible = Boolean(show);
    layer.setVisible(visible);
    strip.hidden = !(visible || windVisible) || !stripText;
    if (!visible) detailCard.hidden = true;
  }

  function setWindVisible(show) {
    windVisible = Boolean(show);
    strip.hidden = !(visible || windVisible) || !stripText;
  }

  function stationAt(event) {
    if (!visible) return null;
    return map.forEachFeatureAtPixel(event.pixel, f => f.get('meteoStation'), {
      layerFilter: l => l === layer,
      hitTolerance: 8,
    }) || null;
  }

  function handleClick(event) {
    const hit = stationAt(event);
    if (!hit) return false;
    openDetail(hit);
    return true;
  }

  function closeDetail() { detailCard.hidden = true; }

  function destroy() {
    requests.next();
    strip.remove();
    detailCard.remove();
  }

  return { layer, setDay, setVisible, setWindVisible, stationAt, handleClick, closeDetail, destroy };
}
