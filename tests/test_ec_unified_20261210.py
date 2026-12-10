import csv
from collections import Counter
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
        self.assertEqual(actual['duplicate_rows'], 4273)
        # one operator peak printed with two values in consecutive reports; kept for review
        self.assertEqual(actual['conflicting_rows'], 1)
        with (OUT / 'conflicts.csv').open(encoding='utf-8', newline='') as stream:
            conflict = next(csv.DictReader(stream))
        self.assertEqual((conflict['unit'], conflict['day'], conflict['statistic']),
                         ('RACH_MUONG', '2025-08-15', 'tidal_peak_am'))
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
        # Tiền Giang PCTT names now take the snapshot station rule before resolution
        self.assertTrue([r for r in rows if r['record_origin'] == 'user_csv' and r['unit'] == 'XUAN_HOA'
                         and r['source_station_id'].startswith('Cống Xuân Hoà (xã Xuân Đông')])
        self.assertIn(('GIAO_HOA', 'XMAN_GIAO_HOA', 'UNIQUE_NAME'), moved)
        units = {r['unit'] for r in rows}
        # different places keep their own code; candidates without evidence are not merged
        self.assertTrue({'HUNG_MY', 'HUONGMY', 'SONG_DOC', 'SONDOC', 'AN_DINH_CONG_XUAN_HOA', 'NGA_BA_NUOC_TRONG'} <= units)
        self.assertFalse([r for r in rows if r['record_origin'] == 'base_snapshot' and r['source_unit'] != r['unit']])
        tan_an = {r['canonical_station'] for r in rows if r['unit'] == 'CAU_TAN_AN_THANH_PHO_TAN_AN'}
        self.assertEqual(tan_an, {'TAN_AN_CAU_TAN_AN_TP_TAN_AN_75KM'})

    def test_operator_gap_rows_keep_station_codes_and_clocks(self):
        with (OUT / 'ec_unified.csv').open(encoding='utf-8', newline='') as stream:
            rows = [r for r in csv.DictReader(stream) if r['source_dataset'].startswith('tiengiang_gap_')]
        self.assertGreater(len(rows), 10000)
        self.assertEqual({r['statistic'] for r in rows},
                         {'tidal_peak_am', 'tidal_peak_pm', 'fixed_time_07h', 'max_to_morning'})
        self.assertTrue(all(r['observation_time_local'] == '07:00' for r in rows if r['statistic'] == 'fixed_time_07h'))
        self.assertTrue(all(r['salinity_g_L'] and not r['ec_mS_m'] for r in rows))
        renamed = {(r['source_unit'], r['unit']) for r in rows if r['station_mapping'] == 'ALIAS_TABLE'}
        self.assertIn(('CONG_VIEN_THU_KHOA_HUAN_PHUONG_MY_THO_CACH_CUA_SONG_46KM',
                       'CONG_VIEN_THU_KHOA_HUAN_PHUONG_1_THANH_PHO_MY_THO'), renamed)
        units = {r['unit'] for r in rows}
        self.assertIn('CONG_GIA_THUAN_XA_GIA_THUAN_HUYEN_GO_CONG_DONG', units)  # candidate, not merged
        self.assertTrue({r['day'][:4] for r in rows} >= {'2022', '2023', '2025', '2026'})

    def test_audit_fixes_10_12(self):
        with (OUT / 'ec_unified.csv').open(encoding='utf-8', newline='') as stream:
            rows = list(csv.DictReader(stream))
        # Nguyễn Tấn Thành canal mouth is not the Vàm Kênh estuary gate
        self.assertFalse([r for r in rows if r['unit'] == 'VAM_KENH' and 'Tấn Thành' in r['station_name_vi']])
        self.assertTrue([r for r in rows if r['unit'] == 'VAM_NGUYEN_TAN_THANH' and 'Tấn Thành' in r['station_name_vi']])
        self.assertFalse([r for r in rows if ' ' in r['station_name_vi']])
        # one Cống số 1: notice code kept, analysis key shared with the bulletin code
        self.assertEqual({r['canonical_station'] for r in rows if r['unit'] == 'CONG_SO_1_XA_BINH_PHUC_NHUT_HUYEN_CHO_GAO'},
                         {'CONG_SO_1_ST'})
        # Tiền Giang PCTT transcriptions use the snapshot station rule, not one-off codes
        units = {r['unit'] for r in rows}
        self.assertNotIn('CAU_CHO_GAO_THI_TRAN_CHO_GAO_HUYEN_CHO_GAO', units)
        flags = Counter(f for r in rows for f in r['review_flag'].split(';') if f)
        self.assertEqual(flags['REPEATS_NEXT_DAY_AM'], 227)
        self.assertEqual(flags['PM_CLOCK_AFTER_MIDNIGHT'] + flags['AM_CLOCK_AFTER_NOON'], 1336)
        self.assertEqual(flags['SALINITY_ABOVE_SEAWATER'], 4)
        # flags never change a value
        self.assertEqual(len(rows), 47238)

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
