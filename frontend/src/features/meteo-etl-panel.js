import { createRequestGate, requestJSON } from '../api.js';
import { ROLE_PUBLIC } from '../auth/auth-roles.js';
import { getCurrentRole } from '../auth/auth-service.js';
import { whenDatabase } from '../shared/capabilities.js';
import { node, num } from '../shared/ui.js';

const defaultApi = {
  freshness: gate => whenDatabase(() => requestJSON('/meteo/freshness', { gate })),
  stationDaily: (stationCode, days, gate) =>
    whenDatabase(() => requestJSON(`/meteo/stations/${encodeURIComponent(stationCode)}/daily?days=${encodeURIComponent(days)}`, { gate })),
  biasAudit: (stationCode, gate) =>
    whenDatabase(() => requestJSON(`/meteo/bias-audit${stationCode ? `?station_code=${encodeURIComponent(stationCode)}` : ''}`, { gate })),
};

const AXIS_LABELS = {
  UPSTREAM: 'Thượng lưu',
  MIDSTREAM: 'Trung lưu',
  ESTUARY: 'Cửa sông',
  OFFSHORE: 'Ngoài khơi',
  DAILY_MODEL: 'Mô hình ngày',
};

const SOURCE_LABELS = {
  OPENMETEO_ERA5: 'ERA5',
  OPENMETEO_FORECAST_PAST: 'Forecast past_days',
  NASA_POWER_DAILY: 'NASA POWER',
};

const formatCount = v => (v == null ? '—' : new Intl.NumberFormat('vi-VN').format(v));
const fmt = (v, d = 2) => (Number.isFinite(v) ? num(v, d) : '—');

function buildTable(headers, rows, emptyText) {
  if (!rows.length) return node('p', emptyText, 'subtle');
  const wrap = node('div', undefined, 'table-wrap');
  const table = node('table');
  const thead = node('thead');
  const htr = node('tr');
  for (const h of headers) htr.append(node('th', h));
  thead.append(htr);
  const tbody = node('tbody');
  for (const values of rows) {
    const tr = node('tr');
    for (const v of values) tr.append(node('td', String(v ?? '—')));
    tbody.append(tr);
  }
  table.append(thead, tbody);
  wrap.append(table);
  return wrap;
}

export function createMeteoEtlPanel(host, { role = getCurrentRole, api = defaultApi } = {}) {
  if (!host) return { load: async () => {}, clearPrivate() {}, destroy() {} };

  const freshnessGate = createRequestGate();
  const stationGate = createRequestGate();
  const auditGate = createRequestGate();

  const card = node('article', undefined, 'panel meteo-etl-panel');
  const header = node('div', undefined, 'meteo-header');
  const titleWrap = node('div');
  titleWrap.append(
    node('h3', 'Pipeline khí tượng hằng ngày (meteo_etl)'),
    node('p', 'Dữ liệu Open-Meteo ERA5 + Forecast thu tự động theo giờ UTC+7 (9 trạm Sông Tiền – Cửa Tiểu). Khí tượng là đầu vào bối cảnh, tách khỏi nhãn độ mặn.', 'subtle'),
  );
  const refreshBtn = node('button', 'Làm mới dữ liệu khí tượng', 'secondary');
  refreshBtn.type = 'button';
  header.append(titleWrap, refreshBtn);

  const statusLine = node('p', 'Chưa tải dữ liệu khí tượng.', 'subtle');
  statusLine.setAttribute('role', 'status');

  const kpiHost = node('div', undefined, 'meteo-kpi-grid');
  const freshnessHost = node('div');

  const controls = node('div', undefined, 'meteo-controls');
  const stationSelect = node('select');
  stationSelect.setAttribute('aria-label', 'Chọn trạm khí tượng');
  const stationLabel = node('label', 'Trạm khí tượng');
  stationLabel.append(stationSelect);

  const daysSelect = node('select');
  daysSelect.setAttribute('aria-label', 'Số ngày gần nhất');
  for (const d of [14, 30, 90]) {
    const opt = node('option', `${d} ngày gần nhất`);
    opt.value = String(d);
    if (d === 30) opt.selected = true;
    daysSelect.append(opt);
  }
  const daysLabel = node('label', 'Cửa sổ quan trắc');
  daysLabel.append(daysSelect);

  const auditScopeSelect = node('select');
  auditScopeSelect.setAttribute('aria-label', 'Phạm vi đối chiếu độ lệch');
  for (const [val, label] of [['all', 'Toàn bộ 9 trạm'], ['station', 'Theo trạm đang chọn']]) {
    const opt = node('option', label);
    opt.value = val;
    auditScopeSelect.append(opt);
  }
  const auditScopeLabel = node('label', 'Phạm vi đối chiếu ERA5');
  auditScopeLabel.append(auditScopeSelect);
  controls.append(stationLabel, daysLabel, auditScopeLabel);

  const stationSection = node('div');
  const auditSection = node('div');
  const runsDetails = node('details', undefined, 'intake-detail');
  const runsSummary = node('summary', 'Nhật ký các lượt chạy ETL gần nhất');
  const runsHost = node('div');
  runsDetails.append(runsSummary, runsHost);

  card.append(header, statusLine, kpiHost, freshnessHost, controls, stationSection, auditSection, runsDetails);

  let stations = [];
  let disposed = false;

  function renderAccessState() {
    const isPublic = role() === ROLE_PUBLIC;
    host.hidden = isPublic;
    if (isPublic) {
      host.replaceChildren();
    } else if (!host.contains(card)) {
      host.replaceChildren(card);
    }
    return !isPublic;
  }

  function renderKpis(data) {
    const c = data.counts || {};
    const lastRun = (data.recent_runs || [])[0];
    const srcText = (data.observed_sources || [])
      .map(s => `${SOURCE_LABELS[s.source_code] || s.source_code}: ${s.min_date} → ${s.max_date}`)
      .join(' · ');
    const cards = [
      [formatCount(c.stations), 'Trạm khí tượng hoạt động'],
      [formatCount(c.daily_observed), 'Dòng quan trắc ngày (ERA5 + past_days)'],
      [formatCount(c.daily_forecast_snapshot), 'Ảnh chụp dự báo (append-only)'],
      [formatCount(c.daily_feature_mart), 'Dòng đặc trưng ML (feature mart)'],
      [lastRun ? lastRun.status : '—', lastRun ? `Lượt chạy gần nhất (${lastRun.run_mode})` : 'Chưa có lượt chạy'],
    ];
    kpiHost.replaceChildren(
      ...cards.map(([val, lbl]) => {
        const box = node('div');
        box.append(node('strong', String(val)), node('span', lbl));
        return box;
      }),
    );
    if (srcText) kpiHost.append(node('p', `Nguồn đang lưu: ${srcText}`, 'subtle meteo-source-note'));
  }

  function renderFreshness(data) {
    const rows = (data.stations || []).map(s => [
      `${s.station_name} (${s.station_code})`,
      AXIS_LABELS[s.axis_role] || s.axis_role,
      s.latest_obs_date || '—',
      s.era5_latest_date || '—',
      s.missing_days_last_30 ?? '—',
      s.latest_issue_date || '—',
      s.coordinate_quality || '—',
    ]);
    freshnessHost.replaceChildren(
      node('h4', 'Độ mới dữ liệu 9 trạm khí tượng'),
      buildTable(
        ['Trạm', 'Vai trò trục', 'Ngày đo mới nhất', 'ERA5 mới nhất', 'Thiếu 30 ngày', 'Dự báo mới nhất', 'Tọa độ'],
        rows,
        'Chưa có trạm khí tượng nào.',
      ),
    );
  }

  function renderStationDetail(data) {
    const s = data.station || {};
    const f = data.latest_features;
    const featStrip = node('div', undefined, 'meteo-feature-strip');
    if (f) {
      const items = [
        ['Ngày tham chiếu', f.ref_date],
        ['Mưa 7 / 30 ngày (mm)', `${fmt(f.precip_sum_7d, 1)} / ${fmt(f.precip_sum_30d, 1)}`],
        ['Chuỗi ngày khô', `${formatCount(f.dry_spell_days)} ngày`],
        ['Gió vào bờ TB 3 / 7d (m/s)', `${fmt(f.onshore_wind_mean_3d)} / ${fmt(f.onshore_wind_mean_7d)}`],
        ['Gió max 3d (m/s)', fmt(f.wind_max_3d)],
        ['Dị thường khí áp 7d (hPa)', fmt(f.msl_anomaly_7d)],
      ];
      for (const [label, value] of items) {
        const item = node('div');
        item.append(node('span', label), node('strong', String(value)));
        featStrip.append(item);
      }
    } else {
      featStrip.append(node('p', 'Chưa có dòng đặc trưng ML cho trạm này.', 'subtle'));
    }

    const obsRows = (data.observed || []).map(r => [
      r.obs_date,
      SOURCE_LABELS[r.source_code] || r.source_code,
      fmt(r.precip_sum_mm, 1),
      `${fmt(r.temp_mean_c, 1)} / ${fmt(r.temp_max_c, 1)}`,
      fmt(r.msl_pressure_mean_hpa, 1),
      `${fmt(r.wind_speed_mean_ms, 1)} / ${fmt(r.wind_speed_max_ms, 1)}`,
      fmt(r.onshore_wind_mean_ms, 2),
      r.wind_dir_dominant_deg == null ? '—' : `${Math.round(r.wind_dir_dominant_deg)}°`,
      r.quality_flag,
    ]);

    const fcRows = (data.forecast || []).map(r => [
      r.target_date,
      `Trước ${r.lead_days} ngày`,
      fmt(r.precip_sum_mm, 1),
      `${fmt(r.temp_mean_c, 1)} / ${fmt(r.temp_max_c, 1)}`,
      fmt(r.msl_pressure_mean_hpa, 1),
      `${fmt(r.wind_speed_mean_ms, 1)} / ${fmt(r.wind_speed_max_ms, 1)}`,
      fmt(r.onshore_wind_mean_ms, 2),
    ]);

    stationSection.replaceChildren(
      node('h4', `Chi tiết trạm ${s.station_name || s.station_code} (trục gió vào bờ ${fmt(s.onshore_axis_deg, 0)}°)`),
      featStrip,
      node('h5', `Chuỗi quan trắc ưu tiên (${obsRows.length} ngày)`),
      buildTable(
        ['Ngày', 'Nguồn', 'Mưa (mm)', 'Nhiệt TB/Max (°C)', 'Khí áp (hPa)', 'Gió TB/Max (m/s)', 'Gió vào bờ (m/s)', 'Hướng', 'QA'],
        obsRows,
        'Chưa có số đo khí tượng.',
      ),
      node('h5', data.forecast_issue_date ? `Ảnh chụp dự báo phát hành ${data.forecast_issue_date}` : 'Ảnh chụp dự báo mới nhất'),
      buildTable(
        ['Ngày đích', 'Tầm', 'Mưa (mm)', 'Nhiệt TB/Max (°C)', 'Khí áp (hPa)', 'Gió TB/Max (m/s)', 'Gió vào bờ (m/s)'],
        fcRows,
        'Chưa có ảnh chụp dự báo cho trạm này.',
      ),
    );
  }

  function renderBiasAudit(data) {
    const w = data.windows || {};
    const windowSummary = [
      w.era5?.row_count ? `ERA5: ${w.era5.min_date} → ${w.era5.max_date} (${formatCount(w.era5.row_count)} dòng)` : 'ERA5: chưa có',
      w.openmeteo_past_days?.row_count ? `Forecast past_days: ${w.openmeteo_past_days.min_date} → ${w.openmeteo_past_days.max_date} (${formatCount(w.openmeteo_past_days.row_count)} dòng)` : 'Forecast past_days: chưa có',
      w.openmeteo_forecast_snapshot?.row_count ? `Forecast snapshot: ${w.openmeteo_forecast_snapshot.min_date} → ${w.openmeteo_forecast_snapshot.max_date} (${formatCount(w.openmeteo_forecast_snapshot.row_count)} dòng)` : 'Forecast snapshot: chưa có',
    ].join(' · ');

    const renderGroup = (heading, group) => {
      const box = node('div');
      box.append(node('h5', heading));
      if (!group || group.paired_rows === 0) {
        box.append(node('p', 'Chưa có ngày trùng nhau giữa nguồn Open-Meteo này và ERA5 (do ERA5 có độ trễ ~5 ngày); bảng sẽ tự tính Bias / MAE / RMSE ngay khi ERA5 cập nhật qua các ngày đã lưu.', 'subtle'));
        return box;
      }
      const rows = (group.metrics || []).map(m => [
        `${m.label} (${m.unit})`,
        formatCount(m.n),
        fmt(m.mean_era5, 3),
        fmt(m.mean_compare, 3),
        fmt(m.bias, 3),
        fmt(m.mae, 3),
        fmt(m.rmse, 3),
      ]);
      box.append(buildTable(
        ['Biến', 'Số cặp (n)', 'TB ERA5', 'TB Open-Meteo', 'Độ lệch (Bias)', 'MAE', 'RMSE'],
        rows,
        'Chưa có cặp đối chiếu.',
      ));
      return box;
    };

    auditSection.replaceChildren(
      node('h4', `Đối chiếu độ lệch Open-Meteo so với ERA5 (${data.station_code || 'toàn bộ 9 trạm'})`),
      node('p', windowSummary, 'subtle'),
      renderGroup('1. Open-Meteo past_days vs ERA5', data.past_days_vs_era5),
      renderGroup('2. Ảnh chụp dự báo Open-Meteo vs ERA5', data.forecast_snapshot_vs_era5),
    );
  }

  function renderRuns(data) {
    const rows = (data.recent_runs || []).map(r => [
      r.started_at_utc ? r.started_at_utc.slice(0, 19).replace('T', ' ') : '—',
      r.source_code,
      r.run_mode,
      r.status,
      `${r.stations_succeeded}/${r.stations_requested}`,
      formatCount(r.rows_observed_upserted),
      formatCount(r.rows_forecast_inserted),
      formatCount(r.rows_features_written),
    ]);
    runsHost.replaceChildren(
      buildTable(
        ['Bắt đầu (UTC)', 'Nguồn', 'Chế độ', 'Trạng thái', 'Trạm OK', 'Observed', 'Forecast', 'Features'],
        rows,
        'Chưa có nhật ký ETL.',
      ),
    );
  }

  async function loadStationAndAudit() {
    if (disposed || !renderAccessState() || !stationSelect.value) return;
    const selected = stationSelect.value;
    const days = Number(daysSelect.value) || 30;
    const auditCode = auditScopeSelect.value === 'station' ? selected : null;
    const sReq = stationGate.next();
    const aReq = auditGate.next();
    try {
      const [stationData, auditData] = await Promise.all([
        api.stationDaily(selected, days, sReq),
        api.biasAudit(auditCode, aReq),
      ]);
      if (disposed || !sReq.isCurrent() || !aReq.isCurrent()) return;
      renderStationDetail(stationData);
      renderBiasAudit(auditData);
    } catch (error) {
      if (error.name === 'AbortError' || disposed || !sReq.isCurrent()) return;
      stationSection.replaceChildren(node('p', `Không đọc được chi tiết trạm khí tượng: ${error.message}`, 'notice error'));
    }
  }

  async function load() {
    if (disposed || !renderAccessState()) return;
    const req = freshnessGate.next();
    refreshBtn.disabled = true;
    statusLine.textContent = 'Đang tải dữ liệu pipeline khí tượng (meteo_etl)…';
    try {
      const data = await api.freshness(req);
      if (disposed || !req.isCurrent()) return;
      stations = data.stations || [];
      const current = stationSelect.value;
      stationSelect.replaceChildren();
      for (const s of stations) {
        const opt = node('option', `${s.station_name} (${s.station_code})`);
        opt.value = s.station_code;
        stationSelect.append(opt);
      }
      if (stations.some(s => s.station_code === current)) {
        stationSelect.value = current;
      } else if (stations.some(s => s.station_code === 'CUA_TIEU_OFFSHORE')) {
        stationSelect.value = 'CUA_TIEU_OFFSHORE';
      }
      renderKpis(data);
      renderFreshness(data);
      renderRuns(data);
      statusLine.textContent = `Đã tải ${formatCount(data.station_count)} trạm từ PostgreSQL (schema meteo_etl).`;
      await loadStationAndAudit();
    } catch (error) {
      if (error.name === 'AbortError' || disposed || !req.isCurrent()) return;
      kpiHost.replaceChildren();
      freshnessHost.replaceChildren();
      stationSection.replaceChildren();
      auditSection.replaceChildren();
      runsHost.replaceChildren();
      statusLine.textContent = `Không tải được dữ liệu khí tượng: ${error.message}`;
    } finally {
      if (!disposed) refreshBtn.disabled = false;
    }
  }

  refreshBtn.addEventListener('click', load);
  stationSelect.addEventListener('change', loadStationAndAudit);
  daysSelect.addEventListener('change', loadStationAndAudit);
  auditScopeSelect.addEventListener('change', loadStationAndAudit);

  renderAccessState();

  return {
    load,
    clearPrivate() {
      freshnessGate.next();
      stationGate.next();
      auditGate.next();
      kpiHost.replaceChildren();
      freshnessHost.replaceChildren();
      stationSection.replaceChildren();
      auditSection.replaceChildren();
      runsHost.replaceChildren();
      statusLine.textContent = 'Chưa tải dữ liệu khí tượng.';
      renderAccessState();
    },
    destroy() {
      disposed = true;
      freshnessGate.next();
      stationGate.next();
      auditGate.next();
      host.replaceChildren();
    },
  };
}
