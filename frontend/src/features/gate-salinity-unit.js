// Part B accepts g/L or EC. Rules and the server always work in EC (mS/m); only the screen uses the chosen unit.
import { gateMeasurementNumber } from '../shared/gate-intake-rules.js';

export const G_L_PER_MS_M = 0.0064;
const round = value => Math.round(value * 1e9) / 1e9;   // keeps 1 g/L equal to the 156.25 mS/m limit
const MECHANICAL = { READY: 'sẵn sàng', NOT_READY: 'chưa sẵn sàng', MAINTENANCE: 'đang bảo trì', FAULT: 'đang sự cố' };
const PLACE = { EXTERIOR_EC: 'ngoài sông sát cống', INTERIOR_EC: 'trong đồng' };

export function toEcMsM(raw, unit) {
  const value = unit === 'gl' ? gateMeasurementNumber(raw) : null;
  return value === null ? raw : round(value / G_L_PER_MS_M);
}

export function convertInput(raw, toUnit) {
  const value = gateMeasurementNumber(raw);
  if (value === null) return raw;
  return String(round(toUnit === 'gl' ? value * G_L_PER_MS_M : value / G_L_PER_MS_M));
}

export function salinityText(ec, unit) {
  if (!Number.isFinite(ec)) return '—';
  const value = unit === 'gl' ? ec * G_L_PER_MS_M : ec;
  return `${new Intl.NumberFormat('vi-VN', { maximumFractionDigits: unit === 'gl' ? 3 : 2 }).format(value)} ${unit === 'gl' ? 'g/L' : 'mS/m'}`;
}

/** Salinity first, with the EC it comes from in brackets. */
export const bothUnits = ec => (Number.isFinite(ec)
  ? `${new Intl.NumberFormat('vi-VN', { maximumFractionDigits: 2 }).format(ec * G_L_PER_MS_M)} g/L (EC ${salinityText(ec, 'ec')})` : '—');

/** Copy of an evaluation worded in the chosen unit. Status and numbers are unchanged. */
export function presentGateResult(result, unit) {
  const criteriaChecks = result.criteriaChecks.map(check => {
    if (PLACE[check.id]) {
      const name = `${unit === 'gl' ? 'Độ mặn' : 'EC'} ${PLACE[check.id]}`;
      return { ...check, label: name, explanation: check.observedValue === null ? `Thiếu số đo ${name}.`
        : `${name}: ${salinityText(check.observedValue, unit)} ${check.status === 'PASSED' ? 'đạt' : 'vượt'} ngưỡng ≤ ${salinityText(check.thresholdValue, unit)}.` };
    }
    if (check.id === 'MECHANICAL_READINESS') {
      return { ...check, explanation: check.explanation.replace(/\b(READY|NOT_READY|MAINTENANCE|FAULT)\b/g, code => MECHANICAL[code]) };
    }
    return check;
  });
  const summaryReason = result.status === 'ELIGIBLE_FOR_REVIEW' ? result.summaryReason
    : ['MISSING_OR_EXPIRED', 'FAILED'].flatMap(status => criteriaChecks.filter(check => check.status === status))
      .map(check => check.explanation).join(' ');
  return { ...result, criteriaChecks, summaryReason };
}
