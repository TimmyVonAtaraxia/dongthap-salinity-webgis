import { requestJSON } from '../../api.js';
import { getAuthorizationHeader } from '../../auth/auth-service.js';

export function hydroQuery(params) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) if (value !== undefined && value !== null && value !== '') search.set(key, value);
  const text = search.toString();
  return text ? `?${text}` : '';
}

export const hydroAPI = {
  status: options => requestJSON('/hydro/status', options),
  riverbedRoutes: options => requestJSON('/hydro/riverbed/routes', options),
  riverbedProfile: (params, options) => requestJSON(`/hydro/riverbed/profile${hydroQuery(params)}`, options),
  riverbedPoint: (params, options) => requestJSON(`/hydro/riverbed/point${hydroQuery(params)}`, options),
  coastalPoints: options => requestJSON('/hydro/coastal/points', options),
  coastalSeries: (params, options) => requestJSON(`/hydro/coastal/series${hydroQuery(params)}`, options),
  coastalDaily: (params, options) => requestJSON(`/hydro/coastal/daily${hydroQuery(params)}`, options),
  coastalCompare: (params, options) => requestJSON(`/hydro/coastal/compare${hydroQuery(params)}`, options),
  tideOptions: options => requestJSON('/hydro/tide/options', options),
  tideHarmonics: (params, options) => requestJSON(`/hydro/tide/harmonics${hydroQuery(params)}`, options),
  tideRanges: (params, options) => requestJSON(`/hydro/tide/ranges${hydroQuery(params)}`, options),
  tideSeries: (params, options) => requestJSON(`/hydro/tide/series${hydroQuery(params)}`, options),
  tideDischargeRelation: options => requestJSON('/hydro/tide/discharge-relation', options),
  tideDischargeDaily: (params, options) => requestJSON(`/hydro/tide/discharge-daily${hydroQuery(params)}`, options),
  tideDischargeSummary: (params, options) => requestJSON(`/hydro/tide/discharge-summary${hydroQuery(params)}`, options),
  availabilityMatrix: options => requestJSON('/hydro/availability/matrix', options),
  availabilityUsability: (params, options) => requestJSON(`/hydro/availability/usability${hydroQuery(params)}`, options),
  availabilityEc: (params, options) => requestJSON(`/hydro/availability/ec${hydroQuery(params)}`, options),
  availabilityMonths: (params, options) => requestJSON(`/hydro/availability/months${hydroQuery(params)}`, options),
  availabilityCatalog: options => requestJSON('/hydro/availability/catalog', options),
  linkDates: (params, options) => requestJSON(`/hydro/link/dates${hydroQuery(params)}`, options),
  linkDay: (params, options) => requestJSON(`/hydro/link/day${hydroQuery(params)}`, options),
  routeSegment: (params, options) => requestJSON(`/hydro/riverbed/route-segment${hydroQuery(params)}`, options),
};

/** Authorised file download: the bearer header is added here, nothing is cached or embedded. */
export async function downloadPrivate(path, filename, fetcher = globalThis.fetch) {
  const response = await fetcher(`/api/v1${path}`, { headers: { ...getAuthorizationHeader() } });
  if (!response.ok) {
    let message = `Không tải được tệp (HTTP ${response.status}).`;
    try { const body = await response.json(); message = typeof body.detail === 'string' ? body.detail : body.detail?.message || message; } catch { /* keep default */ }
    throw new Error(message);
  }
  const url = URL.createObjectURL(await response.blob());
  const a = document.createElement('a');
  a.href = url; a.download = filename; a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
