import test from 'node:test';
import assert from 'node:assert/strict';
import { stationReading, interpolationReading } from '../frontend/src/features/map-reading.js';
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
