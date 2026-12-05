import assert from 'node:assert/strict';
import test from 'node:test';
import { createMeteoEtlPanel } from '../frontend/src/features/meteo-etl-panel.js';

const flush = () => new Promise(setImmediate);

class Element extends EventTarget {
  children = [];
  dataset = {};
  _text = '';
  _value;
  hidden = false;
  disabled = false;
  className = '';
  constructor(tag) {
    super();
    this.tagName = tag;
  }
  set textContent(value) {
    this._text = String(value);
    this.children = [];
  }
  get textContent() {
    return this._text + this.children.map(child => child.textContent).join(' ');
  }
  set value(value) {
    this._value = String(value);
  }
  get value() {
    if (this._value !== undefined) return this._value;
    if (this.tagName === 'select') {
      const selected = this.children.find(c => c.selected);
      return selected?.value ?? this.children[0]?.value ?? '';
    }
    return '';
  }
  setAttribute(name, value) { this[name] = value; }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) {
    this._text = '';
    this.children = [...children];
    if (this.tagName === 'select') this._value = undefined;
  }
  contains(target) {
    return this === target || this.children.some(child => child.contains?.(target));
  }
}

const walk = root => [root, ...root.children.flatMap(walk)];

function setupEnv(t) {
  const prevDoc = globalThis.document;
  globalThis.document = { createElement: tag => new Element(tag) };
  t.after(() => {
    if (prevDoc === undefined) delete globalThis.document;
    else globalThis.document = prevDoc;
  });
  return new Element('div');
}

const sampleFreshness = {
  schema: 'meteo_etl',
  station_count: 2,
  counts: { stations: 2, daily_observed: 100, daily_forecast_snapshot: 20, daily_feature_mart: 120 },
  observed_sources: [
    { source_code: 'OPENMETEO_ERA5', row_count: 94, min_date: '2024-01-01', max_date: '2026-11-29' },
    { source_code: 'OPENMETEO_FORECAST_PAST', row_count: 6, min_date: '2026-12-01', max_date: '2026-12-03' },
  ],
  stations: [
    {
      station_code: 'CUA_TIEU_OFFSHORE', station_name: 'Biên biển Cửa Tiểu', axis_role: 'OFFSHORE',
      latest_obs_date: '2026-12-03', era5_latest_date: '2026-11-29', missing_days_last_30: 1,
      latest_issue_date: '2026-12-04', coordinate_quality: 'REFERENCE_GRID',
    },
    {
      station_code: 'MY_THO', station_name: 'Mỹ Tho (MRC)', axis_role: 'MIDSTREAM',
      latest_obs_date: '2026-12-03', era5_latest_date: '2026-11-29', missing_days_last_30: 1,
      latest_issue_date: '2026-12-04', coordinate_quality: 'VERIFIED',
    },
  ],
  recent_runs: [
    {
      started_at_utc: '2026-12-04T05:00:00Z', source_code: 'FEATURE_BUILD', run_mode: 'REBUILD_FEATURES',
      status: 'SUCCESS', stations_succeeded: 9, stations_requested: 9,
      rows_observed_upserted: 0, rows_forecast_inserted: 0, rows_features_written: 120,
    },
  ],
};

test('PUBLIC visitor stays hidden and triggers zero meteo_etl API calls', async t => {
  const host = setupEnv(t);
  let calls = 0;
  const panel = createMeteoEtlPanel(host, {
    role: () => 'PUBLIC',
    api: {
      freshness: () => { calls += 1; return Promise.resolve(sampleFreshness); },
      stationDaily: () => { calls += 1; return Promise.resolve({}); },
      biasAudit: () => { calls += 1; return Promise.resolve({}); },
    },
  });
  await panel.load();
  assert.equal(host.hidden, true);
  assert.equal(host.children.length, 0);
  assert.equal(calls, 0);
  panel.destroy();
});

test('Staff loads freshness, station details, feature mart, and handles empty + paired bias audit', async t => {
  const host = setupEnv(t);
  let currentRole = 'FIELD_STAFF';
  const calls = [];
  const panel = createMeteoEtlPanel(host, {
    role: () => currentRole,
    api: {
      freshness: async () => { calls.push('freshness'); return sampleFreshness; },
      stationDaily: async (code, days) => {
        calls.push(`daily:${code}:${days}`);
        return {
          station: { station_code: code, station_name: code === 'MY_THO' ? 'Mỹ Tho (MRC)' : 'Biên biển Cửa Tiểu', onshore_axis_deg: 115 },
          days,
          observed: [{
            obs_date: '2026-12-03', source_code: 'OPENMETEO_FORECAST_PAST',
            precip_sum_mm: 2.5, temp_mean_c: 27.4, temp_max_c: 31.2,
            msl_pressure_mean_hpa: 1011.2, wind_speed_mean_ms: 4.1, wind_speed_max_ms: 6.4,
            onshore_wind_mean_ms: 3.25, wind_dir_dominant_deg: 112, quality_flag: 'VALID',
          }],
          forecast_issue_date: '2026-12-04',
          forecast: [{
            target_date: '2026-12-05', lead_days: 1, precip_sum_mm: 0.4,
            temp_mean_c: 27.1, temp_max_c: 30.8, msl_pressure_mean_hpa: 1011.8,
            wind_speed_mean_ms: 3.9, wind_speed_max_ms: 5.8, onshore_wind_mean_ms: 2.9,
          }],
          latest_features: {
            ref_date: '2026-12-03', precip_sum_7d: 14.2, precip_sum_30d: 88.4,
            dry_spell_days: 2, onshore_wind_mean_3d: 2.8, onshore_wind_mean_7d: 2.5,
            wind_max_3d: 6.4, msl_anomaly_7d: -0.4,
          },
        };
      },
      biasAudit: async code => {
        calls.push(`audit:${code || 'ALL'}`);
        return {
          station_code: code,
          windows: {
            era5: { row_count: 94, min_date: '2024-01-01', max_date: '2026-11-29' },
            openmeteo_past_days: { row_count: 6, min_date: '2026-12-01', max_date: '2026-12-03' },
            openmeteo_forecast_snapshot: { row_count: 20, min_date: '2026-12-04', max_date: '2026-12-13' },
          },
          past_days_vs_era5: { paired_rows: 0, metrics: [] },
          forecast_snapshot_vs_era5: {
            paired_rows: code === 'MY_THO' ? 5 : 0,
            metrics: code === 'MY_THO' ? [{ label: 'Gió lớn nhất ngày', unit: 'm/s', n: 5, mean_era5: 4.2, mean_compare: 4.5, bias: 0.3, mae: 0.4, rmse: 0.5 }] : [],
          },
        };
      },
    },
  });

  await panel.load();
  await flush();
  assert.equal(host.hidden, false);
  assert.deepEqual(calls, ['freshness', 'daily:CUA_TIEU_OFFSHORE:30', 'audit:ALL']);
  assert.match(host.textContent, /Đã tải 2 trạm/);
  assert.match(host.textContent, /Chưa có ngày trùng nhau giữa nguồn Open-Meteo này và ERA5/);

  const selects = walk(host).filter(el => el.tagName === 'select');
  selects[2].value = 'station';
  selects[0].value = 'MY_THO';
  selects[0].dispatchEvent(new Event('change'));
  await flush();
  assert.equal(calls.at(-2), 'daily:MY_THO:30');
  assert.equal(calls.at(-1), 'audit:MY_THO');
  assert.match(host.textContent, /Gió lớn nhất ngày \(m\/s\)/);

  currentRole = 'PUBLIC';
  panel.clearPrivate();
  assert.equal(host.hidden, true);
  assert.equal(host.children.length, 0);
  panel.destroy();
});

test('Late station response from prior selection cannot overwrite newer station', async t => {
  const host = setupEnv(t);
  const pendingDaily = [];
  const panel = createMeteoEtlPanel(host, {
    role: () => 'INSPECTOR',
    api: {
      freshness: async () => sampleFreshness,
      stationDaily: code => new Promise(resolve => { pendingDaily.push({ code, resolve }); }),
      biasAudit: async code => ({
        station_code: code,
        windows: {},
        past_days_vs_era5: { paired_rows: 0, metrics: [] },
        forecast_snapshot_vs_era5: { paired_rows: 0, metrics: [] },
      }),
    },
  });

  const loadPromise = panel.load();
  await flush();
  const stationSelect = walk(host).find(el => el.tagName === 'select');
  stationSelect.value = 'MY_THO';
  stationSelect.dispatchEvent(new Event('change'));
  await flush();

  assert.equal(pendingDaily.length, 2);
  pendingDaily[1].resolve({
    station: { station_code: 'MY_THO', station_name: 'Mỹ Tho (MRC)', onshore_axis_deg: 115 },
    days: 30, observed: [], forecast: [], latest_features: null,
  });
  await flush();
  pendingDaily[0].resolve({
    station: { station_code: 'CUA_TIEU_OFFSHORE', station_name: 'Biên biển Cửa Tiểu', onshore_axis_deg: 115 },
    days: 30, observed: [], forecast: [], latest_features: null,
  });
  await loadPromise;
  await flush();

  assert.match(host.textContent, /Chi tiết trạm Mỹ Tho \(MRC\)/);
  assert.doesNotMatch(host.textContent, /Chi tiết trạm Biên biển Cửa Tiểu/);
  panel.destroy();
});
