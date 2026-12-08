import test from 'node:test';
import assert from 'node:assert/strict';
import { stationReading, interpolationReading, stationPageUrl, popupGroups, resolveCatalogStation } from '../frontend/src/features/map-reading.js';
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
  assert.equal(r.label,'Dự báo D+3'); assert.match(r.tooltip,/Dự báo tương lai · nghiên cứu/); assert.match(r.tooltip,/Nguồn: /);
  assert.equal(stationReading(station, frame({ec_mS_m:5,value_basis:'OBSERVED'})).label,'Thực đo');
  assert.equal(stationReading(station, frame({ec_mS_m:5,converted_from_g_l:true})).label,'Ước tính');
  assert.equal(stationReading(station, frame({ec_mS_m:5,value_basis:'MODEL'})).label,'Ước tính');
  assert.equal(stationReading(station, {...frame({ec_mS_m:5,value_basis:'MODEL'}),forecast:{status:'POSTHOC_RECONSTRUCTION'}}).label,'Tái dựng');
  assert.equal(stationReading(station, frame()).label,'');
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
  assert.deepEqual(groups[0].rows.map(r => r.text), ['0 g/L']);               // no-data EC row not listed
  assert.equal(groups[1].rows[0].text, '232,44 cm');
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
