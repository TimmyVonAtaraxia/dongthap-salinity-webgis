import { node } from '../shared/ui.js';

const SALINITY = {
  gl: [['exteriorEcMsM', 'Độ mặn thực đo ngoài sông (g/L)', 'Ví dụ 0.5'], ['interiorEcMsM', 'Độ mặn thực đo trong đồng (g/L)', 'Ví dụ 0.3']],
  ec: [['exteriorEcMsM', 'EC thực đo ngoài sông sát cống (mS/m)', 'Ví dụ 80'], ['interiorEcMsM', 'EC thực đo trong đồng (mS/m)', 'Ví dụ 50']],
};

export function createGateIntakeMeasurementForm(form, controls, addControl, { unit = 'gl', onUnit } = {}) {
  const picker = node('fieldset', undefined, 'wide gate-unit');
  picker.append(node('legend', 'Đơn vị đo mặn'));
  const radios = [['gl', 'Độ mặn (g/L)'], ['ec', 'Độ dẫn điện EC (mS/m)']].map(([value, label]) => {
    const radio = node('input'); radio.type = 'radio'; radio.name = 'salinityUnit'; radio.value = value; radio.checked = value === unit;
    const wrapper = node('label'); wrapper.append(radio, node('span', label)); picker.append(wrapper);
    return radio;
  });
  form.append(picker);
  const captions = SALINITY[unit].map(([name]) => {
    const control = node('input'); control.type = 'number'; control.step = 'any'; control.min = '0'; control.name = name;
    const caption = node('span'), wrapper = node('label'); wrapper.append(caption, control); form.append(wrapper); controls.set(name, control);
    return [caption, control];
  });
  const relabel = current => SALINITY[current].forEach(([, label, example], index) => {
    const [caption, control] = captions[index]; caption.textContent = label; control.placeholder = example;
  });
  relabel(unit);
  for (const radio of radios) radio.addEventListener('change', () => { relabel(radio.value); onUnit?.(radio.value); });
  for (const [name, label] of [
    ['exteriorStageM', 'Mực nước thực đo ngoài sông (m)'], ['interiorStageM', 'Mực nước thực đo trong đồng (m)'],
  ]) addControl(name, label);
  const timeControl = node('input');
  timeControl.type = 'datetime-local';
  timeControl.name = 'measuredAtLocal';
  const nowBtn = node('button', 'Giờ hiện tại', 'secondary gate-now-btn');
  nowBtn.type = 'button';
  nowBtn.title = 'Điền giờ hiện tại theo múi giờ Việt Nam (GMT+7)';
  nowBtn.addEventListener('click', () => {
    timeControl.value = new Date(Date.now() + 7 * 3_600_000).toISOString().slice(0, 16);
    timeControl.dispatchEvent(new Event('input', { bubbles: true }));
    form.dispatchEvent(new Event('input', { bubbles: true }));
  });
  const timeRow = node('div', undefined, 'gate-time-row');
  timeRow.append(timeControl, nowBtn);
  const timeLabel = node('label', 'Thời điểm bộ số đo (GMT+7)');
  timeLabel.append(timeRow);
  form.append(timeLabel);
  controls.set('measuredAtLocal', timeControl);
  addControl('measuredBy', 'Người đo / nguồn bộ số đo', 'text');
  const mechanical = node('select'); mechanical.name = 'mechanicalStatus';
  for (const [value, label] of [['', 'Chưa xác định'], ['READY', 'Sẵn sàng'], ['NOT_READY', 'Chưa sẵn sàng'], ['MAINTENANCE', 'Đang bảo trì'], ['FAULT', 'Sự cố']]) {
    const option = node('option', label); option.value = value; mechanical.append(option);
  }
  const mechanicalLabel = node('label', 'Trạng thái cơ khí / công trình'); mechanicalLabel.append(mechanical); form.append(mechanicalLabel);
  controls.set('mechanicalStatus', mechanical);
  const gateState = node('select'); gateState.name = 'gateState';
  for (const [value, label] of [['', 'Chưa xác định'], ['OPEN', 'Đang mở'], ['CLOSED', 'Đang đóng'], ['UNKNOWN', 'Không rõ']]) {
    const option = node('option', label); option.value = value; gateState.append(option);
  }
  const gateStateLabel = node('label', 'Tình trạng đóng/mở cống lúc đo (tuỳ chọn)'); gateStateLabel.append(gateState); form.append(gateStateLabel);
  controls.set('gateState', gateState);
  addControl('sameElevationDatum', 'Tôi xác nhận hai mực nước cùng hệ quy chiếu cao độ', 'checkbox').checked = false;
}
