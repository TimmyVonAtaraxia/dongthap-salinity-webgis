import assert from 'node:assert/strict';
import test from 'node:test';
import {
  createDailyStrictLayer, dailyControlsMarkup, gateEstimateText, strictLegendItems, strictSegmentLabel,
  OBSERVATION_TYPE_OPTIONS, POLICY_OPTIONS, monthlyContextNotes,
} from '../frontend/src/features/daily-strict-layer.js';
import { createSimulationFrameLoader } from '../frontend/src/features/timeline-scrubber.js';
import { advisoryColor, ecRiverColor } from '../frontend/src/shared/simulation-display.js';

const thresholds = { open_below_ec_ms_m: 120, close_at_or_above_ec_ms_m: 150 };
const anchor = (station, chainage_km, ec_mS_m, extra = {}) => ({
  station, chainage_km, ec_mS_m, location_id: `L_${station}`, policy_tier: 'STRICT', coordinate_quality: 'VERIFIED',
  source_ids: ['tiengiang_dry_bulletins_20261129'], converted_from_g_l: true, ...extra,
});
const left = anchor('VAM_KENH', 1.85, 1800), right = anchor('LONG_HAI', 12.19, 800, { coordinate_quality: 'APPROXIMATE', policy_tier: 'RESEARCH' });
const segment = (status, ec, extra = {}) => ({ type: 'Feature', geometry: { type: 'LineString', coordinates: [[106.7, 10.27], [106.72, 10.27]] },
  properties: { status, ec_mS_m: ec, start_ec_mS_m: ec, end_ec_mS_m: ec, route_ids: ['CUA_TIEU'], route_chainage_km: { CUA_TIEU: [3, 4] },
    grit_name: 'Cửa Tiểu River', observation_type: 'daily_max_2peaks', anchor_policy: 'RESEARCH', interpolation_method: 'LINEAR',
    left_anchor: ec == null ? null : left, right_anchor: ec == null ? null : right, anchor_spacing_km: ec == null ? null : 10.34, ...extra } });
const strictFrame = (overrides = {}) => ({
  mode: 'DAILY_STRICT', observation_date: '2026-01-15', year_month: '2026-01', simulation_layer: true,
  observation_type: 'daily_max_2peaks', anchor_policy: 'RESEARCH', layer_fully_verified: false,
  policy_label: 'RESEARCH · lớp nghiên cứu, không phải lớp đã xác minh đầy đủ',
  interpolation_method: 'LINEAR', interpolation_method_status: 'AWAITING_BENCHMARK',
  interpolation_method_label: 'Tuyến tính; chờ benchmark B1', thresholds, river_segments: [], gates: [],
  routes: [{ route_id: 'CUA_TIEU', label: 'Cửa Tiểu – Mỹ Tho – Mỹ Thuận', n_anchors: 2, anchors: [left, right], anchor_spacing_km: [10.34], status: 'INTERPOLATION_AVAILABLE' },
    { route_id: 'CUA_DAI', label: 'Cửa Đại – Mỹ Tho – Mỹ Thuận', n_anchors: 0, anchors: [], anchor_spacing_km: [], status: 'INSUFFICIENT_ANCHORS' }],
  strict_segments: [segment('INTERPOLATED', 1300), segment('OUTSIDE_ANCHOR_DOMAIN', null), segment('INSUFFICIENT_ANCHORS', null)],
  daily_station_observations: [], ...overrides,
});

test('segment labels state interpolation, outside-domain and insufficient anchors', () => {
  const [inside, outside, lonely] = strictFrame().strict_segments.map(f => strictSegmentLabel(f.properties));
  assert.match(inside, /VAM KENH/);
  assert.match(inside, /LONG HAI/);
  assert.match(inside, /10,34 km/);
  assert.match(inside, /LINEAR|tuyến tính/i);
  assert.match(outside, /ngoài miền nội suy/);
  assert.doesNotMatch(outside, /mS\/m/);
  assert.match(lonely, /chưa đủ hai neo/);
  assert.match(strictSegmentLabel({ ...segment('ROUTE_CONFLICT', null).properties }), /hai tuyến/);
});

test('legend lists source, method, type, anchors, spacing, coordinate quality and policy', () => {
  const text = strictLegendItems(strictFrame()).join('\n');
  for (const pattern of [/tiengiang_dry_bulletins_20261129/, /LINEAR/, /chờ benchmark/i, /cao nhất trong ngày/i,
    /2 neo/, /10,34 km/, /APPROXIMATE/, /VERIFIED/, /RESEARCH/, /không phải lớp đã xác minh đầy đủ/,
    /quy đổi từ g\/L/, /ngoài miền nội suy/]) assert.match(text, pattern);
  const strict = strictLegendItems(strictFrame({ anchor_policy: 'STRICT', layer_fully_verified: true, policy_label: 'STRICT · ...' })).join('\n');
  assert.doesNotMatch(strict, /không phải lớp đã xác minh đầy đủ/);
});

test('gate text says no estimate with the reason, or gives the interpolated EC', () => {
  const pending = { gate_code: 'G', simulated_outside_ec_mS_m: null, ec_status: 'NO_ESTIMATE', ec_status_reason: 'GATE_LINK_NOT_VERIFIED',
    ec_status_reason_vi: 'Liên kết cống – sông chưa được duyệt (PENDING); không gán EC sông cho cống.', advisory_code: 'NO_ESTIMATE', advisory_color: '#94a3b8' };
  assert.match(gateEstimateText(pending), /^Chưa có ước tính · Liên kết cống – sông chưa được duyệt/);
  assert.equal(advisoryColor(pending), '#94a3b8');
  const verified = { gate_code: 'G', simulated_outside_ec_mS_m: 1300, ec_status: 'INTERPOLATED', left_anchor: left, right_anchor: right, anchor_spacing_km: 10.34 };
  assert.match(gateEstimateText(verified), /1\.300 mS\/m/);
  assert.match(gateEstimateText(verified), /VAM KENH/);
});

test('strict layer draws null segments as dashed no-data lines and clears in monthly mode', () => {
  const added = [];
  const layer = createDailyStrictLayer({ addLayer(item) { added.push(item); } }, { safe: '#10b981', caution: '#f59e0b', risk: '#ef4444', unknown: '#94a3b8' });
  assert.equal(added.length, 1);
  layer.setFrame(strictFrame());
  const features = layer.layer.getSource().getFeatures();
  assert.equal(features.length, 3);
  const styleOf = feature => [layer.layer.getStyle()(feature, 10)].flat()[0];
  const byStatus = Object.fromEntries(features.map(f => [f.get('status'), styleOf(f).getStroke()]));
  assert.equal(byStatus.INTERPOLATED.getColor(), '#be123c');
  assert.equal(byStatus.INTERPOLATED.getLineDash(), null);
  assert.ok(byStatus.OUTSIDE_ANCHOR_DOMAIN.getLineDash()?.length);
  assert.equal(byStatus.OUTSIDE_ANCHOR_DOMAIN.getColor(), '#94a3b8');
  layer.setFrame({ year_month: '2026-01', mode: 'MONTHLY_CONTEXT' });
  assert.equal(layer.layer.getSource().getFeatures().length, 0);
});

test('river EC colour is continuous and independent of station warning thresholds',()=>{
  assert.notEqual(ecRiverColor(100),ecRiverColor(120));
  assert.equal(ecRiverColor(null),'#94a3b8');
  const layer=createDailyStrictLayer({addLayer(){}});
  layer.setFrame(strictFrame());
  const color=layer.layer.getStyle()(layer.layer.getSource().getFeatures()[0],10).getStroke().getColor();
  layer.setFrame(strictFrame({thresholds:{open_below_ec_ms_m:2000,close_at_or_above_ec_ms_m:3000}}));
  assert.equal(layer.layer.getStyle()(layer.layer.getSource().getFeatures()[0],10).getStroke().getColor(),color);
});

test('daily loader sends type and policy, accepts NO_ESTIMATE gates and rejects silent nulls', async () => {
  const seen = [];
  let gates = [{ gate_code: 'G1', simulated_outside_ec_mS_m: null, ec_status: 'NO_ESTIMATE' }];
  const loader = createSimulationFrameLoader({ api: async path => { seen.push(path); return strictFrame({ gates }); } });
  const query = { open_below_ec: 120, close_above_ec: 150 };
  const frame = await loader.load('2026-01-15', query, { daily: true, observationType: 'daily_max_2peaks', anchorPolicy: 'RESEARCH' });
  assert.equal(frame.mode, 'DAILY_STRICT');
  const params = new URL(seen[0], 'https://test.invalid').searchParams;
  assert.equal(params.get('observation_type'), 'daily_max_2peaks');
  assert.equal(params.get('anchor_policy'), 'RESEARCH');
  gates = [{ gate_code: 'G1', simulated_outside_ec_mS_m: null }];
  assert.equal(await loader.load('2026-01-15', query, { daily: true }), null);
});

test('daily controls are native labelled selects for keyboard use', () => {
  const html = dailyControlsMarkup();
  assert.match(html, /<label[^>]*>[^<]*Kiểu quan trắc\s*<select id="simulationObservationType"/);
  assert.match(html, /<label[^>]*>[^<]*Chính sách neo\s*<select id="simulationAnchorPolicy"/);
  for (const option of OBSERVATION_TYPE_OPTIONS) assert.match(html, new RegExp(`value="${option.value}"`));
  for (const option of POLICY_OPTIONS) assert.match(html, new RegExp(`value="${option.value}"`));
  assert.deepEqual(OBSERVATION_TYPE_OPTIONS.map(o => o.value), ['daily_max_2peaks', 'tidal_peak_am', 'tidal_peak_pm', 'at_07h']);
  assert.doesNotMatch(html, /tabindex="-1"/);
});

test('monthly context notes come from the frame labels', () => {
  const notes = monthlyContextNotes({ mode: 'MONTHLY_CONTEXT', context_labels: [
    { code: 'MODEL_ESTIMATE_FROM_2024', text: 'Ba neo ... là ước tính mô hình từ 2024' },
    { code: 'ESTUARY_BOUNDARY_IS_MODEL', text: 'Biên cửa sông km 175 là mô hình' }] });
  assert.equal(notes.length, 2);
  assert.match(notes.join(' '), /ước tính mô hình từ 2024/);
  assert.deepEqual(monthlyContextNotes(strictFrame()), []);
});

test('daily station popup lines tell anchors from excluded stations', async () => {
  const { dailyObservationLines } = await import('../frontend/src/features/daily-stations-layer.js');
  const frame = { observation_date: '2026-01-15' };
  const anchorRow = { station: 'VAM_KENH', ec_mS_m: 1800, is_anchor: true, policy_tier: 'STRICT', coordinate_quality: 'VERIFIED',
    location_id: 'L1', routes: { CUA_TIEU: 1.85 }, source_ids: ['tiengiang_dry_bulletins_20261129'], converted_from_g_l: true, observation_type: 'daily_max_2peaks' };
  const lines = dailyObservationLines(anchorRow, frame);
  assert.match(lines.join(' | '), /Neo STRICT · tọa độ VERIFIED · L1 · CUA_TIEU km 1\.85/);
  assert.match(lines.join(' | '), /quy đổi từ g\/L/);
  const excluded = dailyObservationLines({ ...anchorRow, is_anchor: false, anchor_exclusion_reason: 'NOT_ON_ANY_ROUTE' }, frame);
  assert.match(excluded.at(-1), /Không làm neo: không nằm trên tuyến nào/);
});

test('segments beyond the anchor spacing limit say so, with the pair, spacing and limit', () => {
  const far = segment('INSUFFICIENT_SPATIAL_SUPPORT', null, { left_anchor: anchor('VAM_KENH', 1.85, 1800),
    right_anchor: anchor('TAN_MY_CHANH', 42.89, 300), anchor_spacing_km: 41.04, max_anchor_spacing_km: 20 });
  const text = strictSegmentLabel(far.properties);
  assert.match(text, /thiếu hỗ trợ không gian/);
  assert.match(text, /VAM KENH/);
  assert.match(text, /TAN MY CHANH/);
  assert.match(text, /41,04 km/);
  assert.match(text, /giới hạn 20 km/);
  assert.doesNotMatch(text, /mS\/m · nội suy/);
  const items = strictLegendItems(strictFrame({ max_anchor_spacing_km: 20, interpolation_method_status: 'PROVISIONAL_DEFAULT_AFTER_B1',
    max_anchor_spacing_label: 'Giới hạn kỹ thuật tạm thời, chưa hiệu chuẩn.' }));
  assert.ok(items.some(item => /20 km/.test(item) && /chưa hiệu chuẩn/.test(item)));
  assert.ok(items.some(item => /mặc định tạm thời/.test(item)));
});

test('a segment on the other channel of a braid names the parallel-branch anchor and has no value', () => {
  const blocked = segment('PARALLEL_CHANNEL_NOT_CONNECTED', null, { left_anchor: anchor('TAN_MY_CHANH', 42.89, 400),
    right_anchor: anchor('CAU_TRUONG_CHINH_TRI', 49.925, 200, { route_membership: 'BRAID_PARALLEL' }), anchor_spacing_km: 7.035 });
  const text = strictSegmentLabel(blocked.properties);
  assert.match(text, /nhánh song song/);
  assert.match(text, /CAU TRUONG CHINH TRI \(km 49,93.*nhánh song song/);
  assert.doesNotMatch(text, /mS\/m · nội suy/);
  const ok = segment('INTERPOLATED', 350, { left_anchor: anchor('TAN_MY_CHANH', 42.89, 400),
    right_anchor: anchor('CAU_TRUONG_CHINH_TRI', 49.925, 200, { route_membership: 'BRAID_PARALLEL' }), anchor_spacing_km: 7.035 });
  assert.match(strictSegmentLabel(ok.properties), /CAU TRUONG CHINH TRI \(km 49,93.*nhánh song song/);
});
