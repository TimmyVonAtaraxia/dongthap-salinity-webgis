import assert from 'node:assert/strict';
import test from 'node:test';
import { readFileSync } from 'node:fs';
import { createPublicApprovedFieldMeasurements, toPublicApprovedFieldMeasurement } from '../frontend/src/features/field-measurements/public-approved-field-measurements.js';
import { createFieldMeasurementReviewQueue } from '../frontend/src/features/field-measurements/field-measurement-review-queue.js';
import { createForecastIssuePanel, describeIssueApiError, summarizeIssueTriggerResponse } from '../frontend/src/features/forecast-issue-panel.js';
import { createGateTemplates } from '../frontend/src/features/gate-templates.js';
import { buildGateSimulationDraftPayload, createGateDrafts, describeGateDraftError, validateDraftSubmissionPayload } from '../frontend/src/features/gate-drafts.js';
import { createGateDossiers } from '../frontend/src/features/gate-dossiers.js';
import { APIError } from '../frontend/src/api.js';
import { ROLE_FIELD_STAFF, ROLE_INSPECTOR, ROLE_PUBLIC, roleCanViewSection } from '../frontend/src/auth/auth-roles.js';

const flush = () => new Promise(resolve => setImmediate(resolve));

class MockElement extends EventTarget {
  children = [];
  dataset = {};
  hidden = false;
  disabled = false;
  _text = '';
  _value;
  constructor(tag) {
    super();
    this.tagName = tag;
  }
  set textContent(value) {
    this._text = String(value);
    this.children = [];
  }
  get textContent() {
    return [this._text, ...this.children.map(child => child.textContent)].filter(Boolean).join(' ');
  }
  set value(value) {
    this._value = String(value);
  }
  get value() {
    return this._value ?? (this.tagName === 'select' ? this.children[0]?.value || '' : '');
  }
  setAttribute(name, value) {
    this[name] = value;
  }
  append(...children) {
    this.children.push(...children);
  }
  replaceChildren(...children) {
    this._text = '';
    this.children = [...children];
    this._value = undefined;
  }
  focus() {}
}

const walkNodes = root => [root, ...root.children.flatMap(walkNodes)];

function withMockDom(t, extraIds = []) {
  const previous = Object.fromEntries(
    ['window', 'document', 'location', 'CustomEvent', 'fetch'].map(key => [key, globalThis[key]]),
  );
  const elements = new Map(extraIds.map(id => [id, new MockElement(id === 'gateSelect' ? 'select' : 'div')]));
  const doc = new EventTarget();
  doc.createElement = tag => new MockElement(tag);
  doc.getElementById = id => elements.get(id) || null;
  globalThis.document = doc;
  globalThis.window = new EventTarget();
  globalThis.location = { hash: '' };
  globalThis.CustomEvent = class extends Event {
    constructor(type, options = {}) {
      super(type);
      this.detail = options.detail;
    }
  };
  t.after(() => {
    for (const [key, value] of Object.entries(previous)) {
      if (value === undefined) delete globalThis[key];
      else globalThis[key] = value;
    }
  });
  return { elements, doc };
}

test('CN22 public approved measurements paginate by cursor, strip internal fields, and keep page 1 on error', async t => {
  withMockDom(t);
  const host = new MockElement('div');
  const published = [];
  window.addEventListener('workspace:approved-field-measurements', event => published.push(event.detail));

  const calls = [];
  let failSecondPage = false;
  const page1 = {
    items: [
      {
        measurement_id: 'm-1',
        observed_at: '2026-11-15T09:30:00+07:00',
        ec_mS_m: 120.5,
        unit_original: 'µS/cm',
        ec_basis: 'EC25',
        position_kind: 'RIVER',
        flags: ['REVIEW_HIGH'],
        longitude: 106.35,
        latitude: 10.35,
        status: 'APPROVED',
        submitted_by: 'secret_staff',
        reviewer: 'secret_inspector',
        device: 'HANNA-999',
        review_note: 'Nội bộ không công khai',
      },
    ],
    total: 2,
    has_more: true,
    next_cursor: {
      before_submitted_at: '2026-11-15T10:00:00+07:00',
      before_measurement_id: '00000000-0000-0000-0000-000000000001',
    },
  };
  const page2 = {
    items: [
      {
        measurement_id: 'm-2',
        observed_at: '2026-11-14T08:00:00+07:00',
        ec_mS_m: 45,
        unit_original: 'mS/m',
        ec_basis: 'RAW',
        position_kind: 'FIELD',
        flags: [],
        longitude: 105.9,
        latitude: 10.4,
        status: 'APPROVED',
      },
    ],
    total: 2,
    has_more: false,
    next_cursor: null,
  };

  const view = createPublicApprovedFieldMeasurements(host, {
    pageSize: 1,
    loadPage: async cursor => {
      calls.push(cursor);
      if (cursor && failSecondPage) throw new APIError('Mất kết nối tạm thời', 503);
      return cursor ? page2 : page1;
    },
  });
  t.after(() => view.destroy());
  await flush();

  assert.equal(calls.length, 1);
  assert.equal(calls[0], null);
  assert.equal(view.getItems().length, 1);
  assert.equal('submitted_by' in view.getItems()[0], false);
  assert.equal('reviewer' in view.getItems()[0], false);
  assert.equal('device' in view.getItems()[0], false);
  assert.equal('review_note' in view.getItems()[0], false);
  assert.doesNotMatch(host.textContent, /secret_staff|secret_inspector|HANNA-999|Nội bộ không công khai/);
  assert.doesNotMatch(host.textContent, /Loại vị trí|Cờ chất lượng|Mã phiếu|\bRIVER\b|REVIEW_HIGH|\bm-1\b/);
  assert.match(host.textContent, /1\/2 phiếu đã duyệt/);
  assert.match(host.textContent, /không phải quan trắc MRC/);
  assert.equal(published.at(-1).length, 1);

  const loadMoreBtn = walkNodes(host).find(el => el.tagName === 'button' && el.textContent.includes('Tải thêm'));
  assert.equal(loadMoreBtn.hidden, false);

  failSecondPage = true;
  loadMoreBtn.dispatchEvent(new Event('click'));
  await flush();
  assert.equal(view.getItems().length, 1, 'failed page 2 retains already loaded page 1');
  assert.match(host.textContent, /Mất kết nối tạm thời/);

  failSecondPage = false;
  loadMoreBtn.dispatchEvent(new Event('click'));
  await flush();
  assert.equal(calls.length, 3);
  assert.deepEqual(calls[2], page1.next_cursor);
  assert.equal(view.getItems().length, 2);
  assert.equal(loadMoreBtn.hidden, true);
  assert.equal(published.at(-1).length, 2);
  assert.equal(toPublicApprovedFieldMeasurement({ status: 'PENDING', measurement_id: 'x' }), null);
});

test('CN16 role visibility separates INSPECTOR trigger from FIELD_STAFF ledger and handles per-station mixed 201 responses', async t => {
  withMockDom(t);
  assert.equal(roleCanViewSection(ROLE_PUBLIC, 'forecasts'), false);
  assert.equal(roleCanViewSection(ROLE_PUBLIC, 'data-quality'), false);
  assert.equal(roleCanViewSection(ROLE_PUBLIC, 'overview'), false);
  assert.equal(roleCanViewSection(ROLE_PUBLIC, 'data-explorer'), false);
  assert.equal(roleCanViewSection(ROLE_PUBLIC, 'data-explorer'), false);
  assert.equal(roleCanViewSection(ROLE_PUBLIC, 'gates'), true);
  assert.equal(roleCanViewSection(ROLE_PUBLIC, 'observations'), true);
  assert.equal(roleCanViewSection(ROLE_FIELD_STAFF, 'forecasts'), true);
  assert.equal(roleCanViewSection(ROLE_INSPECTOR, 'forecasts'), true);

  let currentRole = ROLE_FIELD_STAFF;
  const host = new MockElement('div');
  let loadCount = 0;
  const issueCalls = [];
  let releaseIssue = null;

  const panel = createForecastIssuePanel(host, {
    role: () => currentRole,
    defaultMonth: () => '2027-01',
    load: async () => {
      loadCount += 1;
      return { items: [], summary: { by_source: { MRC: {}, FIELD_APPROVED: {} } } };
    },
    issue: payload => new Promise(resolve => {
      issueCalls.push(payload);
      releaseIssue = resolve;
    }),
  });
  t.after(() => panel.destroy());
  await flush();

  assert.equal(issueCalls.length, 0, 'opening panel never auto-POSTs forecast issues');
  const triggerSection = walkNodes(host).find(el => el.className === 'mv-issue-trigger');
  assert.equal(triggerSection.hidden, true, 'FIELD_STAFF does not see issue trigger controls');

  currentRole = ROLE_INSPECTOR;
  window.dispatchEvent(new CustomEvent('workspace:auth-changed', { detail: { role: ROLE_INSPECTOR } }));
  assert.equal(triggerSection.hidden, false, 'INSPECTOR sees issue trigger controls');

  const openConfirmBtn = walkNodes(triggerSection).find(el => el.tagName === 'button' && el.textContent.includes('Phát hành dự báo theo lịch'));
  const confirmBox = walkNodes(triggerSection).find(el => el.className === 'mv-issue-confirm');
  const confirmBtn = walkNodes(confirmBox).find(el => el.tagName === 'button' && el.textContent.includes('Xác nhận phát hành'));
  const cancelBtn = walkNodes(confirmBox).find(el => el.tagName === 'button' && el.textContent.includes('Hủy'));

  assert.equal(confirmBox.hidden, true);
  openConfirmBtn.dispatchEvent(new Event('click'));
  assert.equal(confirmBox.hidden, false);
  assert.match(confirmBox.textContent, /khác với chạy dự báo đa biến hoặc lưu lượt chạy thủ công/);

  cancelBtn.dispatchEvent(new Event('click'));
  assert.equal(confirmBox.hidden, true);
  assert.equal(issueCalls.length, 0);

  openConfirmBtn.dispatchEvent(new Event('click'));
  confirmBtn.dispatchEvent(new Event('click'));
  confirmBtn.dispatchEvent(new Event('click')); // duplicate click while locked must be ignored
  assert.equal(issueCalls.length, 1);
  assert.deepEqual(issueCalls[0], { target_month: '2027-01', schedule_code: 'MONTHLY_D06_PREV' });
  assert.equal(openConfirmBtn.disabled, true);
  assert.equal(confirmBtn.disabled, true);

  const loadsBeforeIssue = loadCount;
  releaseIssue({
    schedule_code: 'MONTHLY_D06_PREV',
    target_month: '2027-01',
    items: [
      { station: 'MYTHO', status: 'ON_TIME', predicted_ec_mS_m: 42.5, issue_id: 'iss-1', issued_at: '2026-12-06T09:05:00+07:00' },
      { station: 'MYTHUAN', status: 'MISSED', http_status: 422, reason: 'Chưa đủ khí tượng t-2' },
      { station: 'TANCHAU', status: 'ERROR', http_status: 409, reason: 'Slot TANCHAU 2027-01 đã có một bản phát hành.' },
    ],
  });
  await flush();
  await flush();

  assert.equal(openConfirmBtn.disabled, false);
  assert.equal(loadCount, loadsBeforeIssue + 1, 'reloads ledger after issuing');
  assert.match(triggerSection.textContent, /kết quả hỗn hợp/);
  assert.doesNotMatch(triggerSection.textContent, /đã phát hành cho cả 3 trạm/);
  assert.match(triggerSection.textContent, /MYTHO.*ON_TIME/);
  assert.match(triggerSection.textContent, /MYTHUAN.*MISSED.*422/);
  assert.match(triggerSection.textContent, /TANCHAU.*ERROR.*409/);

  // Switching role away from INSPECTOR hides controls and clears results
  currentRole = ROLE_FIELD_STAFF;
  window.dispatchEvent(new CustomEvent('workspace:auth-changed', { detail: { role: ROLE_FIELD_STAFF } }));
  assert.equal(triggerSection.hidden, true);
  assert.doesNotMatch(triggerSection.textContent, /iss-1/);

  // Verify error descriptions for 401/403/409/422/503 and summarize helper
  assert.match(describeIssueApiError(new APIError('Unauthorized', 401)), /401/);
  assert.match(describeIssueApiError(new APIError('Forbidden', 403)), /403/);
  assert.match(describeIssueApiError(new APIError('Conflict', 409)), /409/);
  assert.match(describeIssueApiError(new APIError('Unprocessable', 422)), /422/);
  assert.match(describeIssueApiError(new APIError('Unavailable', 503)), /503/);
  const allMissed = summarizeIssueTriggerResponse({
    target_month: '2027-02',
    items: [
      { station: 'MYTHO', status: 'ERROR', http_status: 422, reason: 'Chưa đến lịch' },
      { station: 'MYTHUAN', status: 'ERROR', http_status: 422, reason: 'Chưa đến lịch' },
      { station: 'TANCHAU', status: 'ERROR', http_status: 422, reason: 'Chưa đến lịch' },
    ],
  });
  assert.equal(allMissed.succeededCount, 0);
  assert.equal(allMissed.failedCount, 3);
});

test('CN16 ordinary forecast UI uses "thời điểm chạy" instead of "phát hành" for ad-hoc predictions', () => {
  const mvSource = readFileSync(new URL('../frontend/src/features/multivariate-forecast.js', import.meta.url), 'utf8');
  const historySource = readFileSync(new URL('../frontend/src/features/prediction-history.js', import.meta.url), 'utf8');
  assert.match(mvSource, /thời điểm chạy \$\{textValue\(data\.issued_at\)\}/);
  assert.doesNotMatch(mvSource, /· phát hành \$\{textValue\(data\.issued_at\)\}/);
  assert.match(historySource, /Thời điểm chạy: \$\{prediction\.issued_at\}/);
  assert.doesNotMatch(historySource, /Phát hành: \$\{prediction\.issued_at\}/);
});

test('CN26 gate drafts ignore late responses after switching gates, validate payloads, stay hidden for PUBLIC, and never fill Phần B', async t => {
  const { elements } = withMockDom(t, [
    'gateSelect', 'gateInfo', 'gateContextStatus',
    'databaseGateStatus', 'gateIntakeScreeningHost',
    'gateTemplatesHost', 'gateDraftsHost',
  ]);

  const pendingDraftGets = new Map();
  const postCalls = [];
  const templateCalls = [];
  globalThis.fetch = async (path, options = {}) => {
    const url = new URL(path, 'https://test.invalid');
    if (url.pathname === '/api/v1/workspace/gate-drafts' && (options.method || 'GET') === 'GET') {
      const code = url.searchParams.get('gate_code');
      return new Promise(resolve => {
        pendingDraftGets.set(code, result => resolve({ ok: true, status: 200, json: async () => result }));
      });
    }
    if (url.pathname === '/api/v1/workspace/gate-drafts' && options.method === 'POST') {
      const body = JSON.parse(options.body);
      postCalls.push({ pathname: url.pathname, body });
      return { ok: true, status: 200, json: async () => ({ draft_id: 'draft-new-1', ...body, created_at: '2026-11-27T12:00:00+07:00', status: 'DRAFT', declarations_verified_by_server: false }) };
    }
    if (url.pathname.startsWith('/api/v1/workspace/gate-template/')) {
      templateCalls.push(url.pathname + url.search);
      return { ok: true, status: 200, json: async () => ({ schema_version: 1, gate_code: url.searchParams.get('gate_code') }) };
    }
    return { ok: true, status: 200, json: async () => ({ items: [] }) };
  };

  // 1. PUBLIC gets the screening tools but no gate drafts, and makes zero draft API calls
  const publicApp = createGateDossiers({}, ROLE_PUBLIC);
  await publicApp.load([{ gate_code: 'G_A', gate_name: 'Cống A' }, { gate_code: 'G_B', gate_name: 'Cống B' }]);
  assert.equal(elements.get('gateDraftsHost').hidden, true);
  assert.equal(pendingDraftGets.size, 0);
  assert.equal(templateCalls.length, 0, 'selecting gate does not auto-fetch templates');
  assert.equal(walkNodes(elements.get('gateIntakeScreeningHost')).some(el => el.className?.includes('gate-rule-profile')), true);
  publicApp.destroy();

  // 2. FIELD_STAFF sees gate drafts; switching gate A -> B ignores stale response from A
  const frame = {
    simulation_layer: true,
    year_month: '2026-08',
    thresholds: { open_below_ec_ms_m: 100, close_at_or_above_ec_ms_m: 150 },
    gates: [{ gate_code: 'G_B', gate_name: 'Cống B', simulated_outside_ec_mS_m: 135 }],
  };
  const staffApp = createGateDossiers({}, ROLE_FIELD_STAFF, { initialSimulationFrame: frame });
  await staffApp.load([{ gate_code: 'G_A', gate_name: 'Cống A' }, { gate_code: 'G_B', gate_name: 'Cống B' }]);
  assert.equal(elements.get('gateDraftsHost').hidden, false);
  assert.equal(pendingDraftGets.has('G_A'), true);

  // Switch to G_B before G_A resolves
  elements.get('gateSelect').value = 'G_B';
  elements.get('gateSelect').dispatchEvent(new Event('change'));
  assert.equal(pendingDraftGets.has('G_B'), true);

  // Resolve G_B first, then resolve stale G_A later
  pendingDraftGets.get('G_B')({
    items: [{ draft_id: 'draft-b-1', gate_code: 'G_B', input: { gate_code: 'G_B' }, policy: { gate_code: 'G_B' }, created_at: '2026-11-27T10:00:00+07:00', status: 'DRAFT', declarations_verified_by_server: false }],
    total: 1, limit: 20, offset: 0,
  });
  await flush();
  pendingDraftGets.get('G_A')({
    items: [{ draft_id: 'draft-a-stale', gate_code: 'G_A', input: { gate_code: 'G_A' }, policy: { gate_code: 'G_A' }, created_at: '2026-11-27T09:00:00+07:00', status: 'DRAFT', declarations_verified_by_server: false }],
    total: 1, limit: 20, offset: 0,
  });
  await flush();

  const draftsText = elements.get('gateDraftsHost').textContent;
  assert.match(draftsText, /Cống B/);
  assert.doesNotMatch(draftsText, /draft-a-|Cống A/);

  // Save spatial draft for G_B: verify POST URL, schema_version=1, simulation provenance, and Phần B exteriorEcMsM stays blank
  const saveBtn = walkNodes(elements.get('gateDraftsHost')).find(el => el.tagName === 'button' && el.textContent.includes('Lưu bản nháp'));
  saveBtn.dispatchEvent(new Event('click'));
  await flush();
  assert.equal(postCalls.length, 1);
  assert.equal(postCalls[0].pathname, '/api/v1/workspace/gate-drafts');
  assert.equal(postCalls[0].body.gate_code, 'G_B');
  assert.equal(postCalls[0].body.input.schema_version, 1);
  assert.equal(postCalls[0].body.policy.schema_version, 1);
  assert.equal(postCalls[0].body.input.evaluation_mode, 'SIMULATION');
  assert.equal(postCalls[0].body.input.observations.outside_quality.value, 135);
  assert.equal(postCalls[0].body.input.observations.outside_quality.observed_at, null);

  const exteriorInput = walkNodes(elements.get('gateIntakeScreeningHost')).find(el => el.name === 'exteriorEcMsM');
  assert.equal(exteriorInput.value, '', 'simulated EC must never populate Phần B field measurement');

  // Destroying (role -> PUBLIC) clears and hides drafts
  staffApp.destroy();
  assert.equal(elements.get('gateDraftsHost').hidden, true);
  assert.equal(elements.get('gateDraftsHost').children.length, 0);
});

test('CN26 payload validation rejects NaN, Infinity, wrong schema_version, and gate_code mismatches', () => {
  const valid = buildGateSimulationDraftPayload({ gate: { gate_code: 'G1' } }).payload;
  assert.equal(valid.gate_code, 'G1');
  assert.equal(valid.input.schema_version, 1);
  assert.equal(valid.policy.schema_version, 1);

  assert.throws(() => validateDraftSubmissionPayload({ ...valid, input: { ...valid.input, schema_version: 2 } }, 'G1'));
  assert.throws(() => validateDraftSubmissionPayload({ ...valid, policy: { ...valid.policy, gate_code: 'OTHER' } }, 'G1'));
  assert.throws(() => validateDraftSubmissionPayload({
    ...valid,
    policy: { ...valid.policy, quality_thresholds: { open_below: Number.NaN, close_at_or_above: 150 } },
  }, 'G1'));
  assert.throws(() => validateDraftSubmissionPayload({
    ...valid,
    policy: { ...valid.policy, quality_thresholds: { open_below: 100, close_at_or_above: Number.POSITIVE_INFINITY } },
  }, 'G1'));
  assert.match(describeGateDraftError(new APIError('Too large', 413)), /413/);
  assert.match(describeGateDraftError(new APIError('Invalid', 422)), /422/);
  assert.match(describeGateDraftError(new APIError('Disabled', 503)), /503/);
});

test('CN25 gate templates only fetch on click, attach gate_code, and download JSON files', async t => {
  withMockDom(t);
  const host = new MockElement('div');
  const requested = [];
  const savedFiles = [];
  const templates = createGateTemplates(host, {
    api: async path => {
      requested.push(path);
      return { schema_version: 1, gate_code: 'CONG_01' };
    },
    downloadFile: (filename, data) => savedFiles.push({ filename, data }),
  });
  t.after(() => templates.destroy());

  templates.setGate({ gate_code: 'CONG_01', gate_name: 'Cống 01' });
  assert.equal(requested.length, 0);
  assert.doesNotMatch(host.textContent, /tải PDF/i);

  const buttons = walkNodes(host).filter(el => el.tagName === 'button');
  assert.deepEqual(buttons.map(btn => btn.dataset.templateKind), ['input', 'policy', 'link']);

  for (const btn of buttons) {
    btn.dispatchEvent(new Event('click'));
    await flush();
  }
  assert.deepEqual(requested, [
    '/gate-template/input?gate_code=CONG_01',
    '/gate-template/policy?gate_code=CONG_01',
    '/gate-template/link?gate_code=CONG_01',
  ]);
  assert.deepEqual(savedFiles.map(file => file.filename), [
    'CONG_01_gate_input_template.json',
    'CONG_01_gate_policy_template.json',
    'CONG_01_station_gate_link_template.json',
  ]);
});

test('CN26 gate drafts pagination loads next page via offset without duplicating or losing gate filter', async t => {
  withMockDom(t);
  const host = new MockElement('div');
  const urls = [];
  const drafts = createGateDrafts(host, {
    role: ROLE_INSPECTOR,
    pageLimit: 1,
    api: async path => {
      urls.push(path);
      const isSecond = path.includes('offset=1');
      return {
        items: [{
          draft_id: isSecond ? 'd-2' : 'd-1',
          gate_code: 'G9',
          input: { gate_code: 'G9' },
          policy: { gate_code: 'G9' },
          created_at: isSecond ? '2026-11-26T08:00:00+07:00' : '2026-11-27T08:00:00+07:00',
          status: 'DRAFT',
          declarations_verified_by_server: false,
        }],
        total: 2,
        limit: 1,
        offset: isSecond ? 1 : 0,
      };
    },
  });
  t.after(() => drafts.destroy());

  drafts.setGate({ gate_code: 'G9', gate_name: 'Cống 9' });
  await flush();
  assert.equal(urls[0], '/gate-drafts?gate_code=G9&limit=1&offset=0');
  const moreBtn = walkNodes(host).find(el => el.tagName === 'button' && el.textContent.includes('Tải thêm bản nháp'));
  assert.equal(moreBtn.hidden, false);

  moreBtn.dispatchEvent(new Event('click'));
  await flush();
  assert.equal(urls[1], '/gate-drafts?gate_code=G9&limit=1&offset=1');
  assert.equal(moreBtn.hidden, true);
  assert.match(host.textContent, /2\/2 bản nháp/);
});

test('Inspector review queue shows full measurement details before approving or rejecting', async t => {
  withMockDom(t);
  const host = new MockElement('div');
  const reviewed = [];
  let refreshedApproved = 0;
  let focused = null;
  window.addEventListener('workspace:focus-coordinate', event => { focused = event.detail; });

  createFieldMeasurementReviewQueue(host, () => { refreshedApproved += 1; }, {
    listPending: async () => ({
      items: [{
        measurement_id: 'm-pending-1',
        longitude: 106.351234,
        latitude: 10.352345,
        ec_mS_m: 145.5,
        unit_original: 'µS/cm',
        ec_basis: 'EC25',
        calibrated_at: '2026-11-01',
        water_temp_degC: 27.4,
        observed_at: '2026-11-15T09:15:00+07:00',
        submitted_at: '2026-11-15T09:30:00+07:00',
        position_kind: 'RIVER',
        device: 'HANNA-HI98192',
        submitted_by: 'canbo_a',
        flags: ['REVIEW_HIGH'],
        status: 'PENDING',
      }],
      total: 1,
      has_more: false,
      next_cursor: null,
    }),
    submitReview: async (id, decision, note) => {
      reviewed.push({ id, decision, note });
      return { decision };
    },
  });
  await flush();

  const text = host.textContent;
  assert.match(text, /canbo_a/);
  assert.match(text, /HANNA-HI98192/);
  assert.match(text, /2026-11-01/);
  assert.match(text, /27,4 °C|27\.4 °C/);
  assert.match(text, /µS\/cm/);
  assert.match(text, /Chuẩn hóa 25°C/);
  assert.doesNotMatch(text, /EC25/);
  assert.match(text, /Trên sông/);
  assert.doesNotMatch(text, /\(RIVER\)|REVIEW_HIGH|m-pending-1/);
  assert.match(text, /Giá trị cao, cần xem kỹ/);
  assert.match(text, /10\.352345°B, 106\.351234°Đ/);

  const mapBtn = walkNodes(host).find(el => el.tagName === 'button' && el.textContent.includes('Xem tọa độ trên bản đồ'));
  mapBtn.dispatchEvent(new Event('click'));
  assert.equal(location.hash, 'observations');
  assert.deepEqual(focused.coordinate, [106.351234, 10.352345]);

  const noteInput = walkNodes(host).find(el => el.tagName === 'input');
  noteInput.value = 'Đã đối chiếu biên bản';
  const approveBtn = walkNodes(host).find(el => el.tagName === 'button' && el.textContent === 'Duyệt');
  approveBtn.dispatchEvent(new Event('click'));
  await flush();
  await flush();

  assert.deepEqual(reviewed, [{ id: 'm-pending-1', decision: 'APPROVED', note: 'Đã đối chiếu biên bản' }]);
  assert.equal(refreshedApproved, 1);
});

