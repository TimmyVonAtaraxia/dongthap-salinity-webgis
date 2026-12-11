import { node, num } from '../shared/ui.js';
import { DEFAULT_GATE_RULE_PROFILE, gateMeasurementNumber, validateGateRuleProfile } from '../shared/gate-intake-rules.js';

export function createGateRuleProfileEditor(addControl, { loadDailyP90, onChange } = {}) {
  const ruleControls = new Map();
  const details = node('details', undefined, 'wide gate-rule-profile');
  details.append(node('summary', 'RuleProfile · Xem / cấu hình ngưỡng kỹ thuật'));
  const grid = node('div', undefined, 'field-grid');
  for (const [name, label] of [
    ['maxExteriorEcMsM', 'EC ngoài tối đa (mS/m) · 156.25 ≈ 1 g/L'], ['maxInteriorEcMsM', 'EC trong tối đa (mS/m)'],
    ['minPositiveHeadDiffM', 'ΔH dương tối thiểu (m)'], ['maxSampleAgeHoursNormal', 'Thời hạn mẫu bình thường (giờ)'],
    ['maxSampleAgeHoursHighVigilance', 'Thời hạn mẫu cảnh giác cao (giờ)'], ['p90ReferenceEcMsM', 'P90 Mỹ Tho mặc định khi thiếu ngưỡng mô hình (mS/m)'],
  ]) addControl(name, label, 'number', ruleControls, grid).value = DEFAULT_GATE_RULE_PROFILE[name];

  const p90Section = node('div', undefined, 'gate-p90-reference');
  const p90Select = node('select');
  p90Select.name = 'dailyP90Preset';
  p90Select.id = 'gateDailyP90Preset';
  const defaultOpt = node('option', `Mặc định thận trọng (${num(DEFAULT_GATE_RULE_PROFILE.p90ReferenceEcMsM)} mS/m · MRC Mỹ Tho)`);
  defaultOpt.value = '';
  p90Select.append(defaultOpt);
  const p90Label = node('label', 'Tham chiếu P90 chuỗi ngày ec_unified_20261210');
  p90Label.append(p90Select);
  const p90Note = node('p', 'Mặc định giữ 60,42 mS/m từ chuỗi tháng MRC Mỹ Tho để bảo đảm cảnh giác sớm. Mở để nạp bảng tham chiếu chuỗi ngày theo trạm.', 'subtle');
  p90Section.append(p90Label, p90Note);

  let loadedRef = null;
  let loadingRef = false;
  function updateP90Note(selectedStation) {
    if (!selectedStation) {
      p90Note.textContent = loadedRef?.safety_rationale || 'Mặc định giữ 60,42 mS/m từ chuỗi tháng MRC Mỹ Tho để bảo đảm cảnh giác sớm.';
      return;
    }
    const km = selectedStation.chainage_km != null ? `km ${num(selectedStation.chainage_km)} · ` : '';
    const capText = selectedStation.capped_by_safety_limit
      ? `P90 ngày thô ${num(selectedStation.p90_mS_m)} mS/m vượt trần an toàn 80% ngưỡng lấy nước, nên áp dụng trần ${num(selectedStation.conservative_capped_p90_mS_m)} mS/m`
      : `P90 ngày ${num(selectedStation.p90_mS_m)} mS/m (áp dụng ${num(selectedStation.conservative_capped_p90_mS_m)} mS/m)`;
    p90Note.textContent = `${selectedStation.name} (${km}${num(selectedStation.n)} mẫu ngày): ${capText}.`;
  }

  p90Select.addEventListener('change', () => {
    const selected = loadedRef?.stations?.find(s => s.station_id === p90Select.value) || null;
    const p90Input = ruleControls.get('p90ReferenceEcMsM');
    if (p90Input) {
      p90Input.value = selected ? selected.conservative_capped_p90_mS_m : DEFAULT_GATE_RULE_PROFILE.p90ReferenceEcMsM;
      p90Input.dispatchEvent(new Event('input', { bubbles: true }));
    }
    updateP90Note(selected);
    onChange?.();
  });

  if (loadDailyP90) {
    details.addEventListener('toggle', () => {
      if (!details.open || loadedRef || loadingRef) return;
      loadingRef = true;
      p90Note.textContent = 'Đang tải bảng tham chiếu P90 chuỗi ngày ec_unified_20261210…';
      Promise.resolve().then(() => loadDailyP90()).then(payload => {
        loadingRef = false;
        if (!payload?.stations?.length) {
          p90Note.textContent = 'Chưa có dữ liệu tham chiếu P90 chuỗi ngày.';
          return;
        }
        loadedRef = payload;
        p90Select.replaceChildren(defaultOpt, ...payload.stations.map(s => {
          const place = s.chainage_km != null ? `${s.name} (km ${num(s.chainage_km)})` : `${s.name} (${s.station_id})`;
          const text = s.capped_by_safety_limit
            ? `${place} — P90 ngày ${num(s.p90_mS_m)} → trần an toàn ${num(s.conservative_capped_p90_mS_m)} mS/m`
            : `${place} — P90 ngày ${num(s.p90_mS_m)} mS/m (áp dụng ${num(s.conservative_capped_p90_mS_m)} mS/m)`;
          const opt = node('option', text);
          opt.value = s.station_id;
          return opt;
        }));
        updateP90Note(null);
      }).catch(error => {
        loadingRef = false;
        p90Note.textContent = `Không tải được tham chiếu P90 chuỗi ngày: ${error.message}`;
      });
    });
  }

  details.append(grid, p90Section, node('p', 'Bắt buộc xác nhận cùng hệ cao độ và cơ khí READY. Quy đổi 0.0064 × EC chỉ là tham khảo; cấu hình này không phải quy trình công trình được phê duyệt.', 'subtle'));
  function readGateRuleProfile() {
    const profile = { ...DEFAULT_GATE_RULE_PROFILE };
    for (const [name, control] of ruleControls) profile[name] = gateMeasurementNumber(control.value);
    if ([...ruleControls.keys()].some(name => profile[name] !== DEFAULT_GATE_RULE_PROFILE[name])) {
      profile.ruleVersion += '+CUSTOM';
      profile.ruleName += ' (ngưỡng tùy chỉnh)';
    }
    return validateGateRuleProfile(profile);
  }
  return { details, readGateRuleProfile };
}
