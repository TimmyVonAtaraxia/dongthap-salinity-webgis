"""The canal estimate uses only station values the caller may already see."""
import unittest
from unittest import mock

from backend.services import canal_salinity, station_research


def row(lon, lat, ec, source):
    return dict(coordinate=[lon, lat], ec_mS_m=ec, value_source=source)


class CanalSalinityTests(unittest.TestCase):
    def test_hidden_and_derived_station_values_are_not_used(self):
        rows = [row(106.6, 10.35, 156.25, 'OBSERVED'), row(106.61, 10.35, None, 'OBSERVED'),
                row(106.62, 10.35, 500.0, None), row(106.63, 10.35, 312.5, 'MODEL')]
        with mock.patch.object(station_research, 'map_frame', return_value={'daily_station_observations': rows}) as frame, \
             mock.patch.object(canal_salinity, 'estimate', side_effect=lambda readings: dict(used=list(readings))) as estimate:
            result = canal_salinity.for_day('2026-12-16', internal=False)
        self.assertEqual([round(v, 2) for _, _, v in result['used']], [1.0, 2.0])
        self.assertEqual(frame.call_args.kwargs['internal'], False)
        self.assertEqual(result['basis'], 'MIXED')
        estimate.assert_called_once()

    def test_station_without_a_frame_coordinate_is_placed_from_the_catalogue(self):
        rows = [dict(row(0, 0, 156.25, 'OBSERVED'), station='A', coordinate=None)]
        catalogue = {'stations': {'A': {'location': {'lon': 106.5, 'lat': 10.4}}}}
        with mock.patch.object(station_research, 'map_frame', return_value={'daily_station_observations': rows}), \
             mock.patch.object(station_research, 'snapshot', return_value=catalogue), \
             mock.patch.object(canal_salinity, 'estimate', side_effect=lambda readings: dict(used=list(readings))):
            result = canal_salinity.for_day('2026-12-16', internal=False)
        self.assertEqual(result['used'], [(106.5, 10.4, 1.0)])

    def test_fewer_than_four_stations_colours_nothing(self):
        result = canal_salinity.estimate([(106.6, 10.35, 1.0), (106.7, 10.3, 2.0)])
        self.assertEqual(set(result['values_g_l']), {None})
        self.assertEqual(len(result['values_g_l']), len(canal_salinity.geometry()['segments']))


if __name__ == '__main__':
    unittest.main()
