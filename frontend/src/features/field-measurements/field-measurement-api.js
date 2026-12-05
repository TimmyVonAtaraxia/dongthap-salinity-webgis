import { requestJSON as rawRequestJSON } from '../../api.js';
import { whenDatabase } from '../../shared/capabilities.js';

const requestJSON = (...args) => whenDatabase(() => rawRequestJSON(...args));

export const submitFieldMeasurement = payload => requestJSON('/field-measurements', { method: 'POST', body: payload });
const pagePath = (path, cursor, limit = 200) => {
  const params = new URLSearchParams({ limit: String(limit) });
  if (cursor) {
    params.set('before_submitted_at', cursor.before_submitted_at);
    params.set('before_measurement_id', cursor.before_measurement_id);
  }
  return `${path}${path.includes('?') ? '&' : '?'}${params}`;
};
export const listPendingFieldMeasurements = cursor => requestJSON(pagePath('/field-measurements?status=PENDING', cursor));
export const listMyFieldMeasurements = cursor => requestJSON(pagePath('/field-measurements/mine', cursor));
export const reviewFieldMeasurement = (id, decision, note) => requestJSON(`/field-measurements/${encodeURIComponent(id)}/review`, { method: 'POST', body: { decision, note } });
export const listApprovedFieldMeasurements = (cursor, { limit = 200, signal } = {}) =>
  requestJSON(pagePath('/field-measurements?status=APPROVED', cursor, limit), { signal });
