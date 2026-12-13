import unittest
from datetime import datetime
from unittest import mock

from backend.services import map_drawer as m


def reference(source):
    def call(day, reference_date, kind, family):
        return {'S': 1562.5}, dict(gate=dict(stations={'S': dict(source=source)}))
    return call


class DrawerTests(unittest.TestCase):
    def setUp(self):
        records = [dict(station_id='S', family='RF', target_type='h07', origin='2026-12-11')]
        for name, value in (('station_page._station', {}), ('trained_daily.bundle', dict(future=dict(records=records))),
                            ('trained_daily.forecast_window', (None, ['2026-12-12', '2026-12-13']))):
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


if __name__ == '__main__':
    unittest.main()
