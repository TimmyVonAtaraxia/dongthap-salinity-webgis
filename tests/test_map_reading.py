import unittest
from backend.services import station_research as research


class ExactObservationTests(unittest.TestCase):
    def test_public_gfz_07h_conversion_does_not_substitute_another_hour(self):
        row = dict(source_dataset='gfz_4_4_2024_004', statistic='instantaneous_2hourly',
                   observation_time_local='07:00:00', value_native='1.5', unit_native='g/L')
        self.assertEqual(research._row_ec(row, 'at_07h'), (234.375, 'fixed_time_07h'))
        self.assertEqual(research._row_ec(dict(row, observation_time_local='05:00:00'), 'at_07h'), (None, 'instantaneous_2hourly'))
        self.assertEqual(research._row_ec(row, 'tidal_peak_am'), (None, 'instantaneous_2hourly'))

    def test_public_and_restricted_cases_keep_source_and_same_date(self):
        public = research.map_frame('1996-02-01', 'at_07h', basis='observed')
        row = next(r for r in public['daily_station_observations'] if r['station'] == 'SONDOC')
        self.assertEqual(row['ec_mS_m'], 234.375)
        self.assertTrue(row['converted_from_g_l'])
        self.assertEqual(row['observation_time_local'], '07:00')
        self.assertIn('gfz_4_4_2024_004', row['source_ids'])
        private = research.map_frame('2026-01-23', 'at_07h', basis='observed')
        row = next(r for r in private['daily_station_observations'] if r['station'] == 'LONG_HAI')
        self.assertFalse(row['value_withheld'])
        self.assertIsNotNone(row['ec_mS_m'])
        self.assertEqual(row['observation_date'], '2026-01-23')
        self.assertTrue(row['source_ids'])
        period = research.map_frame('2021-02-10', 'period_max', basis='observed')
        row = next(r for r in period['daily_station_observations'] if r['station'] == 'AN_DINH')
        self.assertTrue(row['converted_from_g_l'], 'salinity in the unified input must never be called a direct EC measurement')


if __name__ == '__main__':
    unittest.main()
