import { windText } from '../shared/format.js';

// Pure helpers for the Self-Service Data Explorer (no DOM, no network).
// Optional column sets; the five default columns are always present.
export const COLUMN_GROUPS = [
  { id: 'ec', label: 'EC', columns: ['ec_obs_avg_mS_m'] },
  { id: 'tide', label: 'Thủy triều', columns: ['tide_max_peak_cm', 'tide_range_peak_cm'] },
  { id: 'rain', label: 'Mưa', columns: ['precip_total_mm'] },
  { id: 'temp', label: 'Nhiệt độ', columns: ['temp_avg_c'] },
  { id: 'wind', label: 'Gió', columns: ['wind'] },
  { id: 'humidity', label: 'Độ ẩm', columns: ['rh_avg_pct'] },
  { id: 'evaporation', label: 'Bốc hơi', columns: ['et0_total_mm'] },
];

export function explorerQueryParams(state, { forExport = false } = {}) {
  const params = new URLSearchParams({
    resolution: state.resolution || 'day',
    statistic: state.statistic || 'at_07h',
    row_filter: state.rowFilter || 'all',
  });
  if (state.stations?.length) params.set('stations', state.stations.join(','));
  if (state.dateFrom) params.set('date_from', state.dateFrom);
  if (state.dateTo) params.set('date_to', state.dateTo);
  if (forExport) {
    if (state.columns?.length) params.set('columns', state.columns.join(','));
  } else {
    params.set('limit', String(state.limit || 100));
    params.set('offset', String(state.offset || 0));
  }
  return params.toString();
}

export function explorerFilename(state, ext = 'csv') {
  return `webgis_kho_du_lieu_${state.dateFrom || 'all'}_${state.dateTo || 'all'}_${state.resolution || 'day'}.${ext}`;
}

export const QUICK_STATION_EXPORT_COLUMNS = [
  'bucket_date',
  'station_name',
  'salinity_obs_avg_g_l',
  'salinity_obs_time',
  'salinity_obs_source',
  'ec_obs_avg_mS_m',
  'tide_max_peak_cm',
  'tide_range_peak_cm',
  'precip_total_mm',
  'temp_avg_c',
  'temp_max_c',
  'rh_avg_pct',
  'wind_speed_avg_ms',
  'wind_dir_deg',
  'onshore_wind_avg_ms',
  'et0_total_mm',
  'msl_avg_hpa',
];

export function quickStationExportParams({ stationId, dateFrom, dateTo, statistic = 'at_07h' }) {
  return explorerQueryParams({
    stations: [stationId],
    dateFrom,
    dateTo,
    resolution: 'day',
    statistic,
    rowFilter: 'all',
    columns: QUICK_STATION_EXPORT_COLUMNS,
  }, { forExport: true });
}

export function quickStationFilename(stationId, dateFrom, dateTo, ext = 'xlsx') {
  return `tram_${stationId}_${dateFrom}_${dateTo}.${ext}`;
}

// Short headings.
const SHORT_LABELS = {
  bucket_date: 'Ngày',
  station_name: 'Trạm',
  salinity_obs_avg_g_l: 'Độ mặn đo (g/L)',
  salinity_obs_time: 'Giờ đo',
  salinity_obs_source: 'Nguồn',
  ec_obs_avg_mS_m: 'EC (mS/m)',
  tide_max_peak_cm: 'Đỉnh triều (m)',
  precip_total_mm: 'Mưa (mm)',
  temp_avg_c: 'Nhiệt độ (°C)',
  tide_range_peak_cm: 'Biên độ triều (m)',
  rh_avg_pct: 'Độ ẩm (%)',
  et0_total_mm: 'Bốc hơi (mm)',
};
export const DEFAULT_GROUPS = [];
export const DEFAULT_COLUMNS = ['bucket_date', 'station_name', 'salinity_obs_avg_g_l', 'salinity_obs_time', 'salinity_obs_source'];

/** Screen columns for the ticked groups. The table and the downloaded files use the same list. */
export function groupColumnKeys(columns, groups = DEFAULT_GROUPS) {
  const wanted = new Set([...DEFAULT_COLUMNS, ...COLUMN_GROUPS.filter(g => groups.includes(g.id)).flatMap(g => g.columns)]);
  return screenColumns(columns).filter(c => wanted.has(c.key)).map(c => c.key);
}

// Screen-only columns built from several data columns; files keep the raw numbers.
const MERGED = {
  position: { sources: ['branch', 'chainage_km'], group: 'basic', label_vi: 'Vị trí' },
  wind: { sources: ['wind_dir_deg', 'wind_speed_avg_ms'], group: 'meteo', label_vi: 'Gió' },
};
const SALINITY_KEYS = new Set(['salinity_obs_avg_g_l', 'salinity_obs_max_g_l', 'salinity_rf_avg_g_l', 'salinity_rf_max_g_l']);
const TEXT_KEYS = new Set(['salinity_obs_time', 'salinity_obs_source', 'bucket_date', 'station_id', 'station_name', 'river_system', 'branch', 'resolution']);

/** Catalogue columns with the merged ones put where their first source was. */
export function screenColumns(columns) {
  let out = [...(columns || [])];
  for (const [key, { sources, group, label_vi }] of Object.entries(MERGED)) {
    const at = out.findIndex(c => sources.includes(c.key));
    if (at < 0) continue;
    out.splice(at, 0, { key, group, label_vi, public: true });
    out = out.filter(c => !sources.includes(c.key));
  }
  return out;
}

/** Data columns a file needs for the ticked screen columns. */
export function sourceColumns(selected) {
  return (selected || []).flatMap(key => MERGED[key]?.sources || [key]);
}

export function columnLabel(col, unit = 'gl') {
  const ec = unit === 'ec';
  if (SHORT_LABELS[col.key]) return ec && SALINITY_KEYS.has(col.key) ? SHORT_LABELS[col.key].replace('g/L', 'EC, mS/m') : SHORT_LABELS[col.key];
  const name = String(col.label_vi || col.key).replace(/ RF\b/, '');
  const unitText = col.key.endsWith('_cm') ? 'm' : ec && SALINITY_KEYS.has(col.key) ? 'EC, mS/m' : col.unit;
  return unitText && unitText !== '—' && unitText !== 'YYYY-MM-DD' ? `${name} (${unitText})` : name;
}

/** Ticked columns in catalogue order. */
export function previewColumns(columns, selected = DEFAULT_COLUMNS, unit = 'gl') {
  const wanted = new Set(selected);
  return screenColumns(columns).filter(col => wanted.has(col.key)).map(col => ({ ...col, label: columnLabel(col, unit) }));
}

const vi = (value, digits) => value.toLocaleString('vi-VN', { maximumFractionDigits: digits });
// CSV values arrive as strings, API values as numbers.
const asNumber = value => value === null || value === undefined || value === '' || !Number.isFinite(Number(value)) ? null : Number(value);
const asText = value => value === null || value === undefined ? '' : String(value);

export function cellText(row, key, unit = 'gl') {
  if (key === 'position') {
    const km = asNumber(row.chainage_km);
    return [asText(row.branch), km === null ? '' : `${vi(km, 1)} km`].filter(Boolean).join(' · ') || '—';
  }
  if (key === 'wind') return windText(asNumber(row.wind_dir_deg) ?? NaN, asNumber(row.wind_speed_avg_ms) ?? NaN) || '—';
  const number = TEXT_KEYS.has(key) ? null : asNumber(row[key]);
  if (number === null) return asText(row[key]) || '—';
  if (SALINITY_KEYS.has(key)) return unit === 'ec' ? vi(number / 0.0064, 0) : vi(number, 2);
  if (key.endsWith('_cm')) return vi(number / 100, 1);
  if (key.includes('days')) return vi(number, 0);
  return vi(number, /precip|temp|et0|rh_/.test(key) ? 1 : 2);
}

/** Parse the server CSV (quoted fields, doubled quotes) into rows of strings. */
export function parseCsv(text) {
  const rows = [];
  let row = [], field = '', quoted = false;
  const source = String(text).replace(/^\uFEFF/, '');
  for (let i = 0; i < source.length; i++) {
    const c = source[i];
    if (quoted) {
      if (c !== '"') field += c;
      else if (source[i + 1] === '"') { field += '"'; i++; }
      else quoted = false;
    } else if (c === '"') quoted = true;
    else if (c === ',') { row.push(field); field = ''; }
    else if (c === '\n') { row.push(field.replace(/\r$/, '')); rows.push(row); row = []; field = ''; }
    else field += c;
  }
  if (field || row.length) { row.push(field); rows.push(row); }
  return rows;
}
