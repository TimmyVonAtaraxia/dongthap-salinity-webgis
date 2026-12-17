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

    def test_sondoc_and_spatial_rows_are_excluded_from_dirichlet_pins(self):
        rows = [
            dict(row(106.6, 10.35, 156.25, 'OBSERVED'), station='LONG_HAI'),
            dict(row(106.4, 10.06, 312.5, 'MODEL'), station='SONDOC', gate_reason='PASSED'),
            dict(row(106.45, 10.35, 250.0, 'SPATIAL'), station='HOADINH', gate_reason='SPATIAL_PROPAGATION'),
            dict(row(106.46, 10.35, 400.0, 'MODEL'), station='CAU_CHO_GAO', gate_reason='NO_RECENT_OWN_HISTORY'),
        ]
        with mock.patch.object(station_research, 'map_frame', return_value={'daily_station_observations': rows}), \
             mock.patch.object(canal_salinity, 'estimate', side_effect=lambda readings: dict(used=list(readings))):
            result = canal_salinity.for_day('2026-12-16', internal=False)
        self.assertEqual(result['used'], [(106.6, 10.35, 1.0)])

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

    def test_render_raster_png_and_endpoints(self):
        from fastapi.testclient import TestClient
        from backend.main import app

        display = canal_salinity.geometry()
        fake_day = {
            'values_g_l': [0.5 if i % 3 == 0 else 2.2 if i % 3 == 1 else 5.0 for i in range(len(display['segments']))],
            'station_km': [1.0] * len(display['segments']),
            'stations': 8,
            'basis': 'OBSERVED',
            'measured_stations': 8,
        }
        with mock.patch.object(canal_salinity, 'for_day', return_value=fake_day):
            png_bytes, meta = canal_salinity.render_raster_png('2026-12-16', internal=False, mode='threshold')
            self.assertTrue(png_bytes.startswith(b'\x89PNG\r\n\x1a\n'))
            self.assertEqual(len(meta['bbox_4326']), 4)
            self.assertEqual(len(meta['bbox_3857']), 4)
            self.assertGreater(meta['rows'], 100)
            self.assertGreater(meta['columns'], 100)

            png_cont, _ = canal_salinity.render_raster_png('2026-12-16', internal=False, mode='continuous')
            self.assertTrue(png_cont.startswith(b'\x89PNG\r\n\x1a\n'))

            client = TestClient(app)
            resp_png = client.get('/api/v1/workspace/station-research/map/raster?date=2026-12-16')
            self.assertEqual(resp_png.status_code, 200)
            self.assertEqual(resp_png.headers['content-type'], 'image/png')
            self.assertIn('x-raster-bbox-3857', resp_png.headers)

            resp_meta = client.get('/api/v1/workspace/station-research/map/raster-meta?date=2026-12-16')
            self.assertEqual(resp_meta.status_code, 200)
            self.assertEqual(resp_meta.json()['basis'], 'OBSERVED')

            resp_bad = client.get('/api/v1/workspace/station-research/map/raster?date=2026-12-18&open_below_g_l=4&close_above_g_l=1')
            self.assertEqual(resp_bad.status_code, 422)


if __name__ == '__main__':
    unittest.main()
