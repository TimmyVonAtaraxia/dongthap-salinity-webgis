import unittest
from datetime import date, datetime, timedelta
from unittest import mock

from backend.services import gate_screening_context
from backend.services import map_drawer as m


def reference(source):
    def call(day, reference_date, kind, family):
        return {'S': 1562.5}, dict(gate=dict(stations={'S': dict(source=source)}))
    return call


class DrawerTests(unittest.TestCase):
    def setUp(self):
        records = [dict(station_id='S', family='RF', target_type='h07', origin='2026-12-11')]
        for name, value in (('station_page._station', {}), ('trained_daily.bundle', dict(future=dict(records=records))),
                            ('trained_daily.forecast_window', (None, ['2026-12-12', '2026-12-13'])),
                            ('trained_daily.today', date(2026, 12, 11))):
            patch = mock.patch(f'backend.services.map_drawer.{name}', return_value=value)
            patch.start()
            self.addCleanup(patch.stop)

    def run_forecast(self, source, internal, public):
        with mock.patch.object(m.trained_daily, 'reference_values', reference(source)), \
                mock.patch.object(m, '_public_values', return_value=public):
            return m.forecast7('S', internal)

    def test_persistence_days_are_marked(self):
        result = self.run_forecast('PERSISTENCE', True, [])
        self.assertEqual([(d['value'], d['source']) for d in result['days']], [(10.0, 'PERSISTENCE')] * 2)

    def test_guest_never_sees_a_held_reading_through_persistence(self):
        result = self.run_forecast('PERSISTENCE', False, [('2026-12-10', 7.0)])
        self.assertEqual(result['days'], [])

    def test_guest_sees_persistence_of_a_public_reading(self):
        result = self.run_forecast('PERSISTENCE', False, [('2026-12-11', 10.0)])
        self.assertEqual(result['days'][0]['value'], 10.0)

    def test_station_series_shows_the_map_values_on_forecast_days(self):
        raw = {'2026-12-11': (9.0, 'HINDCAST'), '2026-12-12': (8.2, 'RAW'), '2026-12-13': (8.1, 'RAW')}
        with mock.patch.object(m.station_page, '_rf_model_daily_map', return_value=dict(raw)), \
                mock.patch.object(m.trained_daily, 'reference_values', reference('PERSISTENCE')):
            series = m.station_page._rf_daily_map('S', 'at_07h', True)
        self.assertEqual(series['2026-12-11'], (9.0, 'HINDCAST'))
        self.assertEqual(series['2026-12-12'], (10.0, m.station_page.HELD_FORECAST_TAG))

    def test_station_series_drops_a_day_the_guest_may_not_see(self):
        with mock.patch.object(m.station_page, '_rf_model_daily_map', return_value={'2026-12-12': (8.2, 'RAW')}), \
                mock.patch.object(m.trained_daily, 'reference_values', reference('PERSISTENCE')), \
                mock.patch.object(m, '_public_values', return_value=[]):
            self.assertEqual(m.station_page._rf_daily_map('S', 'at_07h', False), {})

    def test_guest_gets_daily_tide_only(self):
        hours = {'2026-12-14': [(f'2026-12-14T{h:02d}:00', float(h * 10)) for h in range(24)]}
        with mock.patch.object(m.station_page, '_fes_days', return_value=hours):
            moment = datetime(2026, 12, 14, 5, 30, tzinfo=m.VN)
            guest, staff = m.tide_mouths(False, moment), m.tide_mouths(True, moment)
        self.assertNotIn('value_m', guest['points'][0])
        self.assertEqual(guest['points'][0]['max_m'], 2.3)
        self.assertEqual((staff['points'][0]['value_m'], staff['points'][0]['rising']), (0.5, True))


class RollingOriginTests(unittest.TestCase):
    def setUp(self):
        gate_screening_context.clear_cache()
        self.addCleanup(gate_screening_context.clear_cache)
        records = [dict(station_id='S', family='RF', target_type='h07', origin='2026-12-11')]
        for name, value in (
            ('station_page._station', {}),
            ('trained_daily.bundle', dict(future=dict(records=records), manifest=dict(version='test-v1'))),
        ):
            patch = mock.patch(f'backend.services.map_drawer.{name}', return_value=value)
            patch.start()
            self.addCleanup(patch.stop)

    @staticmethod
    def _window(ref):
        d = date.fromisoformat(ref)
        return d, [(d + timedelta(days=i)).isoformat() for i in range(1, 8)]

    def test_forecast7_rolls_origin_to_today_when_live_meteo_available(self):
        def fake_ref(day, origin, kind, family):
            return {'S': 312.5}, {
                'meteo_source': 'LIVE',
                'meteo_missing_stations': [],
                'gate': {'stations': {'S': {'source': 'MODEL', 'reason': 'NO_RECENT_OWN_HISTORY'}}},
            }

        with mock.patch.object(m.trained_daily, 'today', return_value=date(2026, 12, 15)), \
                mock.patch.object(m.trained_daily, 'forecast_window', side_effect=self._window), \
                mock.patch.object(m.trained_daily, 'reference_values', side_effect=fake_ref):
            res = m.forecast7('S', True)

        self.assertEqual(res['origin'], '2026-12-15')
        self.assertEqual([d['date'] for d in res['days']], [f'2026-12-{d}' for d in range(16, 23)])
        self.assertEqual(res['days'][0], {'date': '2026-12-16', 'value': 2.0, 'source': 'MODEL'})

    def test_forecast7_falls_back_to_stored_origin_on_day1_when_meteo_missing(self):
        calls = []

        def fake_ref(day, origin, kind, family):
            calls.append((day, origin))
            if origin == '2026-12-15':
                return {}, {
                    'meteo_source': 'MISSING',
                    'meteo_missing_stations': ['S'],
                    'gate': {'stations': {'S': {'source': None, 'reason': 'METEO_MISSING_NO_BASELINE'}}},
                }
            return {'S': 156.25}, {
                'meteo_source': 'ARCHIVE',
                'meteo_missing_stations': [],
                'gate': {'stations': {'S': {'source': 'MODEL', 'reason': 'PASSED'}}},
            }

        with mock.patch.object(m.trained_daily, 'today', return_value=date(2026, 12, 15)), \
                mock.patch.object(m.trained_daily, 'forecast_window', side_effect=self._window), \
                mock.patch.object(m.trained_daily, 'reference_values', side_effect=fake_ref):
            res = m.forecast7('S', True)

        self.assertEqual(res['origin'], '2026-12-11')
        self.assertEqual([d['date'] for d in res['days']], [f'2026-12-{d}' for d in range(12, 19)])
        self.assertEqual(sum(1 for _, origin in calls if origin == '2026-12-15'), 1)

    def test_forecast7_falls_back_when_station_in_meteo_missing_stations(self):
        def fake_ref(day, origin, kind, family):
            if origin == '2026-12-15':
                return {'S': 156.25}, {
                    'meteo_source': 'LIVE',
                    'meteo_missing_stations': ['S'],
                    'gate': {'stations': {'S': {'source': 'PERSISTENCE', 'reason': 'METEO_MISSING'}}},
                }
            return {'S': 156.25}, {
                'meteo_source': 'ARCHIVE',
                'meteo_missing_stations': [],
                'gate': {'stations': {'S': {'source': 'MODEL', 'reason': 'PASSED'}}},
            }

        with mock.patch.object(m.trained_daily, 'today', return_value=date(2026, 12, 15)), \
                mock.patch.object(m.trained_daily, 'forecast_window', side_effect=self._window), \
                mock.patch.object(m.trained_daily, 'reference_values', side_effect=fake_ref):
            res = m.forecast7('S', True)

        self.assertEqual(res['origin'], '2026-12-11')

    def test_guest_withholding_on_live_today_does_not_fall_back_to_stored_origin(self):
        origins_called = []

        def fake_ref(day, origin, kind, family):
            origins_called.append(origin)
            return {'S': 1562.5}, {
                'meteo_source': 'LIVE',
                'meteo_missing_stations': [],
                'gate': {'stations': {'S': {'source': 'PERSISTENCE', 'reason': 'BELOW_THRESHOLD'}}},
            }

        with mock.patch.object(m.trained_daily, 'today', return_value=date(2026, 12, 15)), \
                mock.patch.object(m.trained_daily, 'forecast_window', side_effect=self._window), \
                mock.patch.object(m.trained_daily, 'reference_values', side_effect=fake_ref), \
                mock.patch.object(m, '_public_values', return_value=[]):
            res = m.forecast7('S', False)

        self.assertEqual(res['days'], [])
        self.assertEqual(set(origins_called), {'2026-12-15'})

    def test_station_series_strips_stale_future_json_rows_when_rolled(self):
        raw = {
            '2026-12-11': (9.0, 'DIRECT_DAILY_V2_RF'),
            '2026-12-12': (8.2, 'DIRECT_DAILY_V2_RF_D+1'),
            '2026-12-15': (7.5, 'DIRECT_DAILY_V2_RF_D+4'),
        }

        def fake_ref(day, origin, kind, family):
            if origin == '2026-12-11':
                return {'S': 156.25}, {
                    'meteo_source': 'ARCHIVE',
                    'meteo_missing_stations': [],
                    'gate': {'stations': {'S': {'source': 'MODEL', 'reason': 'PASSED'}}},
                }
            return {'S': 312.5}, {
                'meteo_source': 'LIVE',
                'meteo_missing_stations': [],
                'gate': {'stations': {'S': {'source': 'MODEL', 'reason': 'NO_RECENT_OWN_HISTORY'}}},
            }

        with mock.patch.object(m.station_page, '_rf_model_daily_map', return_value=dict(raw)), \
                mock.patch.object(m.trained_daily, 'today', return_value=date(2026, 12, 15)), \
                mock.patch.object(m.trained_daily, 'forecast_window', side_effect=self._window), \
                mock.patch.object(m.trained_daily, 'reference_values', side_effect=fake_ref):
            series = m.station_page._rf_daily_map('S', 'at_07h', True)

        self.assertEqual(series['2026-12-11'], (9.0, 'DIRECT_DAILY_V2_RF'))
        self.assertEqual(series['2026-12-12'], (1.0, 'DIRECT_DAILY_V2_RF_ARCHIVE'))
        self.assertEqual(series['2026-12-15'], (1.0, 'DIRECT_DAILY_V2_RF_ARCHIVE'))
        self.assertEqual(series['2026-12-16'], (2.0, 'DIRECT_DAILY_V2_RF_D+1'))
        self.assertEqual(series['2026-12-22'], (2.0, 'DIRECT_DAILY_V2_RF_D+7'))

        def fake_ref_guest_withheld(day, origin, kind, family):
            if origin == '2026-12-11':
                return {'S': 1562.5}, {
                    'meteo_source': 'ARCHIVE',
                    'meteo_missing_stations': [],
                    'gate': {'stations': {'S': {'source': 'PERSISTENCE', 'reason': 'BELOW_THRESHOLD'}}},
                }
            return {'S': 312.5}, {
                'meteo_source': 'LIVE',
                'meteo_missing_stations': [],
                'gate': {'stations': {'S': {'source': 'MODEL', 'reason': 'NO_RECENT_OWN_HISTORY'}}},
            }

        with mock.patch.object(m.station_page, '_rf_model_daily_map', return_value=dict(raw)), \
                mock.patch.object(m.trained_daily, 'today', return_value=date(2026, 12, 15)), \
                mock.patch.object(m.trained_daily, 'forecast_window', side_effect=self._window), \
                mock.patch.object(m.trained_daily, 'reference_values', side_effect=fake_ref_guest_withheld), \
                mock.patch.object(m, '_public_values', return_value=[]):
            guest_series = m.station_page._rf_daily_map('S', 'at_07h', False)

        self.assertNotIn('2026-12-12', guest_series)
        self.assertNotIn('2026-12-15', guest_series)
        self.assertEqual(guest_series['2026-12-16'], (2.0, 'DIRECT_DAILY_V2_RF_D+1'))

    def test_gate_screening_context_cache_rolls_when_today_advances(self):
        def fake_forecast7(station_id, internal=False):
            today_str = m.trained_daily.today().isoformat()
            return {
                'station_id': station_id,
                'kind': 'h07',
                'origin': today_str,
                'days': [{'date': '2026-12-16', 'value': 1.5, 'source': 'MODEL'}],
            }

        with mock.patch.object(gate_screening_context.map_drawer, 'forecast7', side_effect=fake_forecast7), \
                mock.patch.object(gate_screening_context.trained_daily, 'today', return_value=date(2026, 12, 15)):
            s1 = gate_screening_context._station_forecast_summary('test-v1', '2026-12-15', False, 'S')

        with mock.patch.object(gate_screening_context.map_drawer, 'forecast7', side_effect=fake_forecast7), \
                mock.patch.object(gate_screening_context.trained_daily, 'today', return_value=date(2026, 12, 16)):
            s2 = gate_screening_context._station_forecast_summary('test-v1', '2026-12-16', False, 'S')

        self.assertEqual(s1['originDate'], '2026-12-15')
        self.assertEqual(s2['originDate'], '2026-12-16')


if __name__ == '__main__':
    unittest.main()
