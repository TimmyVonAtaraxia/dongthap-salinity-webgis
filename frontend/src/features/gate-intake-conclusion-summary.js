import { node } from '../shared/ui.js';
import { presentGateResult } from './gate-salinity-unit.js';

export function renderGateIntakeConclusion(conclusion, result, unit = 'gl') {
  const shown = presentGateResult(result, unit);
  conclusion.dataset.status = shown.status;
  conclusion.replaceChildren(node('h4', shown.statusTitle), node('p', shown.summaryReason));
  if (shown.status === 'ELIGIBLE_FOR_REVIEW') {
    for (const check of shown.criteriaChecks.filter(check => check.id.endsWith('_EC'))) conclusion.append(node('p', check.explanation));
  }
}
