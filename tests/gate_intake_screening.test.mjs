import assert from 'node:assert/strict';
import test from 'node:test';
import { createGateIntakeScreening } from '../frontend/src/features/gate-intake-screening.js';
import { evaluateGateIntakeCondition } from '../frontend/src/shared/gate-intake-rules.js';

class Element extends EventTarget {
  children = []; dataset = {}; checked = false; disabled = false; attributes = {}; _text = ''; _value = '';
  constructor(tag) { super(); this.tagName = tag; }
  set value(value) { this._value = String(value); } get value() { return this._value; }
  set textContent(value) { this._text = String(value); this.children = []; }
  get textContent() { return this._text + this.children.map(child => child.textContent).join(' '); }
  setAttribute(key, value) { this.attributes[key] = value; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this._text = ''; this.children = [...children]; }
}
function harness(t, serverEvaluate = payload => Promise.resolve(evaluateGateIntakeCondition(
  payload.measurement, payload.profile, payload.forecast_context, payload.now_iso)).then(result => ({
    status: result.status, criteriaChecks: result.criteriaChecks,
    effectiveMaxSampleAgeHours: result.forecastAdvisory.effectiveMaxSampleAgeHours,
  })), role = 'INSPECTOR', extraOptions = {}) {
  const previous = globalThis.document;
  const doc = new EventTarget(); doc.hidden = false; doc.createElement = tag => new Element(tag);
  globalThis.document = doc;
  const events = new EventTarget(), host = new Element('div'), timers = new Map();
  let clock = '2026-11-01T10:00:00Z', timerId = 0;
  const app = createGateIntakeScreening(host, { now: () => clock, eventTarget: events, documentTarget: doc,
    serverEvaluate, role, defaultUnit: 'ec',
    schedule: (callback, delay) => { timers.set(++timerId, { callback, delay }); return timerId; }, cancel: id => timers.delete(id), ...extraOptions });
  t.after(() => { app.destroy(); globalThis.document = previous; });
  const all = (root = host) => [root, ...root.children.flatMap(child => all(child))];
  const find = predicate => all().find(predicate);
  const control = name => find(item => item.name === name);
  const id = value => find(item => item.id === value);
  const fill = (patch = {}) => {
    for (const [name, value] of Object.entries({ exteriorEcMsM: 100, interiorEcMsM: 90, exteriorStageM: 1.2,
      interiorStageM: 1, measuredAtLocal: '2026-11-01T16:00', measuredBy: 'Phiếu đo 01', mechanicalStatus: 'READY', ...patch })) control(name).value = value;
    control('sameElevationDatum').checked = true;
  };
  const edit = (name, value) => { control(name).value = value; id('gateIntakeForm').dispatchEvent(new Event('input')); };
  return { app, host, events, doc, timers, all, control, id, fill, edit,
    setClock: value => { clock = value; }, select: patch => app.setGate({ gate_code: 'A', gate_name: 'Cống A', ...patch }) };
}

test('server agreement permits export and a mismatch blocks it', async t => {
  const h = harness(t); h.select(); h.fill(); h.app.evaluate();
  await new Promise(resolve => setImmediate(resolve));
  assert.match(h.id('gateIntakeServerStatus').textContent, /cùng kết quả/);
  assert.equal(h.all().find(item => item.textContent === 'Tải bảng kiểm tra JSON ↓').disabled, false);
  h.app.destroy();
  const mismatch = harness(t, async () => ({ status: 'NOT_SUITABLE', criteriaChecks: [] }));
  mismatch.select(); mismatch.fill(); mismatch.app.evaluate();
  await new Promise(resolve => setImmediate(resolve));
  assert.match(mismatch.id('gateIntakeServerStatus').textContent, /Kết quả khác nhau/);
  assert.equal(mismatch.all().find(item => item.textContent === 'Tải bảng kiểm tra JSON ↓').disabled, true);
});

test('server evaluation time replaces a stale local eligibility result', async t => {
  const serverTime = '2026-11-01T17:00:00Z';
  const h = harness(t, async payload => {
    const result = evaluateGateIntakeCondition(payload.measurement, payload.profile,
      payload.forecast_context, serverTime);
    return { status: result.status, statusTitle: result.statusTitle,
      summaryReason: result.summaryReason, criteriaChecks: result.criteriaChecks,
      effectiveMaxSampleAgeHours: result.forecastAdvisory.effectiveMaxSampleAgeHours,
      evaluatedAtIso: serverTime };
  });
  h.select(); h.fill();
  assert.equal(h.app.evaluate().status, 'ELIGIBLE_FOR_REVIEW');
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(h.app.getResult().status, 'INSUFFICIENT_OR_EXPIRED_DATA');
  assert.equal(h.id('gateIntakeConclusion').dataset.status, 'INSUFFICIENT_OR_EXPIRED_DATA');
  assert.equal(h.all().find(item => item.textContent === 'Tải bảng kiểm tra JSON ↓').disabled, false);
});

test('new screening shows distinct forecast and field sections with independent empty measurements', t => {
  const h = harness(t); h.select();
  assert.match(h.host.textContent, /Phần A/); assert.match(h.host.textContent, /Phần B/);
  h.app.setForecastContext({ mythoEc: 200, mythuanEc: 190, tanchauEc: 180, sourceModel: 'RF_compact', targetMonth: '2026-11' });
  h.app.setSpatialFrame({ gates: [{ gate_code: 'A', chainage_km: 60, simulated_outside_ec_mS_m: 99 }] });
  assert.equal(h.control('exteriorEcMsM').value, '');
  assert.equal(h.control('measuredAtLocal').value, '');
  assert.equal(h.control('sameElevationDatum').checked, false);
  assert.match(h.id('gateIntakeForecastSummary').textContent, /2 giờ/);
  assert.equal(h.app.evaluate().status, 'INSUFFICIENT_OR_EXPIRED_DATA');
});

test('form submission renders all criteria, human-readable units and exact GMT+7 expiry', t => {
  const h = harness(t); h.select(); h.fill();
  h.id('gateIntakeForm').dispatchEvent(new Event('submit', { cancelable: true }));
  const result = h.app.getResult();
  assert.equal(result.status, 'ELIGIBLE_FOR_REVIEW');
  assert.equal(result.measurementInput.measuredAtIso, '2026-11-01T16:00:00+07:00');
  assert.equal(result.validUntilIso, '2026-11-01T15:00:00.000Z');
  assert.equal(h.id('gateIntakeCriteria').children.length, 7);
  assert.match(h.id('gateIntakeCriteria').textContent, /≤ 156,25 mS\/m/);
  assert.match(h.id('gateIntakeCriteria').textContent, /≥ 0,05 m/);
  assert.match(h.id('gateIntakeConclusion').textContent, /Đề nghị xem xét lấy nước/);
  assert.match(h.id('gateIntakeExpiry').textContent, /GMT\+7/);
  assert.equal(h.app.getResult().forecastAdvisory.effectiveMaxSampleAgeHours, 6);
});

test('live forecast context immediately tightens a three-hour sample and restores normal lifetime on clear', t => {
  const h = harness(t); h.select(); h.fill({ measuredAtLocal: '2026-11-01T14:00' });
  assert.equal(h.app.evaluate().status, 'ELIGIBLE_FOR_REVIEW');
  h.events.dispatchEvent(new CustomEvent('workspace:active-forecast-context', { detail: { mythoEc: 60.42, sourceModel: 'MULTIVARIATE_RF_5', targetMonth: '2026-11' } }));
  assert.equal(h.app.getResult().status, 'INSUFFICIENT_OR_EXPIRED_DATA');
  assert.equal(h.app.getResult().validUntilIso, null);
  assert.match(h.id('gateIntakeConclusion').textContent, /Cần bổ sung hoặc đo lại/);
  assert.equal(h.control('exteriorEcMsM').value, '100');
  h.events.dispatchEvent(new CustomEvent('workspace:active-forecast-context', { detail: null }));
  assert.equal(h.app.getResult().status, 'ELIGIBLE_FOR_REVIEW');
  assert.match(h.id('gateIntakeForecastSummary').textContent, /Chưa có ngữ cảnh dự báo/);
});

test('field and profile edits discard stale conclusions and re-evaluation records customized profile', t => {
  const h = harness(t); h.select(); h.fill(); h.app.evaluate();
  h.edit('exteriorEcMsM', 200);
  assert.equal(h.app.getResult(), null);
  assert.equal(h.id('gateIntakeCriteria').children.length, 0);
  assert.equal(h.app.evaluate().status, 'NOT_SUITABLE');
  h.edit('maxExteriorEcMsM', 250);
  assert.equal(h.app.getResult(), null);
  assert.equal(h.app.evaluate().status, 'ELIGIBLE_FOR_REVIEW');
  assert.equal(h.app.getResult().ruleVersion, 'TECH_SCREENING_RULE_V1.0+CUSTOM');
  assert.equal(h.app.getResult().ruleProfile.maxExteriorEcMsM, 250);
  h.edit('maxSampleAgeHoursNormal', '');
  assert.equal(h.app.evaluate(), null);
  assert.match(h.id('gateIntakeConclusion').textContent, /Ngưỡng/);
});

test('same gate updates retain fields; choosing another gate or clearing selection removes old evidence', t => {
  const h = harness(t); h.select(); h.fill(); h.app.evaluate();
  h.select({ chainage_km: 50 });
  assert.equal(h.app.getResult().status, 'ELIGIBLE_FOR_REVIEW');
  h.select({ gate_code: 'B', gate_name: 'Cống B' });
  assert.equal(h.app.getResult(), null);
  for (const name of ['exteriorEcMsM', 'interiorEcMsM', 'exteriorStageM', 'interiorStageM', 'measuredAtLocal', 'mechanicalStatus', 'measuredBy']) assert.equal(h.control(name).value, '');
  assert.equal(h.control('sameElevationDatum').checked, false);
  h.app.setGate(null);
  assert.equal(h.app.evaluate(), null);
  assert.ok(h.all().find(item => item.type === 'submit').disabled);
});

test('expiry timer removes eligibility at expiry plus one millisecond and is cleared on edits/destroy', t => {
  const h = harness(t); h.select(); h.fill(); h.app.evaluate();
  const timer = [...h.timers.values()][0];
  assert.equal(timer.delay, 5 * 3600000 + 1);
  h.setClock('2026-11-01T15:00:00.001Z'); timer.callback();
  assert.equal(h.app.getResult().status, 'INSUFFICIENT_OR_EXPIRED_DATA');
  assert.equal(h.timers.size, 0);
  h.setClock('2026-11-01T10:00:00Z'); h.app.evaluate();
  assert.equal(h.timers.size, 1);
  h.edit('measuredBy', 'Phiếu mới'); assert.equal(h.timers.size, 0);
  h.app.evaluate(); h.app.destroy(); assert.equal(h.timers.size, 0);
  h.events.dispatchEvent(new CustomEvent('workspace:active-forecast-context', { detail: { isHighVigilance: true } }));
  assert.equal(h.app.getResult().forecastAdvisory.effectiveMaxSampleAgeHours, 6);
});

test('focus and visibility refresh catch sample expiry after a suspended browser tab', t => {
  const h = harness(t); h.select(); h.fill(); h.app.evaluate(); h.doc.hidden = true;
  h.setClock('2026-11-01T16:00:00Z'); h.doc.dispatchEvent(new Event('visibilitychange'));
  assert.equal(h.app.getResult().status, 'ELIGIBLE_FOR_REVIEW');
  h.doc.hidden = false; h.events.dispatchEvent(new Event('focus'));
  assert.equal(h.app.getResult().status, 'INSUFFICIENT_OR_EXPIRED_DATA');
});

test('original spatial frame projects gate forecast and can activate vigilance with a normal MyTho forecast', t => {
  const h = harness(t); h.select(); h.fill({ measuredAtLocal: '2026-11-01T14:00' });
  h.app.setForecastContext({ mythoEc: 20, mythuanEc: 80, tanchauEc: 140, sourceModel: 'RF_compact' });
  assert.equal(h.app.evaluate().status, 'ELIGIBLE_FOR_REVIEW');
  h.events.dispatchEvent(new CustomEvent('workspace:simulation-frame', { detail: { gates: [{ gate_code: 'A', chainage_km: 0 }] } }));
  assert.equal(h.app.getResult().forecastAdvisory.projectedGateEc, 140);
  assert.equal(h.app.getResult().status, 'INSUFFICIENT_OR_EXPIRED_DATA');
  assert.match(h.id('gateIntakeForecastSummary').textContent, /vị trí chiếu của cống: 140/);
});
test('guest can evaluate measurements without profile editor, criteria or JSON export', async t => {
  const h = harness(t, payload => Promise.resolve({ status: evaluateGateIntakeCondition(
    payload.measurement, payload.profile, payload.forecast_context, payload.now_iso).status }), 'PUBLIC');
  h.select(); h.fill(); h.app.evaluate();
  await new Promise(resolve => setImmediate(resolve));
  assert.match(h.id('gateIntakeConclusion').textContent, /Đề nghị xem xét lấy nước/);
  assert.equal(h.id('gateIntakeCriteria'), undefined);
  assert.equal(h.id('gateIntakeExpiry'), undefined);
  assert.equal(h.all().some(item => item.textContent === 'Tải bảng kiểm tra JSON ↓'), false);
  assert.equal(h.all().some(item => item.textContent.includes('Ngưỡng kiểm tra (nâng cao)')), false);
  assert.match(h.id('gateIntakeServerStatus').textContent, /đối chiếu kết luận/);
});

test('RuleProfile loads daily P90 reference lazily on toggle, updates p90Threshold and evaluates with custom profile', async t => {
  let calls = 0;
  const h = harness(t, undefined, 'INSPECTOR', {
    loadDailyP90: async () => {
      calls += 1;
      return {
        safety_cap_mS_m: 125,
        safety_rationale: 'Trần an toàn 125 mS/m.',
        stations: [
          { station_id: 'APP_MYTHO', name: 'Mỹ Tho', chainage_km: null, n: 172, p90_mS_m: 109.37, conservative_capped_p90_mS_m: 109.37, capped_by_safety_limit: false },
          { station_id: 'CUARACHBAODINH', name: 'Cửa rạch Bảo Định', chainage_km: 45.984, n: 524, p90_mS_m: 159.38, conservative_capped_p90_mS_m: 125, capped_by_safety_limit: true },
        ],
      };
    },
  });
  h.select(); h.fill();
  h.app.setForecastContext({ mythoEc: 80, sourceModel: 'RF_compact' });
  assert.equal(calls, 0);
  const details = h.all().filter(item => item.tagName === 'details').find(item => !item.textContent.includes('Xem chi tiết'));
  details.open = true;
  details.dispatchEvent(new Event('toggle'));
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(calls, 1);
  const select = h.id('gateDailyP90Preset');
  assert.equal(select.children.length, 3);
  select.value = 'APP_MYTHO';
  select.dispatchEvent(new Event('change'));
  assert.equal(h.control('p90ReferenceEcMsM').value, '109.37');
  assert.match(h.id('gateIntakeForecastSummary').textContent, /P90 109,37 mS\/m/);
  const evaluated = h.app.evaluate();
  assert.equal(evaluated.ruleProfile.ruleVersion, 'TECH_SCREENING_RULE_V1.0+CUSTOM');
  assert.equal(evaluated.forecastAdvisory.p90Threshold, 109.37);
  assert.equal(evaluated.forecastAdvisory.isHighVigilance, false);
  await new Promise(resolve => setImmediate(resolve));
  assert.match(h.id('gateIntakeServerStatus').textContent, /cùng kết quả/);
});

test('guests enter salinity in g/L by default; rules receive EC and results read in g/L', async t => {
  let sent;
  const h = harness(t, async payload => { sent = payload; return { status: 'NOT_SUITABLE' }; }, 'PUBLIC', { defaultUnit: undefined });
  h.select(); h.fill({ exteriorEcMsM: 1, interiorEcMsM: 0.9 });
  assert.match(h.host.textContent, /Độ mặn thực đo ngoài sông \(g\/L\)/);
  const result = h.app.evaluate();
  assert.equal(result.measurementInput.exteriorEcMsM, 156.25);
  assert.equal(result.status, 'NOT_SUITABLE');
  assert.match(h.id('gateIntakeConclusion').textContent, /Độ mặn trong đồng: 0,9 g\/L vượt ngưỡng ≤ 0,8 g\/L/);
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(sent.measurement.interiorEcMsM, 140.625);
  const ec = h.all().find(item => item.name === 'salinityUnit' && item.value === 'ec');
  ec.dispatchEvent(new Event('change'));
  assert.equal(h.control('exteriorEcMsM').value, '156.25');
  assert.match(h.host.textContent, /EC thực đo trong đồng \(mS\/m\)/);
});

const dailyFixture = (stationId = 'VAM_NGUYEN_TAN_THANH', peakGL = 1.444, peakEc = 225.62) => ({
  available: true,
  gateCode: 'GATE_TG_000',
  gateHasCoordinates: true,
  selectionBasis: stationId === 'HOADINH' ? 'MANUAL_STATION' : 'NEAREST_FORECAST_STATION',
  hydraulicLinkVerified: false,
  selectedStation: {
    stationId,
    name: stationId === 'HOADINH' ? 'Hòa Định' : 'Vàm Nguyễn Tấn Thành',
    distanceKm: stationId === 'HOADINH' ? 12.4 : 0.2,
    originDate: '2026-12-11',
    targetType: 'h07',
    targetTypeLabel: 'Mặn 7h sáng',
    nextDay: { date: '2026-12-12', salinityGL: peakGL, ecMsM: peakEc, source: 'MODEL' },
    peak: { date: '2026-12-13', salinityGL: peakGL, ecMsM: peakEc, source: 'MODEL' },
    trend: peakGL > 1 ? 'RISING' : 'STABLE',
    modelDays: 7,
    persistenceDays: 0,
    withheldDays: 0,
    stationP90: { rawP90MsM: 687.5, appliedP90MsM: 125, cappedBySafetyLimit: true },
    days: Array.from({ length: 7 }, (_, i) => ({
      date: `2026-12-${12 + i}`,
      salinityGL: peakGL,
      ecMsM: peakEc,
      source: 'MODEL',
    })),
  },
  nearbyStations: [
    { stationId: 'VAM_NGUYEN_TAN_THANH', name: 'Vàm Nguyễn Tấn Thành', distanceKm: 0.2 },
    { stationId: 'HOADINH', name: 'Hòa Định', distanceKm: 12.4 },
  ],
  availableStations: [
    { stationId: 'VAM_NGUYEN_TAN_THANH', name: 'Vàm Nguyễn Tấn Thành', distanceKm: 0.2 },
    { stationId: 'HOADINH', name: 'Hòa Định', distanceKm: 12.4 },
  ],
  forecastContext: {
    contextKind: 'DAILY_7D_FORECAST',
    sourceModel: 'DAILY_RF_7D',
    stationId,
    stationName: stationId === 'HOADINH' ? 'Hòa Định' : 'Vàm Nguyễn Tấn Thành',
    selectionBasis: stationId === 'HOADINH' ? 'MANUAL_STATION' : 'NEAREST_FORECAST_STATION',
    distanceKm: stationId === 'HOADINH' ? 12.4 : 0.2,
    originDate: '2026-12-11',
    targetType: 'h07',
    peakDate: '2026-12-13',
    peakSalinityGL: peakGL,
    nextDayDate: '2026-12-12',
    nextDaySalinityGL: peakGL,
    trend: peakGL > 1 ? 'RISING' : 'STABLE',
    referenceStationEc: peakEc,
    projectedGateEc: null,
  },
});

test('daily 7-day context auto-loads, renders 7-day strip, converts units, switches stations and toggles off cleanly', async t => {
  const calls = [];
  let sent = null;
  const h = harness(t, async payload => {
    sent = payload;
    const res = evaluateGateIntakeCondition(payload.measurement, payload.profile, payload.forecast_context, payload.now_iso);
    return { status: res.status, criteriaChecks: res.criteriaChecks, effectiveMaxSampleAgeHours: res.forecastAdvisory.effectiveMaxSampleAgeHours };
  }, 'INSPECTOR', {
    defaultUnit: 'gl',
    loadDailyContext: async params => {
      calls.push(params);
      if (params.stationId === 'HOADINH') return dailyFixture('HOADINH', 0.25, 39.06);
      return dailyFixture('VAM_NGUYEN_TAN_THANH', 1.444, 225.62);
    },
  });

  h.select({ gate_code: 'GATE_TG_000', gate_name: 'Cống âu Nguyễn Tấn Thành', coordinates: [106.284, 10.34] });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(calls.length, 1);
  assert.equal(calls[0].gateCode, 'GATE_TG_000');
  assert.match(h.id('gateIntakeForecastSummary').textContent, /Cảnh giác cao · Hạn mẫu 2 giờ/);
  assert.match(h.id('gateIntakeForecastSummary').textContent, /Đang dùng tự động: Vàm Nguyễn Tấn Thành · cách cống 0,2 km/);
  assert.equal(h.id('gateForecastStationSelect').children[0].textContent, 'Tự động · Vàm Nguyễn Tấn Thành');
  assert.match(h.id('gateIntakeForecastSummary').textContent, /1,444 g\/L/);
  assert.equal(h.all().filter(item => item.className === 'gate-forecast-day').length, 7);

  // Unit switch updates Phần A display to mS/m
  const ecRadio = h.all().find(item => item.name === 'salinityUnit' && item.value === 'ec');
  ecRadio.dispatchEvent(new Event('change'));
  assert.match(h.id('gateIntakeForecastSummary').textContent, /225,62 mS\/m/);

  // Evaluate with daily context and verify parity with server
  h.fill({ exteriorEcMsM: 100, interiorEcMsM: 80 });
  const evalRes = h.app.evaluate();
  assert.equal(evalRes.forecastAdvisory.effectiveMaxSampleAgeHours, 2);
  await new Promise(resolve => setImmediate(resolve));
  assert.match(h.id('gateIntakeServerStatus').textContent, /cùng kết quả/);
  assert.equal(sent.forecast_context.contextKind, 'DAILY_7D_FORECAST');
  assert.equal(sent.forecast_context.referenceStationEc, 225.62);

  // Switch station manually to low-salinity station -> vigilance drops to 6 hours
  const select = h.id('gateForecastStationSelect');
  select.value = 'HOADINH';
  select.dispatchEvent(new Event('change'));
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(calls.length, 2);
  assert.match(h.id('gateIntakeForecastSummary').textContent, /Bình thường · Hạn mẫu 6 giờ/);
  assert.equal(h.app.getResult().forecastAdvisory.effectiveMaxSampleAgeHours, 6);

  // Disable forecast context
  h.id('gateForecastStationSelect').value = '__NONE__';
  h.id('gateForecastStationSelect').dispatchEvent(new Event('change'));
  assert.match(h.id('gateIntakeForecastSummary').textContent, /Đã tắt ngữ cảnh dự báo/);
  assert.equal(h.app.getResult().forecastAdvisory.hasForecastContext, false);
});

test('daily context error falls back to 6h with retry button and ignores stale responses on gate switch', async t => {
  const resolvers = [];
  let failOnce = true;
  const h = harness(t, undefined, 'PUBLIC', {
    loadDailyContext: async params => {
      if (failOnce) { failOnce = false; throw new Error('Mạng tạm gián đoạn'); }
      return new Promise(resolve => resolvers.push({ gateCode: params.gateCode, resolve }));
    },
  });

  h.select({ gate_code: 'G1', gate_name: 'Cống 1' });
  await new Promise(resolve => setImmediate(resolve));
  assert.match(h.id('gateIntakeForecastSummary').textContent, /Mạng tạm gián đoạn/);
  const retry = h.all().find(item => item.textContent === 'Thử tải lại');
  assert.ok(retry);

  // Start retry for G1, then switch to G2 before G1 resolves
  retry.dispatchEvent(new Event('click'));
  h.select({ gate_code: 'G2', gate_name: 'Cống 2' });
  await new Promise(resolve => setImmediate(resolve));
  assert.equal(resolvers.length, 2);
  resolvers[0].resolve(dailyFixture('VAM_NGUYEN_TAN_THANH', 1.444, 225.62));
  await new Promise(resolve => setImmediate(resolve));
  assert.match(h.id('gateIntakeForecastSummary').textContent, /Đang tải xu thế dự báo 7 ngày/);

  resolvers[1].resolve(dailyFixture('HOADINH', 0.2, 31.25));
  await new Promise(resolve => setImmediate(resolve));
  assert.match(h.id('gateIntakeForecastSummary').textContent, /Hòa Định/);
});

test('Giờ hiện tại button fills GMT+7 timestamp and invalidates prior conclusion', t => {
  const h = harness(t);
  h.select();
  h.fill();
  h.app.evaluate();
  assert.equal(h.app.getResult().status, 'ELIGIBLE_FOR_REVIEW');
  h.control('measuredAtLocal').value = '';
  const nowBtn = h.all().find(item => item.textContent === 'Giờ hiện tại');
  assert.ok(nowBtn);
  nowBtn.dispatchEvent(new Event('click'));
  assert.match(h.control('measuredAtLocal').value, /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/);
  assert.equal(h.app.getResult(), null);
});
