"""Max anchor spacing (20 km Research Mode limit) and the approved station_location_v4 file in the strict daily layer."""
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.domain import daily_anchors as da
from backend.services import spatial_simulation as simulation

ROOT = Path(__file__).resolve().parents[1]
V4 = ROOT / 'data/archive/metadata/station_location_v4_20261201/station_location_v4.csv'
DAY = '2026-01-15'  # VK, LH, VG, HD, TMC have both tidal peaks (HD is REJECTED)


def anchors(*pairs):
    return [dict(station=s, chainage_km=x, ec_mS_m=v) for s, x, v in pairs]


class SpacingLimitTests(unittest.TestCase):
    def test_pair_wider_than_limit_has_no_value_but_reports_pair(self):
        a = anchors(('VAM_KENH', 1.85, 1800.0), ('TAN_MY_CHANH', 42.89, 300.0))
        out = da.evaluate_on_route(20.0, a, 'LINEAR', max_spacing_km=20.0)
        self.assertIsNone(out['ec_mS_m'])
        self.assertEqual(out['status'], 'INSUFFICIENT_SPATIAL_SUPPORT')
        self.assertEqual((out['left']['station'], out['right']['station']), ('VAM_KENH', 'TAN_MY_CHANH'))
        self.assertAlmostEqual(out['anchor_spacing_km'], 41.04)
        self.assertEqual(da.evaluate_on_route(20.0, a, 'LINEAR')['status'], 'INTERPOLATED')  # no limit given

    def test_pair_within_limit_is_interpolated(self):
        a = anchors(('LONG_HAI', 12.19, 1000.0), ('VAM_GIONG', 24.47, 500.0))
        out = da.evaluate_on_route(18.33, a, 'LINEAR', max_spacing_km=20.0)
        self.assertEqual(out['status'], 'INTERPOLATED')
        self.assertAlmostEqual(out['ec_mS_m'], 750.0, places=6)

    def test_gate_estimate_respects_limit(self):
        a = {'CUA_TIEU': anchors(('VAM_KENH', 1.85, 1800.0), ('TAN_MY_CHANH', 42.89, 300.0))}
        link = dict(link_status='VERIFIED', measured_side='RIVER', route_id='CUA_TIEU', route_chainage_km='20')
        out = da.gate_daily_estimate(link, a, 'LINEAR', max_spacing_km=20.0)
        self.assertIsNone(out['ec_mS_m'])
        self.assertEqual(out['reason'], 'INSUFFICIENT_SPATIAL_SUPPORT')


class ApprovedV4FileTests(unittest.TestCase):
    def setUp(self):
        env = dict(os.environ, WEBGIS_RESEARCH_MODE='snapshot', WEBGIS_STATION_LOCATION_FILE=str(V4))
        for key in ('WEBGIS_RESEARCH_FILE', 'WEBGIS_DAILY_INTERPOLATION_METHOD', 'WEBGIS_GATE_RIVER_LINK_FILE'):
            env.pop(key, None)
        p = patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)
        simulation.clear_daily_caches()
        self.addCleanup(simulation.clear_daily_caches)

    def test_default_config_points_to_v4_and_20_km(self):
        config = simulation.strict_config()
        self.assertTrue(config['station_location_file'].endswith('station_location_v4.csv'))
        self.assertEqual(config['max_anchor_spacing_km'], 20.0)

    def test_strict_has_no_anchor_with_real_metadata(self):
        frame = simulation.simulation_daily_frame(DAY, 120.0, 150.0, 'daily_max_2peaks', 'STRICT')
        self.assertEqual(frame['n_anchors'], 0)
        self.assertTrue(all(s['properties']['ec_mS_m'] is None for s in frame['strict_segments']))

    def test_research_anchors_are_the_four_approved_stations(self):
        frame = simulation.simulation_daily_frame(DAY, 120.0, 150.0, 'daily_max_2peaks', 'RESEARCH')
        route = next(r for r in frame['routes'] if r['route_id'] == 'CUA_TIEU')
        self.assertEqual([a['station'] for a in route['anchors']], ['VAM_KENH', 'LONG_HAI', 'VAM_GIONG', 'TAN_MY_CHANH'])
        self.assertTrue(all(s <= 20.0 for s in route['anchor_spacing_km']))
        stations = {a['station'] for r in frame['routes'] for a in r['anchors']}
        self.assertFalse(stations & {'HOA_DINH', 'XUAN_HOA', 'CAU_TRUONG_CHINH_TRI', 'TRA_VINH', 'RACH_MUONG'})
        self.assertEqual(frame['max_anchor_spacing_km'], 20.0)
        self.assertEqual(frame['assumptions']['max_anchor_spacing_km'], 20.0)
        coloured = [s for s in frame['strict_segments'] if s['properties']['ec_mS_m'] is not None]
        self.assertTrue(coloured)
        for s in coloured:
            p = s['properties']
            self.assertLessEqual(p['anchor_spacing_km'], 20.0)
            self.assertEqual(p['interpolation_method'], 'LINEAR')
            self.assertIn(p['left_anchor']['station'], {'VAM_KENH', 'LONG_HAI', 'VAM_GIONG', 'TAN_MY_CHANH'})

    def test_two_far_anchors_leave_the_gap_unsupported(self):
        frame = simulation.simulation_daily_frame(DAY, 120.0, 150.0, 'daily_max_2peaks', 'RESEARCH')
        # Remove the middle anchors: VK and TMC alone are 41 km apart, above the 20 km limit.
        network = simulation._network(simulation.strict_config())
        by_route = {'CUA_TIEU': [a for r in frame['routes'] if r['route_id'] == 'CUA_TIEU'
                                 for a in r['anchors'] if a['station'] in ('VAM_KENH', 'TAN_MY_CHANH')]}
        segs = da.strict_segments(network, by_route, 'LINEAR', 1.0, max_spacing_km=20.0)
        statuses = {s['properties']['status'] for s in segs if 'CUA_TIEU' in s['properties']['route_ids']}
        self.assertIn('INSUFFICIENT_SPATIAL_SUPPORT', statuses)
        self.assertFalse([s for s in segs if s['properties']['status'] == 'INTERPOLATED'
                          and 'CUA_TIEU' in s['properties']['route_ids'] and s['properties']['value_route_id'] == 'CUA_TIEU'])


if __name__ == '__main__':
    unittest.main()
