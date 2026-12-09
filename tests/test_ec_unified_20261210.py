import csv
import json
import unittest
from pathlib import Path

from scripts.processing.build_ec_unified_20261210 import OUT, build, identity, normalized
from scripts.training.evaluate_app_salinity_20261210 import feature_frame, groups, VAL_START, TEST_START
from backend.services import station_research


class NativeWarehouseTests(unittest.TestCase):
    def test_native_salinity_never_becomes_measured_ec(self):
        row = normalized(dict(unit='APP_MYTHO', day='2026-03-01', observation_date='2026-03-01',
                              statistic='app_daily_max', parameter='salinity', parameter_family='SALINITY_APP_REPORTED',
                              value_native='5.1', unit_native='g/L', source_dataset='app'), 'test')
        self.assertEqual(row['salinity_g_L'], 5.1)
        self.assertEqual(row['ec_mS_m'], '')
        self.assertEqual(row['ec_kind'], 'CONVERTED_FROM_SALINITY')
        other = dict(row, statistic='app_instant', observation_time_local='07:15')
        self.assertNotEqual(identity(row), identity(other))

    def test_rebuild_is_byte_stable_and_no_single_sample_daily_max(self):
        expected = json.loads((OUT / 'manifest.json').read_text(encoding='utf-8'))
        actual = build(OUT)
        self.assertEqual(expected['files'], actual['files'])
        self.assertEqual(actual['duplicate_rows'], 184)
        self.assertEqual(actual['conflicting_rows'], 0)
        with (OUT / 'ec_unified.csv').open(encoding='utf-8', newline='') as stream:
            rows = list(csv.DictReader(stream))
        self.assertTrue(any(r['unit'] == 'APP_MYTHO' and r['statistic'] == 'app_daily_max' for r in rows))
        for row in rows:
            if row['statistic'] == 'sampled_daily_max':
                self.assertGreaterEqual(int(row['sample_count']), 2)
                self.assertEqual(row['ec_mS_m'], '')
        self.assertTrue(any(len(json.loads(r['source_references'])) > 1 for r in rows))

    def test_station_codes_are_normalised_only_with_evidence(self):
        with (OUT / 'ec_unified.csv').open(encoding='utf-8', newline='') as stream:
            rows = list(csv.DictReader(stream))
        moved = {(r['source_unit'], r['unit'], r['station_mapping']) for r in rows if r['source_unit'] != r['unit']}
        self.assertIn(('SON_DOC', 'SONDOC', 'CATALOG_SOURCE_CODE'), moved)
        self.assertIn(('CONG_XUAN_HOA_XA_XUAN_DONG_HUYEN_CHO_GAO', 'XUAN_HOA', 'ALIAS_TABLE'), moved)
        self.assertIn(('GIAO_HOA', 'XMAN_GIAO_HOA', 'UNIQUE_NAME'), moved)
        units = {r['unit'] for r in rows}
        # different places keep their own code; candidates without evidence are not merged
        self.assertTrue({'HUNG_MY', 'HUONGMY', 'SONG_DOC', 'SONDOC', 'AN_DINH_CONG_XUAN_HOA', 'NGA_BA_NUOC_TRONG'} <= units)
        self.assertFalse([r for r in rows if r['record_origin'] == 'base_snapshot' and r['source_unit'] != r['unit']])
        tan_an = {r['canonical_station'] for r in rows if r['unit'] == 'CAU_TAN_AN_THANH_PHO_TAN_AN'}
        self.assertEqual(tan_an, {'TAN_AN_CAU_TAN_AN_TP_TAN_AN_75KM'})

    def test_internal_history_and_rights(self):
        rows = station_research.history('APP_MYTHO', True, statistic='app_daily_max', limit=2)
        self.assertGreater(rows['total'], 0)
        self.assertEqual(rows['items'][0]['ec_kind'], 'CONVERTED_FROM_SALINITY')
        public = station_research.history('APP_MYTHO', False, statistic='app_daily_max', limit=2)
        self.assertEqual(public['items'], [])
        self.assertGreater(public['withheld_rows'], 0)
        with self.assertRaises(Exception):
            station_research.app_evaluation('APP_MYTHO', False)
        evaluation = station_research.app_evaluation('APP_MYTHO', True)
        self.assertTrue(evaluation['predictions'])
        self.assertEqual(evaluation['evaluation_scope'], 'OUT_OF_TRAINING_TEST')

    def test_training_pairs_use_calendar_targets_and_disjoint_splits(self):
        frame = feature_frame()
        self.assertTrue((frame.target_date - frame.issue).dt.days.eq(frame.h).all())
        self.assertFalse(frame.duplicated(['station', 'issue', 'h']).any())
        self.assertTrue((frame[frame.target_date.lt(VAL_START)].issue < frame[frame.target_date.lt(VAL_START)].target_date).all())
        self.assertTrue((frame[frame.target_date.ge(TEST_START)].target_date >= TEST_START).all())
        self.assertIn('wind_prev', groups(frame)['history_season_weather'])
        self.assertNotIn('wind_prev', groups(frame)['history'])


if __name__ == '__main__':
    unittest.main()
