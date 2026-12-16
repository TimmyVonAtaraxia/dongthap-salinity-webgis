import unittest
from unittest.mock import patch
import pandas as pd
from backend.domain.forecast_bracket import bracket
from backend.domain import publication
from backend.services import station_research as research
from scripts.research import evaluate_forecast_interpolation as experiment, train_daily_delivery as training


class TransferTests(unittest.TestCase):
    def test_held_station_values_cannot_enter_training_or_neighbour_features(self):
        origin=pd.Timestamp('2026-01-23')
        table=pd.DataFrame([dict(station_id=u,date=origin,value=v) for u,v in [('A',1.),('B',999.),('C',3.)]])
        meta={u:dict(chainage_km=x,river_system='R') for u,x in [('A',0.),('B',5.),('C',10.)]}
        first=experiment.heldout_inputs(table,'B')
        changed=table.copy(); changed.loc[changed.station_id=='B','value']=-9999.
        second=experiment.heldout_inputs(changed,'B')
        pd.testing.assert_frame_equal(first,second)
        self.assertNotIn('B',training.series_index(first))
        f=training.features('A',origin,7,training.series_index(first),meta,['A','C'],{})
        self.assertEqual(f['land_value'],3.)

    def test_bracket_requires_both_sides_and_known_same_path(self):
        meta={u:dict(chainage_km=x,river_system='R') for u,x in [('A',0.),('B',5.),('C',10.)]}
        pairs={frozenset(x) for x in [('A','B'),('B','C'),('A','C')]}
        self.assertEqual(bracket('B',{'A','C'},meta,pairs),(10.,'A','C',.5))
        self.assertIsNone(bracket('B',{'A'},meta,pairs))
        self.assertIsNone(bracket('B',{'A','C'},meta,pairs-{frozenset(('A','C'))}))
        meta['C']['chainage_km']=34.4
        self.assertIsNone(bracket('B',{'A','C'},meta,pairs))
        meta['B']['chainage_km']=40.
        self.assertIsNone(bracket('B',{'A','C'},meta,pairs))

    def test_public_readings_do_not_change_source_licence_or_unlock_unknown_sources(self):
        data=research.snapshot()
        row=next(r for r in data['by_unit']['LONG_HAI'] if r['source_dataset']=='tiengiang_dry_bulletins_20261129')
        self.assertTrue(publication.observation_is_public(row))
        self.assertNotEqual(row['rights_class'],'PUBLIC','owner display permission must not rewrite the recorded source licence')
        self.assertFalse(publication.observation_is_public(dict(rights_class='INTERNAL',source_dataset='DEFERRED_UNKNOWN')))

    def test_point_estimates_do_not_become_new_interpolation_anchors(self):
        f=research.map_frame('2026-01-23','at_07h',basis='delivery')
        derived=[r for r in f['daily_station_observations'] if r['value_basis']=='INTERPOLATED_FORECAST']
        self.assertTrue(derived)
        ids={r['station'] for r in derived}
        self.assertTrue(all(not r['is_anchor'] and r['ec_mS_m'] is not None for r in derived))
        anchors={a['station'] for route in f['routes'] for a in route['anchors']}
        self.assertFalse(ids&anchors)
        self.assertNotIn('MYTHUAN',{r['station'] for r in f['daily_station_observations']})
        self.assertIn('34,4',f['unavailable_station_reasons']['MYTHUAN'])
        with patch.object(publication,'PUBLIC_DAILY_MODEL_VALUES',False):
            hidden=research.map_frame('2026-01-23','at_07h',basis='delivery')
        self.assertTrue(all(r['ec_mS_m'] is None for r in hidden['daily_station_observations'] if r['value_basis']!='OBSERVED'),
                        'số đo công khai vẫn hiện; số mô hình và số suy ra phải ẩn')


if __name__=='__main__': unittest.main()
