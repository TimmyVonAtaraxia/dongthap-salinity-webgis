import { createRequestGate } from '../api.js';
import { node, save } from '../shared/ui.js';
import { workspaceAPI } from '../shared/workspace-api.js';

export const GATE_TEMPLATE_KINDS = [
  { kind: 'input', label: 'Mẫu đầu vào hồ sơ (JSON ↓)', filePrefix: 'gate_input_template' },
  { kind: 'policy', label: 'Mẫu quy trình cống (JSON ↓)', filePrefix: 'gate_policy_template' },
  { kind: 'link', label: 'Mẫu liên kết trạm–cống (JSON ↓)', filePrefix: 'station_gate_link_template' },
];

export function gateTemplatePath(kind, gateCode = null) {
  const path = `/gate-template/${encodeURIComponent(kind)}`;
  if (!gateCode) return path;
  return `${path}?${new URLSearchParams({ gate_code: gateCode })}`;
}

export function createGateTemplates(
  host,
  {
    api = workspaceAPI,
    downloadFile = save,
  } = {},
) {
  if (!host) return { setGate() {}, destroy() {} };
  const requests = createRequestGate();
  let currentGate = null;
  let busy = false;
  let disposed = false;

  const section = node('details', undefined, 'gate-templates-block');
  section.append(
    node('summary', 'Tệp mẫu hồ sơ cống (nâng cao)'),
    node(
      'p',
      'Tải tệp mẫu định dạng JSON (khác với tài liệu PDF “Danh mục gốc” ở góc trên). Khi đã chọn cống, mã cống sẽ được gắn sẵn vào tệp mẫu.',
      'subtle',
    ),
  );
  const actions = node('div', undefined, 'download-links');
  const buttons = GATE_TEMPLATE_KINDS.map(item => {
    const button = node('button', item.label, 'secondary');
    button.type = 'button';
    button.dataset.templateKind = item.kind;
    actions.append(button);
    return { ...item, button };
  });
  const status = node('p', 'Chọn tệp mẫu JSON cần tải. Chỉ tải khi bạn nhấn nút.', 'subtle');
  status.setAttribute('role', 'status');
  const previewDetails = node('details');
  previewDetails.hidden = true;
  const previewSummary = node('summary', 'Xem nội dung JSON mẫu vừa tải');
  const previewCode = node('pre', '', 'json-result');
  previewDetails.append(previewSummary, previewCode);

  section.append(actions, status, previewDetails);
  host.replaceChildren(section);

  function setButtonsDisabled(disabled) {
    for (const item of buttons) item.button.disabled = disabled;
  }

  async function handleDownload(item) {
    if (disposed || busy) return;
    const req = requests.next();
    const code = currentGate?.gate_code || null;
    busy = true;
    setButtonsDisabled(true);
    status.textContent = `Đang tải ${item.label.replace(' ↓', '')}${code ? ` cho cống ${code}` : ''}…`;
    try {
      const data = await api(gateTemplatePath(item.kind, code), req);
      if (disposed || !req.isCurrent()) return;
      if (!data || typeof data !== 'object' || Array.isArray(data)) {
        throw new Error('Phản hồi tệp mẫu không phải đối tượng JSON hợp lệ.');
      }
      const filename = `${code ? `${code}_` : ''}${item.filePrefix}.json`;
      downloadFile(filename, data);
      previewCode.textContent = JSON.stringify(data, null, 2);
      previewSummary.textContent = `Xem nội dung JSON vừa tải · ${filename}`;
      previewDetails.hidden = false;
      status.textContent = `Đã tải tệp mẫu JSON ${filename}${code ? ` (đã gắn mã cống ${code})` : ''}.`;
    } catch (error) {
      if (disposed || !req.isCurrent() || error?.name === 'AbortError') return;
      status.textContent = `Chưa tải được tệp mẫu JSON (${item.kind}): ${error.message}`;
    } finally {
      if (!disposed && req.isCurrent()) {
        busy = false;
        setButtonsDisabled(false);
      }
    }
  }

  const handlers = buttons.map(item => {
    const onClick = () => handleDownload(item);
    item.button.addEventListener('click', onClick);
    return [item.button, onClick];
  });

  return {
    setGate(gate) {
      const nextCode = gate?.gate_code || null;
      const changed = nextCode !== (currentGate?.gate_code || null);
      currentGate = gate?.gate_code ? gate : null;
      if (changed) {
        requests.next();
        busy = false;
        setButtonsDisabled(false);
        previewDetails.hidden = true;
        previewCode.textContent = '';
        status.textContent = currentGate
          ? `Tệp mẫu JSON sẽ tự gắn mã cống ${currentGate.gate_code} khi bạn nhấn tải.`
          : 'Chọn cống nếu muốn tự gắn mã cống vào tệp mẫu JSON, hoặc tải tệp mẫu trống.';
      }
    },
    destroy() {
      disposed = true;
      requests.next();
      for (const [button, onClick] of handlers) button.removeEventListener('click', onClick);
      host.replaceChildren();
    },
  };
}
