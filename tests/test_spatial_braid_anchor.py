"""Cau Truong Chinh Tri on the parallel branch of the My Tho braid (owner decision 01/12/2026, section 3).

The station is a research route member through route_decision_20261201. Interpolation may use it only along
the connected path: through the confluence to the shared route downstream, or through the bifurcation
upstream. The route channel inside the braid span is the other branch and gets no value.
"""
import csv
import unittest
from pathlib import Path

from backend.domain import daily_anchors as da

ROOT = Path(__file__).resolve().parents[1]
V4 = ROOT / 'data/archive/metadata/station_location_v4_20261201/station_location_v4.csv'
V5 = ROOT / 'data/metadata/stations/station_location_v5_20261201/station_location_v5.csv'
DECISIONS = ROOT / 'data/spatial/river_network/route_decision_20261201/route_decision.csv'
ROUTES = ROOT / 'data/spatial/river_network/routes_v1'
UNIFIED = ROOT / 'data/derived/ec_unified_20261129/ec_unified.csv'
SPAN = [44.4, 54.286]


def anchor(station, km, ec, span=None):
    return dict(station=station, chainage_km=km, ec_mS_m=ec, braid_span_km=span,
                route_membership='BRAID_PARALLEL' if span else 'MAIN')


class ParallelChannelRuleTests(unittest.TestCase):
    def setUp(self):
        self.pair = [anchor('TAN_MY_CHANH', 42.89, 400.0), anchor('CAU_TRUONG_CHINH_TRI', 49.925, 200.0, SPAN)]

    def test_shared_route_below_confluence_is_interpolated(self):
        out = da.evaluate_on_route(43.5, self.pair, 'LINEAR', max_spacing_km=20.0)
        self.assertEqual(out['status'], 'INTERPOLATED')
        self.assertAlmostEqual(out['ec_mS_m'], 400.0 + (43.5 - 42.89) / (49.925 - 42.89) * (200.0 - 400.0))
        self.assertEqual(out['right']['route_membership'], 'BRAID_PARALLEL')

    def test_route_channel_inside_braid_span_gets_no_value(self):
        for km in (44.41, 46.0, 49.925):
            out = da.evaluate_on_route(km, self.pair, 'LINEAR', max_spacing_km=20.0)
            self.assertIsNone(out['ec_mS_m'])
            self.assertEqual(out['status'], 'PARALLEL_CHANNEL_NOT_CONNECTED')
            self.assertEqual(out['right']['station'], 'CAU_TRUONG_CHINH_TRI')

    def test_confluence_itself_is_on_the_connected_path(self):
        self.assertEqual(da.evaluate_on_route(44.4, self.pair, 'LINEAR')['status'], 'INTERPOLATED')

    def test_braid_anchor_downstream_connects_only_above_the_bifurcation(self):
        pair = [anchor('CAU_TRUONG_CHINH_TRI', 49.925, 200.0, SPAN), anchor('UPSTREAM', 60.0, 100.0)]
        self.assertEqual(da.evaluate_on_route(55.0, pair, 'LINEAR')['status'], 'INTERPOLATED')
        self.assertEqual(da.evaluate_on_route(52.0, pair, 'LINEAR')['status'], 'PARALLEL_CHANNEL_NOT_CONNECTED')

    def test_other_anchor_inside_the_span_is_never_paired(self):
        pair = [anchor('ON_ROUTE_CHANNEL', 45.0, 300.0), anchor('CAU_TRUONG_CHINH_TRI', 49.925, 200.0, SPAN)]
        self.assertEqual(da.evaluate_on_route(47.0, pair, 'LINEAR')['status'], 'PARALLEL_CHANNEL_NOT_CONNECTED')

    def test_spacing_limit_still_applies_first(self):
        pair = [anchor('VAM_GIONG', 24.47, 900.0), anchor('CAU_TRUONG_CHINH_TRI', 49.925, 200.0, SPAN)]
        out = da.evaluate_on_route(30.0, pair, 'LINEAR', max_spacing_km=20.0)
        self.assertEqual(out['status'], 'INSUFFICIENT_SPATIAL_SUPPORT')

    def test_merge_reports_parallel_channel(self):
        blocked = dict(ec_mS_m=None, status='PARALLEL_CHANNEL_NOT_CONNECTED', left=None, right=None,
                       anchor_spacing_km=None)
        outside = dict(ec_mS_m=None, status='OUTSIDE_ANCHOR_DOMAIN', left=None, right=None, anchor_spacing_km=None)
        self.assertEqual(da._merge({'CUA_TIEU': blocked, 'CUA_DAI': outside})[1], 'PARALLEL_CHANNEL_NOT_CONNECTED')

    def test_gate_on_the_other_channel_gets_no_value(self):
        link = dict(link_status='VERIFIED', measured_side='RIVER', route_id='CUA_TIEU', route_chainage_km='47')
        out = da.gate_daily_estimate(link, {'CUA_TIEU': self.pair}, 'LINEAR', 20.0)
        self.assertIsNone(out['ec_mS_m'])
        self.assertEqual(out['reason'], 'PARALLEL_CHANNEL_NOT_CONNECTED')


class RouteDecisionFileTests(unittest.TestCase):
    def test_decisions_are_read_per_location_and_route(self):
        decisions = da.read_route_decisions(DECISIONS)
        ctct = decisions['LV3_CAU_TRUONG_CHINH_TRI__CAT']
        self.assertEqual(sorted(ctct), ['CUA_DAI', 'CUA_TIEU'])
        self.assertAlmostEqual(ctct['CUA_TIEU']['chainage_km'], 49.925)
        self.assertEqual(ctct['CUA_TIEU']['braid_span_km'], [44.4, 54.286])
        self.assertEqual(ctct['CUA_DAI']['braid_span_km'], [45.432, 55.318])
        self.assertIn('330065466', ctct['CUA_TIEU']['channel_grit_ids'])

    def test_v5_differs_from_v4_only_on_the_ctct_row(self):
        def rows(path):
            with path.open(encoding='utf-8', newline='') as stream:
                return {r['location_id']: r for r in csv.DictReader(stream)}
        v4, v5 = rows(V4), rows(V5)
        self.assertEqual(list(v4), list(v5))
        changed = {k for k in v4 if v4[k] != v5[k]}
        self.assertEqual(changed, {'LV3_CAU_TRUONG_CHINH_TRI__CAT'})
        row = v5['LV3_CAU_TRUONG_CHINH_TRI__CAT']
        self.assertEqual((row['coordinate_quality'], row['review_state'], row['link_status'], row['uncertainty_m'],
                          row['research_use'], row['anchor_eligibility']),
                         ('APPROXIMATE', 'OWNER_APPROVED', 'PROVISIONAL', '1500', 'DAILY_ANCHOR_RESEARCH',
                          'RESEARCH_IF_APPROVED'))
        self.assertEqual(da.location_policy_tier(dict(row, coordinate=[0, 0])), 'RESEARCH')


class RealDayPlacementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with UNIFIED.open(encoding='utf-8', newline='') as stream:
            rows = list(csv.DictReader(stream))
        cls.values = da.typed_station_values(rows, 'daily_max_2peaks')
        base = da.RouteNetwork.from_dir(ROUTES)
        cls.plain = base
        cls.network = base.with_route_decisions(da.read_route_decisions(DECISIONS))
        cls.locations = da.read_station_locations(V5)
        cls.day = next(d for d in sorted(cls.values)
                       if {'CAU_TRUONG_CHINH_TRI', 'TAN_MY_CHANH'} <= set(cls.values[d]))

    def test_without_decisions_the_station_is_off_route(self):
        _, observations = da.place_anchors(self.values[self.day], self.locations, 'RESEARCH', self.plain, 2.0)
        ctct = next(o for o in observations if o['station'] == 'CAU_TRUONG_CHINH_TRI')
        self.assertEqual(ctct['anchor_exclusion_reason'], 'NOT_ON_ANY_ROUTE')

    def test_with_decisions_the_station_anchors_both_routes_at_the_decided_chainage(self):
        by_route, observations = da.place_anchors(self.values[self.day], self.locations, 'RESEARCH',
                                                  self.network, 2.0)
        ctct = next(o for o in observations if o['station'] == 'CAU_TRUONG_CHINH_TRI')
        self.assertTrue(ctct['is_anchor'])
        self.assertEqual(ctct['route_membership'], 'BRAID_PARALLEL')
        tieu = next(a for a in by_route['CUA_TIEU'] if a['station'] == 'CAU_TRUONG_CHINH_TRI')
        self.assertAlmostEqual(tieu['chainage_km'], 49.925, delta=0.002)
        self.assertEqual([round(x, 3) for x in tieu['braid_span_km']], [44.4, 54.286])
        dai = next(a for a in by_route['CUA_DAI'] if a['station'] == 'CAU_TRUONG_CHINH_TRI')
        self.assertAlmostEqual(dai['chainage_km'], 50.957, delta=0.002)

    def test_strict_policy_never_uses_the_station(self):
        by_route, _ = da.place_anchors(self.values[self.day], self.locations, 'STRICT', self.network, 2.0)
        self.assertFalse(any(a['station'] == 'CAU_TRUONG_CHINH_TRI' for v in by_route.values() for a in v))

    def test_no_segment_value_on_the_route_channel_inside_the_span(self):
        by_route, _ = da.place_anchors(self.values[self.day], self.locations, 'RESEARCH', self.network, 2.0)
        features = da.strict_segments(self.network, by_route, 'LINEAR', 1.0, {}, 20.0)
        inside = [f for f in features if 'CUA_TIEU' in f['properties']['route_chainage_km']
                  and min(f['properties']['route_chainage_km']['CUA_TIEU']) >= 44.4 - 1e-6
                  and max(f['properties']['route_chainage_km']['CUA_TIEU']) <= 49.925 + 1e-6]
        self.assertTrue(inside)
        for feature in inside:
            self.assertIsNone(feature['properties']['ec_mS_m'])
            self.assertEqual(feature['properties']['status'], 'PARALLEL_CHANNEL_NOT_CONNECTED')

    def test_shared_trunk_gets_one_value_from_both_routes(self):
        """Both routes reach the braid anchor through the same confluence: no ROUTE_CONFLICT from km rounding."""
        by_route, _ = da.place_anchors(self.values[self.day], self.locations, 'RESEARCH', self.network, 2.0)
        features = da.strict_segments(self.network, by_route, 'LINEAR', 1.0, {}, 20.0)
        self.assertFalse([f['properties']['route_chainage_km'] for f in features
                          if f['properties']['status'] == 'ROUTE_CONFLICT'])

    def test_decided_chainage_is_measured_from_the_exact_confluence(self):
        decisions = self.network.route_decisions['LV3_CAU_TRUONG_CHINH_TRI__CAT']
        offsets = {r: d['chainage_km'] - d['braid_span_km'][0] for r, d in decisions.items()}
        self.assertAlmostEqual(offsets['CUA_TIEU'], offsets['CUA_DAI'], places=9)
        self.assertAlmostEqual(decisions['CUA_TIEU']['chainage_km'], 49.925, delta=0.002)
        self.assertAlmostEqual(decisions['CUA_DAI']['chainage_km'], 50.957, delta=0.002)


if __name__ == '__main__':
    unittest.main()
