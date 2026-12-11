import importlib.util
from pathlib import Path
import unittest
from datetime import date
from unittest.mock import patch

import pandas as pd
from backend.services import station_research, trained_daily

spec=importlib.util.spec_from_file_location('new_daily_training',Path(__file__).resolve().parents[1]/'scripts/research/train_daily_delivery.py')
training=importlib.util.module_from_spec(spec);spec.loader.exec_module(training)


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

    def test_delivery_map_uses_prediction_even_when_observation_exists(self):
        day='2026-01-23'
        note=dict(actual_lead_days=7,nature='trained direct',reference_dates=['2026-01-16'],training=None)
        with patch.object(trained_daily,'values',return_value=({'LONG_HAI':123.},note)):
            f=station_research.map_frame(day,'at_07h',basis='delivery',internal=True)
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
            values,info=trained_daily.reference_values('2023-01-30','2023-01-23')
        self.assertTrue(values)
        self.assertEqual(info['artifact_phase'],'deployment')
        self.assertEqual(info['status'],'POSTHOC_RECONSTRUCTION')
        self.assertIn('dữ liệu về sau',info['nature'])

    def test_artifact_checksum_is_checked_before_deserializing(self):
        with patch.object(Path,'read_bytes',return_value=b'untrusted'):
            with self.assertRaises(ValueError):
                trained_daily._artifact('unused','model.joblib','incorrect')


if __name__=='__main__': unittest.main()
