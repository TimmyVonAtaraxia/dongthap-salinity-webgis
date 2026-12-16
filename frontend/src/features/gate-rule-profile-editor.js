import { node, num } from '../shared/ui.js';
import { DEFAULT_GATE_RULE_PROFILE, gateMeasurementNumber, validateGateRuleProfile } from '../shared/gate-intake-rules.js';

export function createGateRuleProfileEditor(addControl, { loadDailyP90, onChange } = {}) {
  const ruleControls = new Map();
  const details = node('details', undefined, 'wide gate-rule-profile');
  details.append(node('summary', 'Ngưỡng kiểm tra (nâng cao)'));
  const grid = node('div', undefined, 'field-grid');
  for (const [name, label] of [
    ['maxExteriorEcMsM', 'Độ mặn ngoài sông tối đa (EC, mS/m; 156,25 ≈ 1 g/L)'], ['maxInteriorEcMsM', 'Độ mặn trong đồng tối đa (EC, mS/m)'],
    ['minPositiveHeadDiffM', 'Nước ngoài cao hơn trong ít nhất (m)'], ['maxSampleAgeHoursNormal', 'Số đo còn dùng được trong (giờ)'],
    ['maxSampleAgeHoursHighVigilance', 'Khi cần cảnh giác, số đo còn dùng được trong (giờ)'], ['p90ReferenceEcMsM', 'Mốc cần cảnh giác (EC, mS/m)'],
  ]) addControl(name, label, 'number', ruleControls, grid).value = DEFAULT_GATE_RULE_PROFILE[name];

  const p90Section = node('div', undefined, 'gate-p90-reference');
  const p90Select = node('select');
  p90Select.name = 'dailyP90Preset';
  p90Select.id = 'gateDailyP90Preset';
  const defaultOpt = node('option', `Mặc định: Mỹ Tho, ${num(DEFAULT_GATE_RULE_PROFILE.p90ReferenceEcMsM)} mS/m`);
  defaultOpt.value = '';
  p90Select.append(defaultOpt);
  const p90Label = node('label', 'Lấy mốc cảnh giác theo trạm');
  p90Label.append(p90Select);
  const p90Note = node('p', 'Mốc mặc định thấp để cảnh báo sớm. Có thể chọn mốc của trạm gần cống.', 'subtle');
  p90Section.append(p90Label, p90Note);

  let loadedRef = null;
  let loadingRef = false;
  function updateP90Note(selectedStation) {
    if (!selectedStation) {
      p90Note.textContent = 'Mốc mặc định thấp để cảnh báo sớm. Có thể chọn mốc của trạm gần cống.';
      return;
    }
    const capped = selectedStation.capped_by_safety_limit ? ' Đã hạ xuống mức trần an toàn.' : '';
    p90Note.textContent = `${selectedStation.name}: mốc cảnh giác ${num(selectedStation.conservative_capped_p90_mS_m)} mS/m, tính từ ${num(selectedStation.n)} ngày đo.${capped}`;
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
      p90Note.textContent = 'Đang tải mốc của các trạm…';
      Promise.resolve().then(() => loadDailyP90()).then(payload => {
        loadingRef = false;
        if (!payload?.stations?.length) {
          p90Note.textContent = 'Chưa có mốc theo trạm.';
          return;
        }
        loadedRef = payload;
        p90Select.replaceChildren(defaultOpt, ...payload.stations.map(s => {
          const opt = node('option', `${s.name}: ${num(s.conservative_capped_p90_mS_m)} mS/m`);
          opt.value = s.station_id;
          return opt;
        }));
        updateP90Note(null);
      }).catch(error => {
        loadingRef = false;
        p90Note.textContent = `Không tải được mốc của các trạm: ${error.message}`;
      });
    });
  }

  details.append(grid, p90Section, node('p', 'Cần xác nhận hai mực nước đo cùng một mốc cao và máy móc cống sẵn sàng. Các ngưỡng này để tham khảo, chưa phải quy trình vận hành được duyệt.', 'subtle'));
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
