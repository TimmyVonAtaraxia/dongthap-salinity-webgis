import importlib.util
from pathlib import Path
import unittest
from datetime import date, timedelta
from unittest.mock import patch

import numpy as np
import pandas as pd
from backend.services import station_research, trained_daily

spec=importlib.util.spec_from_file_location('new_daily_training',Path(__file__).resolve().parents[1]/'scripts/research/train_daily_delivery.py')
training=importlib.util.module_from_spec(spec);spec.loader.exec_module(training)



def setUpModule():
    # the served run checks it runs on the warehouse it was trained on; that snapshot is derived and git-ignored
    from scripts.processing import build_canonical_snapshot
    build_canonical_snapshot.ensure()


class TrainingInputTests(unittest.TestCase):
    def setUp(self):
        self.meta={'A':dict(river_system='S',chainage_km=10),'B':dict(river_system='S',chainage_km=1)}
        self.day=pd.Timestamp('2026-01-10').as_unit('ns')
        self.table=pd.DataFrame([dict(station_id=u,date=self.day+pd.Timedelta(days=offset),value=value) for u,offset,value in [('A',-1,2),('A',7,9),('B',-1,3),('B',7,10)]])

    def test_future_values_cannot_change_inputs(self):
        one=training.features('A',self.day,7,training.series_index(self.table),self.meta,['A','B'],{})
        changed=self.table.copy();changed.loc[changed.date>self.day,'value']=999
        two=training.features('A',self.day,7,training.series_index(changed),self.meta,['A','B'],{})
        self.assertEqual(one,two)
        self.assertEqual(one['latest'],2)
        self.assertEqual(one['age'],1)
        self.assertEqual(one['h'],7)

    def test_missing_history_is_explicit_and_does_not_use_hidden_own_value(self):
        f=training.features('A',self.day,7,training.series_index(self.table),self.meta,['A','B'],{},hide_history=True)
        self.assertEqual(f['own_missing'],1)
        self.assertEqual(f['latest'],0)
        self.assertEqual(f['count14'],0)
        self.assertEqual(f['sea_value'],3)
        self.assertEqual(f['land_missing'],1)

    def test_future_meteo_values_cannot_change_inputs(self):
        day_ord=self.day.date().toordinal()
        meteo={
            'CUA_TIEU_OFFSHORE':{
                day_ord:dict(wind_max=6.5,onshore=2.0,msl=1012.0,precip=0.0,temp=27.0,et0=4.0),
                day_ord-1:dict(wind_max=5.5,onshore=1.0,msl=1011.5,precip=0.0,temp=26.5,et0=3.8),
                day_ord+1:dict(wind_max=99.0,onshore=99.0,msl=900.0,precip=999.0,temp=50.0,et0=50.0),
            },
            'MY_THO':{
                day_ord:dict(wind_max=4.0,onshore=1.0,msl=1012.0,precip=2.5,temp=28.0,et0=4.2),
                day_ord-2:dict(wind_max=3.5,onshore=0.8,msl=1012.0,precip=1.5,temp=27.5,et0=3.8),
                day_ord+3:dict(wind_max=99.0,onshore=99.0,msl=900.0,precip=500.0,temp=50.0,et0=50.0),
            },
            '__meta__':{'max_date':'2026-01-13'},
        }
        one=training.features('A',self.day,7,training.series_index(self.table),self.meta,['A','B'],{},meteo=meteo)
        meteo_future_wiped={
            'CUA_TIEU_OFFSHORE':{k:v for k,v in meteo['CUA_TIEU_OFFSHORE'].items() if k<=day_ord},
            'MY_THO':{k:v for k,v in meteo['MY_THO'].items() if k<=day_ord},
            '__meta__':{'max_date':'2026-01-10'},
        }
        two=training.features('A',self.day,7,training.series_index(self.table),self.meta,['A','B'],{},meteo=meteo_future_wiped)
        self.assertEqual(one,two)
        self.assertEqual(one['meteo_missing'],0)
        self.assertAlmostEqual(one['meteo_wind_max'],6.5)
        self.assertAlmostEqual(one['meteo_onshore_3d'],1.5)
        self.assertAlmostEqual(one['meteo_rain_7d'],4.0)
        self.assertAlmostEqual(one['meteo_et0_7d'],8.0)

    def test_meteo_features_and_missing_state(self):
        f=training.features('A',self.day,7,training.series_index(self.table),self.meta,['A','B'],{},meteo={'CUA_TIEU_OFFSHORE':{},'MY_THO':{}})
        self.assertEqual(f['meteo_missing'],1)
        for key in training.METEO_FEATURES[:-1]:
            self.assertEqual(f[key],0.0)

    def test_chronological_split_purges_the_boundary_and_excludes_old_transfer_targets(self):
        f=pd.DataFrame([dict(station_id=u,target_date=pd.Timestamp(t),origin=pd.Timestamp(o)) for u,t,o in [
            ('A','2025-03-31','2025-03-24'),('A','2025-04-02','2025-03-26'),
            ('A','2025-04-08','2025-04-01'),('A','2025-10-08','2025-10-01'),('SONDOC','2013-01-01','2012-12-25')]])
        tr,va,te=training.split_masks(f,'h07')
        self.assertEqual(list(tr),[True,False,False,False,False])
        self.assertEqual(list(va),[False,False,True,False,False])
        self.assertEqual(list(te),[False,False,False,True,False])

    def test_forecast_as_of_a_reference_date_ignores_later_observations(self):
        day='2026-01-23'
        note=dict(actual_lead_days=7,nature='trained direct',reference_dates=['2026-01-16'],training=None)
        with patch.object(trained_daily,'values',return_value=({'LONG_HAI':123.},note)):
            f=station_research.map_frame(day,'at_07h',basis='delivery',internal=True,reference_date='2026-01-16')
        row=next(r for r in f['daily_station_observations'] if r['station']=='LONG_HAI')
        self.assertEqual(row['ec_mS_m'],123.)
        self.assertEqual(row['value_basis'],'MODEL')
        self.assertEqual(f['counts']['observed_anchors'],0)
        self.assertTrue(f['comparisons'])


class ReferenceDateTests(unittest.TestCase):
    def test_window_is_exactly_seven_days_after_selected_reference(self):
        with patch.object(trained_daily,'today',return_value=date(2026,12,5)):
            result=station_research.map_dates('at_07h',basis='delivery',reference_date='2026-01-23')
        self.assertEqual(result['reference_date'],'2026-01-23')
        self.assertEqual(result['items'],[f'2026-01-{d}' for d in range(24,31)])
        self.assertEqual(result['default_date'],'2026-01-24')

    def test_invalid_reference_and_targets_are_rejected_before_inference(self):
        with patch.object(trained_daily,'today',return_value=date(2026,12,5)), patch.object(trained_daily,'_infer') as infer:
            for target,origin in [('2026-01-23','2026-01-23'),('2026-01-31','2026-01-23'),
                                  ('2026-12-07','2026-12-06'),('2026-03-01','2026-02-30')]:
                with self.assertRaises(station_research.WorkspaceError) as error:
                    trained_daily.reference_values(target,origin)
                self.assertEqual(error.exception.status_code,422)
            infer.assert_not_called()

    def test_historical_gap_inference_uses_evaluation_fit_and_preserves_observations(self):
        with patch.object(trained_daily,'today',return_value=date(2026,12,5)):
            before=station_research._daily_values(station_research.snapshot(),'at_07h').get('2026-01-30',{}).copy()
            values,info=trained_daily.reference_values('2026-01-30','2026-01-23')
            self.assertEqual(info['artifact_phase'],'evaluation')
            self.assertEqual(info['actual_lead_days'],7)
            self.assertEqual(info['reference_dates'],['2026-01-23'])
            self.assertEqual(info['status'],'HISTORICAL_SIMULATED_FORECAST')
            self.assertTrue(set(values)-set(before),'must estimate missing station-day cells')
            self.assertNotIn('TANCHAU',values,'monthly EC must not become a daily forecast label')
            self.assertNotIn('MYTHUAN',values)
            self.assertEqual(before,station_research._daily_values(station_research.snapshot(),'at_07h').get('2026-01-30',{}))

    def test_before_training_cutoff_is_explicit_posthoc_reconstruction(self):
        with patch.object(trained_daily,'today',return_value=date(2026,12,5)):
            values,info=trained_daily.reference_values('2025-03-10','2025-03-03')
            morning_vals,_=trained_daily.reference_values('2023-02-22','2023-02-15',kind='morning')
            empty_vals,empty_info=trained_daily.reference_values('2023-01-30','2023-01-23',kind='h07')
        self.assertTrue(values)
        self.assertTrue(morning_vals)
        self.assertEqual(info['artifact_phase'],'deployment')
        self.assertEqual(info['status'],'POSTHOC_RECONSTRUCTION')
        self.assertIn('dữ liệu về sau',info['nature'])
        if info.get('version')=='DIRECT_DAILY_V3':
            self.assertEqual(empty_vals,{})
            self.assertEqual(empty_info['status'],'POSTHOC_RECONSTRUCTION')

    def test_artifact_checksum_is_checked_before_deserializing(self):
        with patch.object(Path,'read_bytes',return_value=b'untrusted'):
            with self.assertRaises(ValueError):
                trained_daily._artifact('unused','model.joblib','incorrect')



class CohortTests(unittest.TestCase):
    def test_meteo_run_drops_rows_without_meteorology_instead_of_zero_filling(self):
        f=pd.DataFrame(dict(origin=pd.to_datetime(['2021-12-30','2022-01-10','2025-11-01']),meteo_missing=[1,0,0],y=[1.,2.,3.]))
        kept=training.restrict_cohort(f,True)
        self.assertEqual(kept.y.tolist(),[2.,3.])
        self.assertEqual(training.restrict_cohort(f,False).y.tolist(),[1.,2.,3.])
        self.assertEqual(training.restrict_cohort(f.drop(columns='meteo_missing'),False,'2022-01-08').y.tolist(),[2.,3.])


class PersistenceGateTests(unittest.TestCase):
    def _gate_from(self,rows):
        import gzip,hashlib,json,tempfile
        folder=tempfile.mkdtemp()
        header='station_id,origin,target_date,h,scenario,y,persistence,pred\n'
        raw=gzip.compress((header+''.join(f"{sid},2025-11-01,2025-11-02,{h},NATURAL,{y},{p},{m}\n" for sid,h,y,p,m in rows)).encode())
        Path(folder,'evaluation_h07_RF.csv.gz').write_bytes(raw)
        manifest=json.dumps(dict(files={'evaluation_h07_RF.csv.gz':hashlib.sha256(raw).hexdigest()}),sort_keys=True)
        return trained_daily._gate_table(folder,manifest,'h07','RF')

    def test_gate_reasons_follow_mae_and_missed_alerts(self):
        rows=[('GOOD',1,5.,4.,4.9)]*40 + [('WORSE',1,2.,2.,2.5)]*40 + [('MISS',1,5.,4.5,3.9)]*20 + [('MISS',1,1.,2.,1.)]*20 + [('FEW',1,2.,2.5,2.)]*5
        gate=self._gate_from(rows)
        self.assertEqual(gate[(1,'GOOD')]['reason'],'PASSED')
        self.assertEqual(gate[(1,'WORSE')]['reason'],'NOT_BETTER_THAN_PERSISTENCE')
        self.assertEqual(gate[(1,'MISS')]['reason'],'MORE_MISSED_ALERTS')
        self.assertEqual(gate[(1,'FEW')]['reason'],'TOO_FEW_TEST_PAIRS')

    def test_apply_gate_serves_persistence_unless_the_model_passed(self):
        gate={(1,'A'):dict(use_model=True,reason='PASSED',n=40,model_MAE=.1,persistence_MAE=.5,model_missed_4=0,persistence_missed_4=0),
              (1,'B'):dict(use_model=False,reason='NOT_BETTER_THAN_PERSISTENCE',n=40,model_MAE=.9,persistence_MAE=.5,model_missed_4=0,persistence_missed_4=0)}
        row=lambda sid,pers,meteo_missing=False:dict(station_id=sid,h=1,pred=3.2,persistence=pers,own_history_missing=pers is None,meteo_missing=meteo_missing)
        values,info=trained_daily._apply_gate([row('A',2.),row('B',2.),row('C',None),row('D',2.,True),row('E',None,True)],1,gate)
        self.assertAlmostEqual(values['A'],3.2/.0064)
        self.assertAlmostEqual(values['B'],2./.0064)
        self.assertAlmostEqual(values['C'],3.2/.0064)
        self.assertAlmostEqual(values['D'],2./.0064)
        self.assertNotIn('E',values)
        self.assertEqual(info['stations']['B']['source'],'PERSISTENCE')
        self.assertEqual(info['stations']['C']['reason'],'NO_RECENT_OWN_HISTORY')
        self.assertEqual(info['stations']['D']['reason'],'METEO_MISSING')
        self.assertEqual(info['omitted_stations'],['E'])


class ServingCacheAndWarehouseTests(unittest.TestCase):
    def setUp(self):
        self.data=trained_daily.bundle()
        if not self.data or not self.data['manifest'].get('settings',{}).get('meteo_features'):
            self.skipTest('no meteo bundle')

    def test_failed_live_fetch_is_reported_and_never_cached(self):
        meta=self.data['manifest']['settings']
        _,_,_,_,_,meteo=trained_daily._context(self.data['run'],self.data['manifest']['files']['input_targets.csv.gz'],meta['meteo_sha256'])
        origin=(date.fromisoformat(meteo['__meta__']['max_date'])+pd.Timedelta(days=1).to_pytimedelta()).isoformat()
        trained_daily._INFER_CACHE.clear()
        with patch.object(trained_daily,'_fetch_live_meteo_window',return_value=None):
            down=trained_daily._infer(self.data['run'],self.data['manifest_json'],origin,'h07','RF','deployment')
        self.assertEqual(down['meteo_source'],'MISSING')
        self.assertTrue(all(r['meteo_missing'] for r in down['rows']))
        self.assertEqual(len(trained_daily._INFER_CACHE),0)
        last=date.fromisoformat(meteo['__meta__']['max_date']).toordinal()
        overlay={code:{last+1:dict(days[last])} for code,days in meteo.items() if code!='__meta__' and last in days}
        with patch.object(trained_daily,'_fetch_live_meteo_window',return_value=overlay):
            up=trained_daily._infer(self.data['run'],self.data['manifest_json'],origin,'h07','RF','deployment')
        self.assertTrue(up['meteo_source'].startswith('LIVE:'))
        self.assertFalse(any(r['meteo_missing'] for r in up['rows']))
        self.assertEqual(len(trained_daily._INFER_CACHE),1)

    def test_serving_refuses_a_station_snapshot_other_than_the_trained_warehouse(self):
        fake=dict(manifest=dict(version='OTHER',files={'observations.csv.gz':'0'*64}),stations={})
        with patch.object(station_research,'snapshot',return_value=fake):
            with self.assertRaises(station_research.WorkspaceError) as error:
                trained_daily.bundle()
        self.assertEqual(error.exception.status_code,503)

    def test_v3_apply_gate_uses_spatial_propagation_and_excludes_unsnapped(self):
        from scripts.research import train_daily_delivery_v3 as v3
        from backend.domain.canal_interpolation import CanalGraph
        nodes = np.array([(106.7, 10.27), (106.6, 10.29), (106.5, 10.31), (106.4, 10.33), (106.3, 10.35)])
        edges = np.array([(0, 1), (1, 2), (2, 3), (3, 4)])
        sea = np.array([10.0, 20.0, 30.0, 40.0, 50.0])
        graph = CanalGraph(nodes, edges, np.array([10.0, 10.0, 10.0, 10.0]), sea)
        stations = {
            'A': {'location': {'lon': 106.7, 'lat': 10.27}},
            'B': {'location': {'lon': 106.6, 'lat': 10.29}},
            'C': {'location': {'lon': 106.5, 'lat': 10.31}},
            'INLAND': {'location': {'lon': 106.4, 'lat': 10.33}},
            'SONDOC': {'location': {'lon': 106.4, 'lat': 10.06}},
            'FAR': {'location': {'lon': 105.0, 'lat': 10.8}},
        }
        ctx = v3.build_spatial_context(stations, graph)
        gate = {
            (1, 'A'): dict(use_model=True, reason='PASSED', n=40, model_MAE=0.2, persistence_MAE=0.5, model_missed_4=0, persistence_missed_4=0),
            (1, 'B'): dict(use_model=False, reason='NOT_BETTER_THAN_PERSISTENCE', n=40, model_MAE=0.5, persistence_MAE=0.3, model_missed_4=0, persistence_missed_4=0),
            (1, 'C'): dict(use_model=True, reason='PASSED', n=40, model_MAE=0.1, persistence_MAE=0.3, model_missed_4=0, persistence_missed_4=0),
        }
        rows = [
            dict(station_id='A', h=1, pred=9.0, persistence=8.0, own_history_missing=False, meteo_missing=False),
            dict(station_id='B', h=1, pred=9.0, persistence=1.0, own_history_missing=False, meteo_missing=False),
            dict(station_id='C', h=1, pred=0.0, persistence=0.0, own_history_missing=False, meteo_missing=False),
            dict(station_id='INLAND', h=1, pred=0.0, persistence=None, own_history_missing=True, meteo_missing=False),
            dict(station_id='SONDOC', h=1, pred=2.0, persistence=None, own_history_missing=True, meteo_missing=False),
            dict(station_id='FAR', h=1, pred=2.0, persistence=None, own_history_missing=True, meteo_missing=False),
        ]
        vals, info = trained_daily._apply_gate(rows, 1, gate, v3_spatial_ctx=ctx)
        self.assertAlmostEqual(vals['A'] * 0.0064, 9.0, places=3)
        self.assertAlmostEqual(vals['B'] * 0.0064, 1.0, places=3)
        self.assertEqual(info['stations']['INLAND']['source'], 'SPATIAL')
        self.assertLessEqual(vals['INLAND'] * 0.0064, 0.2)
        self.assertNotIn('SONDOC', vals)
        self.assertNotIn('FAR', vals)
        self.assertEqual(info['omitted_stations'], ['FAR', 'SONDOC'])

    def test_today_map_frame_uses_yesterday_origin_and_deployment_phase(self):
        bundle = trained_daily.bundle()
        if not bundle or bundle['manifest'].get('version') != 'DIRECT_DAILY_V3':
            self.skipTest('DIRECT_DAILY_V3 not published')
        live_snap = station_research._with_live(station_research.base_snapshot())
        h07_days = sorted(station_research._daily_values(live_snap, 'at_07h'))
        latest_day = date.fromisoformat(h07_days[-1])
        next_day = latest_day + timedelta(days=1)
        with patch('backend.services.calendar_forecast.today', return_value=next_day), \
             patch.object(trained_daily, 'today', return_value=next_day), \
             patch.object(trained_daily, '_fetch_live_meteo_window', return_value=None):
            frame = station_research.map_frame(next_day.isoformat(), 'at_07h', basis='delivery', internal=True)
        fc = frame['forecast']
        self.assertEqual(fc['version'], 'DIRECT_DAILY_V3')
        self.assertEqual(fc['reference_date'], latest_day.isoformat())
        self.assertEqual(fc['actual_lead_days'], 1)
        self.assertEqual(fc['artifact_phase'], 'deployment')
        by_st = {r['station']: r for r in frame['daily_station_observations']}
        for inland in ('HOADINH', 'CONG_SO_1_ST', 'CAU_CHO_GAO', 'VAM_NGUYEN_TAN_THANH'):
            if inland in by_st and by_st[inland]['ec_mS_m'] is not None:
                self.assertLess(by_st[inland]['ec_mS_m'] * 0.0064, 0.5, inland)


class Peak2AugmentationTests(unittest.TestCase):
    def test_build_peak2_augmented_table_shifts_morning_prioritizes_native_and_enforces_cutoff(self):
        from scripts.research import train_daily_delivery_v3 as v3

        table = pd.DataFrame([
            dict(station_id='A', target_type='peak2', date='2025-02-12', value=2.0),
            dict(station_id='A', target_type='morning', date='2025-02-13', value=9.9),   # D-1=2025-02-12 overlaps native peak2 -> ignored
            dict(station_id='A', target_type='morning', date='2024-03-10', value=4.5),   # D-1=2024-03-09 -> added
            dict(station_id='A', target_type='morning', date='2025-07-02', value=7.7),   # D-1=2025-07-01 >= cutoff -> excluded
            dict(station_id='B', target_type='h07', date='2024-03-09', value=1.1),       # non-peak2/morning -> ignored
        ])
        two_h = pd.DataFrame([
            dict(station_id='A', target_type='peak2', date='2024-03-09', value=8.8),     # overlaps shifted morning -> ignored
            dict(station_id='A', target_type='peak2', date='2023-03-15', value=6.2),     # new from 2h -> added
            dict(station_id='A', target_type='peak2', date='2025-07-05', value=5.5),     # >= cutoff -> excluded
        ])
        merged, stats = v3.build_peak2_augmented_table(table, two_h, cutoff_date=pd.Timestamp('2025-07-01'))
        self.assertEqual(stats, dict(native_peak2_days=1, added_shifted_morning_days=1, added_2h_max_days=1, total_days=3))
        got = {(r.station_id, str(r.date.date())): r.value for r in merged.itertuples(index=False)}
        self.assertAlmostEqual(got[('A', '2025-02-12')], 2.0)
        self.assertAlmostEqual(got[('A', '2024-03-09')], 4.5)
        self.assertAlmostEqual(got[('A', '2023-03-15')], 6.2)
        self.assertNotIn(('A', '2025-07-01'), got)
        self.assertNotIn(('A', '2025-07-05'), got)

    def test_load_two_hourly_daily_max_filters_qa_and_low_sample_days(self):
        import tempfile
        from scripts.research import train_daily_delivery_v3 as v3

        with tempfile.TemporaryDirectory() as folder:
            csv_path = Path(folder) / 'cleaned_2h.csv'
            rows = (
                [dict(station_id='VAM_KENH', day='2023-03-01', man=float(i + 1), qa_flag='OK') for i in range(8)]
                + [dict(station_id='VAM_KENH', day='2023-03-01', man=99.0, qa_flag='SUSPECT_SPIKE')]
                + [dict(station_id='HOA_BINH', day='2023-03-02', man=5.0, qa_flag='OK') for _ in range(7)]
                + [dict(station_id='VAM_KENH', day='2021-03-01', man=12.0, qa_flag='OK') for _ in range(10)]
            )
            pd.DataFrame(rows).to_csv(csv_path, index=False)
            out = v3.load_two_hourly_daily_max(csv_path)
            self.assertEqual(len(out), 1)
            self.assertEqual(out.iloc[0]['station_id'], 'VAM_KENH')
            self.assertEqual(str(out.iloc[0]['date'].date()), '2023-03-01')
            self.assertAlmostEqual(out.iloc[0]['value'], 8.0)


if __name__=='__main__': unittest.main()
