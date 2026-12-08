// Pure helpers for the Self-Service Data Explorer (no DOM, no network).
export const COLUMN_GROUPS = [
  { id: 'basic', label: 'Định danh & Vị trí', alwaysOn: true },
  { id: 'salinity', label: 'Độ mặn & EC thực đo' },
  { id: 'rf', label: 'Dự báo RF' },
  { id: 'tide', label: 'Triều FES2022b' },
  { id: 'meteo', label: 'Khí tượng Open-Meteo' },
  { id: 'provenance', label: 'Nguồn & Cờ chất lượng' },
  { id: 'hydro_internal', label: 'Thủy văn MRC (nội bộ)', staffOnly: true },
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
  if (!forExport) {
    params.set('limit', String(state.limit || 100));
    params.set('offset', String(state.offset || 0));
  }
  return params.toString();
}

export function explorerFilename(state, ext = 'csv') {
  return `webgis_kho_du_lieu_${state.dateFrom || 'all'}_${state.dateTo || 'all'}_${state.resolution || 'day'}.${ext}`;
}

export function visibleColumns(columns, activeGroups, internalAccess = false) {
  const allowed = new Set(activeGroups || []);
  allowed.add('basic');
  return (columns || []).filter(col => (internalAccess || col.public) && allowed.has(col.group));
}
