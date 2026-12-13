import test from 'node:test';
import assert from 'node:assert/strict';
import { stationReading, interpolationReading, stationPageUrl, popupGroups, resolveCatalogStation, seriesStatisticForObservationType, formatMonthlyLatestHeader, quantityLabel, splitStationPickerGroups, sortStationsByCoverage, shouldHideSupplementInForecast, isPresentationStation, shouldShowStationOnMap, stationOptionLabel, buildFocusMaskRings, SOVEREIGNTY_LABELS, SOVEREIGNTY_MIN_RESOLUTION } from '../frontend/src/features/map-reading.js';
import { dailyProfileData } from '../frontend/src/features/river-profile.js';

const station = { station_id: 'A', name: 'Trạm A' };
const frame = row => ({ observation_date: '2026-01-23', observation_type: 'at_07h', daily_station_observations: row ? [{station:'A', ...row}] : [] });
test('station card uses the selected date and zero is a valid EC value', () => {
  const r = stationReading(station, frame({ec_mS_m:0, value_basis:'OBSERVED', source_labels:['Nguồn được phép']}));
  assert.equal(r.status,'AVAILABLE'); assert.equal(r.value,'0 mS/m');
  assert.match(r.time,/2026-01-23.*lúc 07h/); assert.equal(r.source,'Nguồn được phép');
  assert.equal(stationReading(station,frame({ec_mS_m:100}),'salinity').value,'0,64 g/L');
});
test('missing and restricted observations have different explicit explanations', () => {
  assert.match(stationReading(station,frame()).value,/Trạm chưa có số đo EC lúc 07h ngày này/);
  const withheld = stationReading(station,frame({ec_mS_m:null,value_withheld:true}));
  assert.equal(withheld.status,'WITHHELD'); assert.equal(withheld.value,'Giá trị EC hạn chế công bố');
});
test('a reconstructed value and converted EC are never labelled direct measurements', () => {
  assert.match(stationReading(station,frame({ec_mS_m:20,value_basis:'MODEL'})).kind,/không phải số đo/);
  assert.match(stationReading(station,frame({ec_mS_m:20,converted_from_g_l:true})).kind,/quy đổi/);
});
test('card keeps one short label next to the value and moves the long wording to the tooltip', () => {
  const future = { ...frame({ec_mS_m:20,value_basis:'MODEL'}), delivery_kind:'FUTURE_FORECAST', model:{horizon:3} };
  const r = stationReading(station, future);
  assert.equal(r.label,'Dự báo T6 23/01'); assert.match(r.tooltip,/Dự báo tương lai · nghiên cứu/); assert.match(r.tooltip,/Nguồn: /);
  assert.equal(stationReading(station, frame({ec_mS_m:5,value_basis:'OBSERVED'})).label,'Thực đo');
  assert.equal(stationReading(station, frame({ec_mS_m:5,converted_from_g_l:true})).label,'Ước tính');
  assert.equal(stationReading(station, frame({ec_mS_m:5,value_basis:'MODEL'})).label,'Ước tính');
  assert.equal(stationReading(station, {...frame({ec_mS_m:5,value_basis:'MODEL'}),forecast:{status:'POSTHOC_RECONSTRUCTION'}}).label,'Tái dựng');
  assert.equal(stationReading(station, frame()).label,'');
});
test('a persistence fallback is labelled as the last own reading, not as a model forecast', () => {
  const future = { ...frame({ec_mS_m:20,value_basis:'MODEL',value_source:'PERSISTENCE'}), delivery_kind:'FUTURE_FORECAST', model:{horizon:1} };
  const r = stationReading(station, future);
  assert.equal(r.label,'Số đo cuối');
  assert.match(r.kind,/persistence/);
  assert.doesNotMatch(r.kind,/Dự báo tương lai/);
});
test('station page link carries the station and the viewed day', () => {
  assert.equal(stationPageUrl('VAM_KENH','2026-03-05'),'station.html?id=VAM_KENH&date=2026-03-05');
  assert.equal(stationPageUrl('A B'),'station.html?id=A+B');
});
test('popup lists every variable by group; missing is explicit, zero is a value, restricted is marked', () => {
  const v = (id, group, label, unit, status, value, extra = {}) => ({ id, group, label, unit, withheld: false, status, points: [{ time: '2026-03-05', value, status }], ...extra });
  const groups = popupGroups({ variables: [
    v('salinity', 'SALINITY', 'Độ mặn', 'g/L', 'OK', 0), v('ec', 'SALINITY', 'EC', 'mS/m', 'NO_DATA', null),
    v('tide_max', 'HYDRO_TIDE', 'Triều cao nhất', 'cm', 'OK', 232.44),
    { id: 'q_kratie', group: 'HYDRO_TIDE', label: 'Q Kratie', unit: 'm³/s', withheld: true, status: 'WITHHELD', points: [] }] });
  assert.deepEqual(groups.map(g => g.key), ['SALINITY', 'HYDRO_TIDE']);      // METEO has no value: group not listed
  assert.deepEqual(groups[0].rows.map(r => r.text), ['0,00 g/L']);               // no-data EC row not listed
  assert.equal(groups[1].rows[0].text, '2,32 m');
  assert.equal(groups[1].rows[1].text, 'Nội bộ (cần đăng nhập)');
  assert.match(groups[1].rows[1].label, /Lưu lượng Kratie \(m³\/s\) · nội bộ/);
  assert.ok(groups.every(g => g.rows.every(r => r.text !== '—')));
  assert.doesNotMatch(popupGroups({ variables: [{ id: 'salinity', group: 'SALINITY', unit: 'g/L (derived from ec_unified: EC x 0.0064)', points: [{ status: 'OK', value: 1 }] }] })[0].rows[0].text, /derived/);
});
test('a forecast is never labelled as a measurement', () => {
  const future = { ...frame({ec_mS_m:20,value_basis:'MODEL'}), delivery_kind:'FUTURE_FORECAST', model:{horizon:1} };
  assert.doesNotMatch(stationReading(station, future).label,/Thực đo/);
});
const piece = (status,ec) => ({properties:{status,ec_mS_m:ec,system:'S',system_label:'Sông Tiền',chainage_km:5,left_anchor:{station:'A',value_basis:'OBSERVED'},right_anchor:{station:'B',value_basis:'OBSERVED'}}});
test('legend identifies quantity, river and observations; withheld geometry is not claimed as EC interpolation', () => {
  const f = {...frame(),strict_segments:[piece('INTERPOLATED',100)]};
  const r = interpolationReading(f); assert.match(r.label,/EC \(mS\/m\)/); assert.match(r.detail,/Sông Tiền/); assert.match(r.detail,/điểm quan trắc/);
  assert.match(interpolationReading({...f,strict_segments:[piece('WITHHELD',null)]}).detail,/không phải đường giá trị nội suy công khai/);
  assert.match(interpolationReading({...f,strict_segments:[]}).detail,/Chưa đủ trạm EC hợp lệ trên cùng tuyến/);
  assert.match(interpolationReading(f,'ec',false).detail,/Nội suy đang tắt/);
});
test('profile excludes unused stations and uses exactly the map pieces and unit', () => {
  const f={...frame(),strict_segments:[piece('INTERPOLATED',100)],routes:[{route_id:'S',label:'Sông Tiền',anchors:[
    {station:'A',name:'Trạm A',chainage_km:0,ec_mS_m:80}, {station:'B',name:'Trạm B',chainage_km:10,ec_mS_m:120},
    {station:'C',name:'Ngoài đoạn',chainage_km:20,ec_mS_m:999}]}]};
  const p=dailyProfileData(f,'salinity'); assert.deepEqual(p.systems[0].anchors.map(a=>a.name),['Trạm A','Trạm B']);
  assert.equal(p.systems[0].pieces[0].value,.64); assert.equal(p.unit,'g/L');
});
test('resolveCatalogStation maps MRC/meteo aliases to catalog stations and keeps RIA2 PostgreSQL-only', () => {
  const catalog = [
    { station_id: 'MYTHO', name: 'Mỹ Tho', source_codes: ['MRC_VN_019805'] },
    { station_id: 'VAMKENH', name: 'Vàm Kênh' },
  ];
  assert.equal(resolveCatalogStation('MRC_VN_019805', catalog)?.station_id, 'MYTHO');
  assert.equal(resolveCatalogStation('MY_THO', catalog)?.station_id, 'MYTHO');
  assert.equal(resolveCatalogStation('VAMKENH', catalog)?.station_id, 'VAMKENH');
  assert.equal(resolveCatalogStation('RIA2_DT_01', catalog), null);
  assert.equal(resolveCatalogStation('UNKNOWN_SITE', catalog), null);
});

test('popupGroups never labels model or forecast values as measured salinity and removes duplicate units', () => {
  const futureFrame = {
    observation_date: '2026-12-08',
    observation_type: 'at_07h',
    value_basis: 'delivery',
    delivery_kind: 'FUTURE_FORECAST',
    model: { family: 'RF', horizon: 3 },
  };
  const futureGroups = popupGroups(
    { variables: [{ id: 'salinity', group: 'SALINITY', points: [{ status: 'NO_DATA', value: null }] }] },
    1000,
    { row: { value_basis: 'MODEL', ec_mS_m: 1000 }, frame: futureFrame, unit: 'ec', source: 'Mô hình RF' },
  );
  assert.equal(futureGroups[0].rows[0].label, 'Dự báo mô hình T3 08/12 (RF) — EC quy đổi (0,0064 g/L = 1 mS/m)');
  assert.equal(futureGroups[0].rows[0].text, '1.000 mS/m');
  assert.equal(futureGroups[0].rows[1].label, 'Dự báo mô hình T3 08/12 (RF) — Độ mặn');
  assert.equal(futureGroups[0].rows[1].text, '6,40 g/L');
  assert.ok(futureGroups[0].rows.every(r => !r.label.includes('thực đo')));

  const reconFrame = {
    observation_date: '2025-03-05',
    observation_type: 'at_07h',
    value_basis: 'delivery',
    delivery_kind: 'HISTORICAL_RECONSTRUCTION',
    forecast: { status: 'POSTHOC_RECONSTRUCTION' },
    model: { family: 'RF' },
  };
  const reconGroups = popupGroups(
    {
      variables: [
        { id: 'salinity', group: 'SALINITY', points: [{ status: 'OK', value: 12.81, source: 'Bản tin Tiền Giang' }] },
        { id: 'rf_salinity', group: 'SALINITY', points: [{ status: 'OK', value: 11.5, source: 'RF' }] },
        { id: 'ec', group: 'SALINITY', points: [{ status: 'OK', value: 2001.563, source: 'Bản tin Tiền Giang' }] },
      ],
    },
    1800,
    { row: { value_basis: 'MODEL', ec_mS_m: 1800 }, frame: reconFrame, unit: 'salinity', source: 'RF DIRECT_DAILY_V2' },
  );
  assert.equal(reconGroups[0].rows[0].id, 'map_model_salinity');
  assert.equal(reconGroups[0].rows[0].label, 'Tái dựng mô hình (RF) — Độ mặn');
  assert.equal(reconGroups[0].rows[1].id, 'map_model_ec');
  assert.ok(!reconGroups[0].rows.some(r => r.id === 'rf_salinity'));
  assert.equal(reconGroups[0].rows[2].label, 'Độ mặn thực đo đối chiếu (lúc 07h)');
  assert.equal(reconGroups[0].rows[3].label, 'EC quy đổi từ thực đo (đối chiếu)');
  assert.ok(reconGroups[0].rows.every(r => !r.label.includes('(mS/m) (mS/m)')));

  const withheldGroups = popupGroups(
    { variables: [{ id: 'salinity', group: 'SALINITY', withheld: true, points: [] }] },
    null,
    { row: { value_basis: 'MODEL', value_withheld: true }, frame: reconFrame, unit: 'ec', source: 'RF' },
  );
  assert.ok(!withheldGroups[0].rows.some(r => r.id.startsWith('map_model_')));
  assert.equal(withheldGroups[0].rows[0].text, 'Nội bộ (cần đăng nhập)');
});

test('seriesStatisticForObservationType maps map observation types to backend statistics', () => {
  assert.equal(seriesStatisticForObservationType('at_07h'), 'at_07h');
  assert.equal(seriesStatisticForObservationType('daily_max_2peaks'), 'daily_max');
  assert.equal(seriesStatisticForObservationType('tidal_peak_am'), 'daily_max');
  assert.equal(seriesStatisticForObservationType('tidal_peak_pm'), 'daily_max');
  assert.equal(seriesStatisticForObservationType('max_to_morning'), 'bulletin_max');
  assert.equal(seriesStatisticForObservationType('period_max'), 'period_max');
  assert.equal(seriesStatisticForObservationType('unknown'), 'at_07h');
});

test('formatMonthlyLatestHeader respects selected EC vs salinity unit', () => {
  const latest = {
    near_realtime_summary: {
      latest_observed_salinity_g_l: 1.6,
      latest_observed_salinity_date: '2026-12-08',
      latest_observed_age_days: 3,
    },
    groups: [{ key: 'SALINITY', items: [{ id: 'ec', status: 'AVAILABLE', value: 250 }] }],
  };
  const ecHeader = formatMonthlyLatestHeader(latest, 'ec');
  assert.equal(ecHeader.value, '250 mS/m');
  assert.equal(ecHeader.badge, 'Ước tính');
  assert.match(ecHeader.time, /EC quy đổi từ độ mặn thực đo gần nhất: 2026-12-08 \(cách 3 ngày\)/);

  const salHeader = formatMonthlyLatestHeader(latest, 'salinity');
  assert.equal(salHeader.value, '1,60 g/L');
  assert.equal(salHeader.badge, 'Thực đo');
  assert.match(salHeader.time, /Đo thực tế gần nhất: 2026-12-08/);

  const rfOnly = { near_realtime_summary: { rf_today_g_l: 0.64 } };
  assert.equal(formatMonthlyLatestHeader(rfOnly, 'ec').value, 'RF hôm nay: 100 mS/m');
  assert.equal(formatMonthlyLatestHeader(rfOnly, 'ec').badge, 'Dự báo');
  assert.equal(formatMonthlyLatestHeader(rfOnly, 'salinity').value, 'RF hôm nay: 0,64 g/L');

  assert.equal(formatMonthlyLatestHeader({}, 'ec').value, 'Chưa có giá trị EC công khai');
  assert.equal(formatMonthlyLatestHeader({}, 'salinity').value, 'Chưa có độ mặn công khai');
});

test('quantityLabel, interpolationReading and missing model reading reflect active mode and unit', () => {
  const dailyObserved = { ...frame(), value_basis: 'observed', strict_segments: [] };
  const dailyRecon = { ...frame(), value_basis: 'delivery', forecast: { status: 'POSTHOC_RECONSTRUCTION' }, strict_segments: [] };
  const dailyFuture = { ...frame(), value_basis: 'delivery', delivery_kind: 'FUTURE_FORECAST', strict_segments: [] };
  assert.equal(quantityLabel('salinity', dailyObserved), 'Độ mặn');
  assert.equal(quantityLabel('salinity', { year_month: '2026-12' }), 'Độ mặn quy đổi');
  assert.match(interpolationReading(dailyObserved, 'ec').label, /Số đo thực tế/);
  assert.match(interpolationReading(dailyObserved, 'ec').detail, /chế độ Số đo thực tế/);
  assert.match(interpolationReading(dailyRecon, 'ec').label, /Tái dựng mô hình/);
  assert.match(interpolationReading(dailyFuture, 'salinity').label, /Dự báo mô hình/);
  assert.match(stationReading(station, { ...frame(), value_basis: 'model' }).value, /Chưa có kết quả mô hình/);
});

test('popupGroups keeps concise tide & meteo labels while retaining unit and source tooltip', () => {
  const groups = popupGroups({
    variables: [
      { id: 'tide_max', group: 'HYDRO_TIDE', source: 'FES2022b', points: [{ status: 'OK', value: 145.2 }] },
      { id: 'meteo_temp', group: 'METEO', source: 'Open-Meteo', points: [{ status: 'OK', value: 28.5 }] },
      { id: 'meteo_precip', group: 'METEO', source: 'Open-Meteo', points: [{ status: 'OK', value: 1.8 }] },
      { id: 'meteo_wind_speed', group: 'METEO', source: 'Open-Meteo', points: [{ status: 'OK', value: 3.1 }] },
    ],
  });
  const tideRow = groups[0].rows[0];
  assert.equal(tideRow.label, 'Đỉnh triều ngày');
  assert.equal(tideRow.text, '1,45 m');
  assert.equal(tideRow.source, 'FES2022b');
  const meteoRows = groups[1].rows;
  assert.deepEqual(meteoRows.map(r => r.label), ['Nhiệt độ TB ngày', 'Lượng mưa ngày', 'Tốc độ gió TB']);
  assert.ok(meteoRows.every(r => !r.label.includes('Open-Meteo theo tọa độ')));
  assert.equal(meteoRows[0].text, '28,5 °C');
  assert.equal(meteoRows[0].source, 'Open-Meteo');
});

test('splitStationPickerGroups separates primary daily stations from supplement & sparse sites', () => {
  const { primary, secondary } = splitStationPickerGroups([
    { station_id: 'SUP_1', name: 'Cống Xuân Hòa', supplement: true, days: 1, capabilities: {} },
    { station_id: 'VK', name: 'Vàm Kênh', supplement: false, days: 500, capabilities: { F: true } },
    { station_id: 'SPARSE', name: 'Điểm thưa', supplement: false, days: 3, capabilities: {} },
    { station_id: 'LH', name: 'Long Hải', supplement: false, days: 400, capabilities: { E: true } },
  ]);
  assert.deepEqual(primary.map(s => s.station_id), ['LH', 'VK']);
  assert.deepEqual(secondary.map(s => s.station_id), ['SUP_1', 'SPARSE']);
});

test('shouldHideSupplementInForecast hides unmeasured supplement markers in delivery/model mode unless selected or toggled', () => {
  const sup = { station_id: 'AN_DINH_CONG_XUAN_HOA', supplement: true };
  const main = { station_id: 'VAM_KENH', supplement: false };
  const fcFrame = { observation_date: '2026-12-13', value_basis: 'delivery', daily_station_observations: [{ station: 'VAM_KENH', ec_mS_m: 100 }] };
  const obsFrame = { observation_date: '2026-12-13', value_basis: 'observed', daily_station_observations: [] };
  assert.equal(shouldHideSupplementInForecast(sup, fcFrame, null, false), true);
  assert.equal(shouldHideSupplementInForecast(sup, fcFrame, 'AN_DINH_CONG_XUAN_HOA', false), false);
  assert.equal(shouldHideSupplementInForecast(sup, fcFrame, null, true), false);
  assert.equal(shouldHideSupplementInForecast(sup, obsFrame, null, false), false);
  assert.equal(shouldHideSupplementInForecast(main, fcFrame, null, false), false);
});

test('isPresentationStation, shouldShowStationOnMap and stationOptionLabel unify readiness across pickers and map', () => {
  const vk = { station_id: 'VAM_KENH', name: 'Vàm Kênh', branch: 'Cửa Tiểu', presentation_ready: true, has_rf: true, has_intraday_2h: true };
  const sparse = { station_id: 'SPARSE', name: 'Điểm lẻ', presentation_ready: false, has_rf: false, has_intraday_2h: false };
  assert.equal(isPresentationStation(vk), true);
  assert.equal(isPresentationStation(sparse), false);
  assert.equal(shouldShowStationOnMap(sparse, { showAll: false, selectedId: null }), false);
  assert.equal(shouldShowStationOnMap(sparse, { showAll: false, selectedId: 'SPARSE' }), true);
  assert.equal(shouldShowStationOnMap(sparse, { showAll: true, selectedId: null }), true);
  assert.equal(stationOptionLabel(vk), 'Vàm Kênh · Cửa Tiểu · RF + Sóng 2h');
  const grouped = splitStationPickerGroups([sparse, vk]);
  assert.deepEqual(grouped.primary.map(s => s.station_id), ['VAM_KENH']);
  assert.deepEqual(grouped.secondary.map(s => s.station_id), ['SPARSE']);
});

test('buildFocusMaskRings builds an inverted Mercator world polygon with CW province holes', () => {
  assert.deepEqual(buildFocusMaskRings([]), []);
  const ccwSquare = [[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]];
  const cwSquare = [[20, 20], [20, 30], [30, 30], [30, 20], [20, 20]];
  const rings = buildFocusMaskRings([ccwSquare, cwSquare]);
  assert.equal(rings.length, 3);
  const signedArea = r => r.slice(0, -1).reduce((s, p, i) => s + p[0] * r[i + 1][1] - r[i + 1][0] * p[1], 0) / 2;
  assert.ok(signedArea(rings[0]) > 0);
  assert.ok(signedArea(rings[1]) < 0);
  assert.ok(signedArea(rings[2]) < 0);
});

test('sovereignty labels include Hoang Sa, Truong Sa and Bien Dong with zoom <= 7.5 threshold', () => {
  assert.ok(SOVEREIGNTY_MIN_RESOLUTION >= 850 && SOVEREIGNTY_MIN_RESOLUTION <= 880);
  const byId = new Map(SOVEREIGNTY_LABELS.map(item => [item.id, item]));
  assert.match(byId.get('hoang_sa')?.text || '', /Quần đảo Hoàng Sa \(Việt Nam\).*TP\. Đà Nẵng/s);
  assert.match(byId.get('truong_sa')?.text || '', /Quần đảo Trường Sa \(Việt Nam\).*Tỉnh Khánh Hòa/s);
  assert.equal(byId.get('bien_dong')?.text, 'Biển Đông');
  assert.ok(byId.get('hoang_sa').lat > 15 && byId.get('hoang_sa').lon > 110);
  assert.ok(byId.get('truong_sa').lat < 12 && byId.get('truong_sa').lon > 112);
});

test('sortStationsByCoverage orders geolocated ready stations by coverage days descending then chainage', () => {
  const ordered = sortStationsByCoverage([
    { station_id: 'NO_LOC', name: 'A', location: null, days: 999, presentation_ready: false },
    { station_id: 'SP', name: 'B', location: { lat: 10, lon: 106 }, days: 20, presentation_ready: false },
    { station_id: 'MID', name: 'C', location: { lat: 10, lon: 106 }, days: 500, chainage_km: 19, presentation_ready: true },
    { station_id: 'TOP', name: 'D', location: { lat: 10, lon: 106 }, days: 1200, chainage_km: 2, presentation_ready: true },
  ]);
  assert.deepEqual(ordered.map(s => s.station_id), ['TOP', 'MID', 'SP', 'NO_LOC']);
});
