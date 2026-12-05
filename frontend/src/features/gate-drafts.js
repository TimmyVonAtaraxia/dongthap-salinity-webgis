import { createRequestGate, TIME_ZONE } from '../api.js';
import { ROLE_PUBLIC } from '../auth/auth-roles.js';
import { node, num, save } from '../shared/ui.js';
import { workspaceAPI } from '../shared/workspace-api.js';
import { createSpatialGateDraft, validateGateDraftPair } from './gate-simulation-draft.js';

const PAGE_LIMIT = 20;
const MAX_PAYLOAD_BYTES = 240_000;

function assertFiniteJson(value, gateCode, depth = 0) {
  if (depth > 12) throw new Error('Cấu trúc bản nháp lồng nhau vượt quá giới hạn cho phép.');
  if (typeof value === 'number') {
    if (!Number.isFinite(value)) throw new Error('Bản nháp chứa giá trị số không hữu hạn (NaN/Infinity).');
    return;
  }
  if (Array.isArray(value)) {
    for (const item of value) assertFiniteJson(item, gateCode, depth + 1);
    return;
  }
  if (value && typeof value === 'object') {
    for (const [key, child] of Object.entries(value)) {
      if (key === 'gate_code' && child !== null && child !== undefined && child !== gateCode) {
        throw new Error('Mã cống bên trong bản nháp không thống nhất với cống đang chọn.');
      }
      assertFiniteJson(child, gateCode, depth + 1);
    }
  }
}

export function buildGateSimulationDraftPayload({ gate, simulationFrame = null }) {
  if (!gate?.gate_code) throw new Error('Hãy chọn một cống trước khi tạo bản nháp.');
  const code = gate.gate_code;
  const frameGate = Array.isArray(simulationFrame?.gates)
    ? simulationFrame.gates.find(item => item?.gate_code === code)
    : null;

  if (frameGate && Number.isFinite(frameGate.simulated_outside_ec_mS_m) && frameGate.simulated_outside_ec_mS_m >= 0 && simulationFrame?.year_month) {
    const spatial = createSpatialGateDraft({
      kind: 'SPATIAL_SIMULATION',
      year_month: simulationFrame.year_month,
      gate: frameGate,
      frame: simulationFrame,
      thresholds: simulationFrame.thresholds,
    });
    if (spatial) {
      return {
        sourceKind: 'SPATIAL_SIMULATION',
        yearMonth: simulationFrame.year_month,
        simulatedOutsideEc: frameGate.simulated_outside_ec_mS_m,
        payload: validateDraftSubmissionPayload({ gate_code: code, input: spatial.input, policy: spatial.policy }, code),
      };
    }
  }

  const observations = {};
  for (const key of ['outside_level', 'inside_level', 'outside_quality', 'inside_quality']) {
    const quality = key.endsWith('quality');
    observations[key] = {
      gate_code: code,
      value: null,
      unit: quality ? 'mS/m' : 'm',
      observed_at: null,
      quality_flag: 'UNVERIFIED',
      source_reference: null,
      ...(quality ? { parameter: 'EC', ec_basis: 'UNKNOWN', method_reference: null } : { vertical_datum: null }),
    };
  }
  const input = {
    schema_version: 1,
    is_demo: false,
    gate_code: code,
    mode: 'INTAKE',
    evaluation_mode: 'SIMULATION',
    data_kind: 'SIMULATION',
    quality_flag: 'UNVERIFIED',
    observations,
    recommendation: null,
    actuator_command: null,
    requires_operator_review: true,
  };
  const policy = {
    schema_version: 1,
    is_demo: false,
    gate_code: code,
    approval: { status: 'DRAFT', reference: null },
    parameter: { name: 'EC', unit: 'mS/m', ec_basis: 'UNKNOWN' },
    vertical_datum: null,
    allowed_modes: ['INTAKE', 'DRAIN'],
    allow_drainage_with_saline_outside: false,
    quality_thresholds: {
      open_below: null,
      close_at_or_above: null,
    },
    levels: {},
  };
  return {
    sourceKind: 'EMPTY_SIMULATION_TEMPLATE',
    yearMonth: null,
    simulatedOutsideEc: null,
    payload: validateDraftSubmissionPayload({ gate_code: code, input, policy }, code),
  };
}

export function validateDraftSubmissionPayload(payload, expectedGateCode) {
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) {
    throw new Error('Dữ liệu bản nháp không hợp lệ.');
  }
  if (!expectedGateCode || payload.gate_code !== expectedGateCode) {
    throw new Error('Mã cống của bản nháp không khớp cống đang chọn.');
  }
  if (!payload.input || typeof payload.input !== 'object' || !payload.policy || typeof payload.policy !== 'object') {
    throw new Error('Bản nháp phải gồm đủ đối tượng input và policy.');
  }
  if (!Number.isInteger(payload.input.schema_version) || payload.input.schema_version !== 1 ||
      !Number.isInteger(payload.policy.schema_version) || payload.policy.schema_version !== 1) {
    throw new Error('schema_version của input và policy phải bằng 1.');
  }
  if (payload.input.gate_code !== expectedGateCode || payload.policy.gate_code !== expectedGateCode) {
    throw new Error('gate_code trong body, input và policy phải thống nhất với cống đang chọn.');
  }
  assertFiniteJson(payload, expectedGateCode);
  validateGateDraftPair(payload.input, payload.policy, expectedGateCode);
  const encoded = new TextEncoder().encode(JSON.stringify([payload.input, payload.policy])).byteLength;
  if (encoded > MAX_PAYLOAD_BYTES) {
    throw new Error('Bản nháp vượt giới hạn dung lượng 240 KB trước khi gửi.');
  }
  return { gate_code: expectedGateCode, input: payload.input, policy: payload.policy };
}

export function describeGateDraftError(error) {
  const status = error?.status;
  if (status === 401) return 'Chưa đăng nhập hoặc phiên đã hết hạn (HTTP 401). Vui lòng đăng nhập lại bằng tài khoản cán bộ.';
  if (status === 403) return 'Không đủ quyền truy cập bản nháp hồ sơ cống (HTTP 403).';
  if (status === 413) return 'Bản nháp hồ sơ vượt giới hạn dung lượng 256 KiB (HTTP 413).';
  if (status === 422) return `Dữ liệu bản nháp không hợp lệ (HTTP 422): ${error.message}`;
  if (status === 503) return `Kho lưu trữ PostgreSQL DSS chưa sẵn sàng hoặc đang tắt ghi (HTTP 503): ${error.message}`;
  return `Lỗi thao tác bản nháp hồ sơ: ${error?.message || 'Không kết nối được máy chủ.'}`;
}

function formatCreatedAt(iso) {
  if (!iso) return '—';
  const parsed = Date.parse(iso);
  if (!Number.isFinite(parsed)) return String(iso);
  return `${new Date(parsed).toLocaleString('vi-VN', { timeZone: TIME_ZONE })} (UTC+7)`;
}

export function createGateDrafts(
  host,
  {
    role = ROLE_PUBLIC,
    api = workspaceAPI,
    downloadFile = save,
    pageLimit = PAGE_LIMIT,
  } = {},
) {
  const noop = { setGate() {}, setSimulationFrame() {}, reload: async () => {}, destroy() {} };
  if (!host) return noop;
  if (role === ROLE_PUBLIC) {
    host.replaceChildren();
    host.hidden = true;
    return noop;
  }

  host.hidden = false;
  const listRequests = createRequestGate();
  const saveRequests = createRequestGate();
  let currentGate = null;
  let simulationFrame = null;
  let items = [];
  let total = 0;
  let offset = 0;
  let loading = false;
  let saving = false;
  let disposed = false;

  const panel = node('section', undefined, 'panel gate-drafts-panel');
  panel.append(
    node('span', 'BẢN NHÁP MÔ PHỎNG · KHÔNG PHẢI KẾT LUẬN VẬN HÀNH', 'tag'),
    node('h3', 'Bản nháp hồ sơ cống'),
    node(
      'p',
      'Khu vực chỉ dành cho cán bộ. Bản nháp lưu ngữ cảnh mô phỏng (evaluation_mode = SIMULATION) vào PostgreSQL, tách biệt hoàn toàn với bộ số đo thực tế nhập ở Phần B và không tự biến EC mô phỏng ngoài cống thành số đo thực địa.',
      'subtle',
    ),
  );

  const previewNote = node('p', 'Chọn một cống để xem và lưu bản nháp mô phỏng.', 'notice');
  const actions = node('div', undefined, 'download-links');
  const saveButton = node('button', 'Lưu bản nháp mô phỏng');
  saveButton.type = 'button';
  saveButton.disabled = true;
  const refreshButton = node('button', 'Làm mới danh sách', 'secondary');
  refreshButton.type = 'button';
  refreshButton.disabled = true;
  const loadMoreButton = node('button', 'Tải thêm bản nháp', 'secondary');
  loadMoreButton.type = 'button';
  loadMoreButton.hidden = true;
  actions.append(saveButton, refreshButton, loadMoreButton);

  const saveStatus = node('p', '', 'subtle');
  saveStatus.setAttribute('role', 'status');
  const listStatus = node('p', 'Chọn một cống để xem danh sách bản nháp.', 'subtle');
  listStatus.setAttribute('role', 'status');

  const tableWrap = node('div', undefined, 'table-wrap');
  tableWrap.hidden = true;
  const table = node('table');
  const thead = node('thead');
  const headerRow = node('tr');
  for (const title of ['Thời điểm lưu', 'Trạng thái nháp', 'Ngữ cảnh mô phỏng', 'Xác minh máy chủ', 'Chi tiết']) {
    const th = node('th', title);
    th.scope = 'col';
    headerRow.append(th);
  }
  thead.append(headerRow);
  const tbody = node('tbody');
  table.append(thead, tbody);
  tableWrap.append(table);

  panel.append(previewNote, actions, saveStatus, listStatus, tableWrap);
  host.replaceChildren(panel);

  function updateControls() {
    const hasGate = Boolean(currentGate?.gate_code);
    saveButton.disabled = !hasGate || saving;
    refreshButton.disabled = !hasGate || loading;
    const hasMore = hasGate && items.length < total;
    loadMoreButton.hidden = !hasMore;
    loadMoreButton.disabled = loading || !hasMore;
  }

  function updateDraftSourcePreview() {
    if (!currentGate?.gate_code) {
      previewNote.textContent = 'Chọn một cống để xem và lưu bản nháp mô phỏng.';
      return;
    }
    const frameGate = Array.isArray(simulationFrame?.gates)
      ? simulationFrame.gates.find(item => item?.gate_code === currentGate.gate_code)
      : null;
    if (frameGate && Number.isFinite(frameGate.simulated_outside_ec_mS_m) && simulationFrame?.year_month) {
      previewNote.textContent = `Cống ${currentGate.gate_code} · nguồn nháp sẵn có: mô phỏng không gian tháng ${simulationFrame.year_month}, EC mô phỏng ngoài cống ${num(frameGate.simulated_outside_ec_mS_m)} mS/m (dữ liệu SIMULATION, không đưa vào Phần B và không phải kết luận vận hành).`;
    } else {
      previewNote.textContent = `Cống ${currentGate.gate_code} · chưa có EC mô phỏng không gian cho cống này; nút Lưu sẽ tạo bản nháp khung mô phỏng trống (schema_version = 1, mọi số đo để trống, không điền số đo thực địa).`;
    }
  }

  function renderRows() {
    tbody.replaceChildren();
    tableWrap.hidden = !items.length;
    for (const draft of items) {
      const row = node('tr');
      const simCtx = draft.input?.simulation_context || draft.input?.observations?.outside_quality?.simulation_context;
      const contextText = simCtx
        ? `Mô phỏng ${simCtx.year_month || '—'} · EC ngoài ${num(simCtx.simulated_outside_ec_mS_m)} mS/m (không phải thực đo)`
        : 'Khung bản nháp mô phỏng trống (không phải thực đo)';
      const statusText = `${draft.status || 'DRAFT'} · Bản nháp mô phỏng`;
      const verifiedText = draft.declarations_verified_by_server === true
        ? 'Đã xác minh'
        : 'Chưa xác minh (nháp)';

      for (const value of [formatCreatedAt(draft.created_at), statusText, contextText, verifiedText]) {
        row.append(node('td', value));
      }
      const detailCell = node('td');
      const details = node('details');
      details.append(node('summary', `Mã ${String(draft.draft_id || '—').slice(0, 8)}…`));
      const pre = node('pre', JSON.stringify({ gate_code: draft.gate_code, input: draft.input, policy: draft.policy }, null, 2), 'json-result');
      details.append(pre);
      const exportBtn = node('button', 'JSON ↓', 'text-button');
      exportBtn.type = 'button';
      exportBtn.addEventListener('click', () => {
        downloadFile(`${draft.gate_code}_draft_${draft.draft_id || 'saved'}.json`, draft);
      });
      detailCell.append(details, exportBtn);
      row.append(detailCell);
      tbody.append(row);
    }
  }

  async function loadDrafts(append = false) {
    if (disposed || !currentGate?.gate_code) return;
    const gateCode = currentGate.gate_code;
    const req = listRequests.next();
    const requestOffset = append ? offset : 0;
    loading = true;
    if (!append) {
      items = [];
      total = 0;
      offset = 0;
      renderRows();
      listStatus.textContent = `Đang tải bản nháp hồ sơ của cống ${gateCode}…`;
    } else {
      listStatus.textContent = `Đang tải thêm bản nháp (${items.length}/${total}) của cống ${gateCode}…`;
    }
    updateControls();

    try {
      const params = new URLSearchParams({
        gate_code: gateCode,
        limit: String(pageLimit),
        offset: String(requestOffset),
      });
      const data = await api(`/gate-drafts?${params}`, req);
      if (disposed || !req.isCurrent() || currentGate?.gate_code !== gateCode) return;
      if (!data || !Array.isArray(data.items) || !Number.isSafeInteger(data.total) || data.total < 0) {
        throw new Error('Phản hồi danh sách bản nháp không đúng cấu trúc.');
      }
      const matching = data.items.filter(item => item?.gate_code === gateCode);
      if (matching.length !== data.items.length) {
        throw new Error('Danh sách bản nháp trả về chứa bản ghi không khớp mã cống đang chọn.');
      }
      items = append ? [...items, ...matching] : matching;
      total = data.total;
      offset = requestOffset + matching.length;
      renderRows();
      if (!items.length) {
        listStatus.textContent = `Chưa có bản nháp hồ sơ nào cho cống ${gateCode}.`;
      } else {
        listStatus.textContent = `Đang hiển thị ${items.length}/${total} bản nháp mô phỏng của cống ${gateCode} (tách khỏi Phần B và không phải kết luận vận hành).`;
      }
    } catch (error) {
      if (disposed || !req.isCurrent() || currentGate?.gate_code !== gateCode || error?.name === 'AbortError') return;
      listStatus.textContent = describeGateDraftError(error);
    } finally {
      if (!disposed && req.isCurrent()) {
        loading = false;
        updateControls();
      }
    }
  }

  async function saveDraft() {
    if (disposed || saving || !currentGate?.gate_code) return;
    const gate = currentGate;
    const gateCode = gate.gate_code;
    let built;
    try {
      built = buildGateSimulationDraftPayload({ gate, simulationFrame });
    } catch (error) {
      saveStatus.textContent = error.message;
      return;
    }

    const req = saveRequests.next();
    saving = true;
    updateControls();
    saveStatus.textContent = `Đang lưu bản nháp mô phỏng cho cống ${gateCode}…`;

    try {
      const saved = await api('/gate-drafts', { ...req, method: 'POST', body: built.payload });
      if (disposed || !req.isCurrent() || currentGate?.gate_code !== gateCode) return;
      saveStatus.textContent = `Đã lưu bản nháp mô phỏng ${saved?.draft_id || ''} cho cống ${gateCode} (${built.sourceKind === 'SPATIAL_SIMULATION' ? `mô phỏng tháng ${built.yearMonth}` : 'khung mô phỏng trống'}). Bản nháp chưa phải kết luận vận hành.`;
      await loadDrafts(false);
    } catch (error) {
      if (disposed || !req.isCurrent() || currentGate?.gate_code !== gateCode || error?.name === 'AbortError') return;
      saveStatus.textContent = describeGateDraftError(error);
    } finally {
      if (!disposed && req.isCurrent()) {
        saving = false;
        updateControls();
      }
    }
  }

  const onSave = () => saveDraft();
  const onRefresh = () => loadDrafts(false);
  const onLoadMore = () => loadDrafts(true);
  saveButton.addEventListener('click', onSave);
  refreshButton.addEventListener('click', onRefresh);
  loadMoreButton.addEventListener('click', onLoadMore);

  return {
    setGate(gate) {
      const nextCode = gate?.gate_code || null;
      const changed = nextCode !== (currentGate?.gate_code || null);
      currentGate = gate?.gate_code ? gate : null;
      updateDraftSourcePreview();
      if (!currentGate) {
        listRequests.next();
        saveRequests.next();
        loading = false;
        saving = false;
        items = [];
        total = 0;
        offset = 0;
        renderRows();
        saveStatus.textContent = '';
        listStatus.textContent = 'Chọn một cống để xem danh sách bản nháp.';
        updateControls();
        return;
      }
      if (changed) {
        listRequests.next();
        saveRequests.next();
        saving = false;
        saveStatus.textContent = '';
        loadDrafts(false);
      } else {
        updateControls();
      }
    },
    setSimulationFrame(frame) {
      simulationFrame = frame || null;
      updateDraftSourcePreview();
    },
    reload: () => loadDrafts(false),
    destroy() {
      disposed = true;
      listRequests.next();
      saveRequests.next();
      items = [];
      total = 0;
      offset = 0;
      currentGate = null;
      simulationFrame = null;
      saveButton.removeEventListener('click', onSave);
      refreshButton.removeEventListener('click', onRefresh);
      loadMoreButton.removeEventListener('click', onLoadMore);
      host.replaceChildren();
      host.hidden = true;
    },
  };
}
