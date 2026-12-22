import test from 'node:test';
import assert from 'node:assert/strict';
import { dailyProfileData } from '../frontend/src/features/river-profile.js';
import { compareScale, compareStats, compareChart } from '../frontend/src/features/compare-chart.js';
import { chartLegend } from '../frontend/src/shared/chart-legend.js';

test('the day profile keeps anchor basis and never invents a withheld value', () => {
  const frame = { observation_date: '2026-04-10', routes: [{ route_id: 'S', label: 'Cửa Tiểu', anchors: [
    { station: 'A', chainage_km: 2, ec_mS_m: 1000, value_basis: 'OBSERVED' }, { station: 'B', chainage_km: 9, ec_mS_m: null, value_basis: 'MODEL' }] }, { route_id: 'X', anchors: [] }],
  strict_segments: [{ properties: { system: 'S', chainage_km: 5, ec_mS_m: null, left_anchor: { station: 'A' }, right_anchor: { station: 'B' } } }] };
  const data = dailyProfileData(frame, 'salinity');
  assert.equal(data.systems.length, 1);
  assert.equal(data.unit, 'g/L');
  assert.equal(data.systems[0].anchors[0].value, 6.4);
  assert.equal(data.systems[0].anchors[1].value, null);
  assert.equal(data.systems[0].anchors[1].basis, 'MODEL');
  assert.equal(data.systems[0].pieces[0].value, null);
});

test('the comparison chart is absent when every series is withheld', () => {
  assert.equal(compareScale({ observed: [], model_on_observed_days: [], hindcast_on_missing_days: [] }), null);
  const scale = compareScale({ observed: [['2026-01-01', 2]], hindcast_on_missing_days: [['2026-01-03', 4]] });
  assert.equal(scale.top, 4);
  assert.ok(scale.x('2026-01-03') > scale.x('2026-01-01'));
});

test('compareStats summarizes peaks, threshold days, paired MAE and withheld model state', () => {
  const guest = compareStats({
    observed: [['2026-01-01', 0.5], ['2026-01-02', 1.5], ['2026-01-03', 4.6]],
    model_on_observed_days: [],
    hindcast_on_missing_days: [],
    counts: { observed: 3, model_on_observed_days: 3, hindcast_on_missing_days: 2 },
  });
  assert.equal(guest.obsCount, 3);
  assert.equal(guest.obsMax, 4.6);
  assert.equal(guest.obsMaxDate, '2026-01-03');
  assert.equal(guest.daysGe1, 2);
  assert.equal(guest.daysGe4, 1);
  assert.equal(guest.pairedN, 0);
  assert.equal(guest.modelWithheld, true);

  const internal = compareStats({
    observed: [['2026-01-01', 1.0], ['2026-01-02', 5.0]],
    model_on_observed_days: [['2026-01-01', 1.4], ['2026-01-02', 4.2]],
    hindcast_on_missing_days: [['2026-01-04', 2.0]],
    counts: { observed: 2, model_on_observed_days: 2, hindcast_on_missing_days: 1 },
  });
  assert.equal(internal.modelWithheld, false);
  assert.equal(internal.pairedN, 2);
  assert.ok(Math.abs(internal.mae - 0.6) < 1e-9);
  assert.ok(Math.abs(internal.bias - (-0.2)) < 1e-9);
});

function fakeDomDoc() {
  const mk = tag => ({
    tagName: tag,
    className: '',
    textContent: '',
    title: '',
    hidden: false,
    attrs: {},
    style: {
      vars: {},
      setProperty(k, v) { this.vars[k] = v; },
    },
    children: [],
    setAttribute(k, v) { this.attrs[k] = String(v); },
    append(...nodes) { this.children.push(...nodes); },
    replaceChildren(...nodes) { this.children = [...nodes]; },
    addEventListener() {},
  });
  return {
    createElement: tag => mk(tag),
    createElementNS: (_ns, tag) => mk(tag),
  };
}

test('chartLegend renders borderless visual swatches, mark symbol, and meta text without st-badge pills', () => {
  const doc = fakeDomDoc();
  const el = chartLegend(doc, [
    { kind: 'line', color: '#0f766e', label: 'Thực đo' },
    { kind: 'bar-held', color: '#0f766e', fill: '#e6f4f2', label: 'Giữ số đo cuối' },
    { kind: 'mark', symbol: '→', color: '#475569', label: 'Hướng gió' },
  ], { className: 'st-chart-legend', meta: 'Tổng hợp: TB' });

  assert.equal(el.className, 'chart-legend st-chart-legend');
  assert.equal(el.attrs.role, 'list');
  const items = el.children.filter(c => c.className === 'chart-legend-item');
  assert.equal(items.length, 3);
  assert.equal(items[0].children[0].className, 'chart-swatch chart-swatch-line');
  assert.equal(items[0].children[0].style.vars['--swatch-color'], '#0f766e');
  assert.equal(items[1].children[0].className, 'chart-swatch chart-swatch-bar-held');
  assert.equal(items[1].children[0].style.vars['--swatch-fill'], '#e6f4f2');
  assert.equal(items[2].children[0].className, 'chart-swatch chart-swatch-mark');
  assert.equal(items[2].children[0].textContent, '→');
  assert.equal(items[2].children[0].style.color, '#475569');
  assert.equal(el.children.at(-1).className, 'chart-legend-meta');
  assert.equal(el.children.at(-1).textContent, 'Tổng hợp: TB');
  assert.ok(!items.some(c => c.className.includes('st-badge')));
});

test('compareChart renders visual swatch legend matching SVG colors without st-badge pills', () => {
  const doc = fakeDomDoc();
  const wrap = compareChart(doc, {
    observed: [['2026-01-01', 1.0], ['2026-01-02', 5.0]],
    model_on_observed_days: [['2026-01-01', 1.4], ['2026-01-02', 4.2]],
    hindcast_on_missing_days: [['2026-01-04', 2.0]],
    counts: { observed: 2, model_on_observed_days: 2, hindcast_on_missing_days: 1 },
  });
  const legend = wrap.children[0];
  assert.equal(legend.className, 'chart-legend st-chart-legend');
  const swatches = legend.children.map(c => c.children[0]);
  assert.equal(swatches.length, 5);
  assert.deepEqual(
    swatches.map(s => [s.className, s.style.vars['--swatch-color']]),
    [
      ['chart-swatch chart-swatch-line-dot', '#0f766e'],
      ['chart-swatch chart-swatch-line-dot', '#c0841a'],
      ['chart-swatch chart-swatch-dot-hollow', '#7c3aed'],
      ['chart-swatch chart-swatch-dashed', '#d97706'],
      ['chart-swatch chart-swatch-dashed', '#dc2626'],
    ],
  );
  assert.ok(!legend.children.some(c => c.className.includes('st-badge')));
});
