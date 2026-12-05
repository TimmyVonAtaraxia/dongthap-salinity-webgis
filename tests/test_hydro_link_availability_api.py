"""WP-H4 availability and WP-H5 day/route link. Salinity frames are stubbed with the real frame shape; stores are synthetic temp dirs."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd
from fastapi.testclient import TestClient

from backend.auth.current_user import AuthenticatedUser, read_optional_user
from backend.auth.roles import Role
from backend.main import app
from backend.services import hydro_availability as ha
from backend.services import hydro_coastal as hc
from backend.services import hydro_link as hl
from backend.services import hydro_private as hp
from backend.services import hydro_propagation as pp
from tests import test_hydro_coastal_api as tc
from tests import test_hydro_propagation_api as tp
from tests import test_hydro_riverbed_api as tr


def frame(day, policy, anchors):
    segs = [{'properties': {'route_ids': ['CUA_TIEU'], 'status': 'INTERPOLATED' if anchors else 'INSUFFICIENT_ANCHORS',
                            'route_evaluations': {'CUA_TIEU': {'status': 'INTERPOLATED' if anchors else 'INSUFFICIENT_ANCHORS'}}}}]
    a = [{'station': 'VAM_KENH', 'chainage_km': 1.85, 'ec_mS_m': 1953.1, 'coordinate_quality': 'APPROXIMATE', 'policy_tier': 'RESEARCH', 'snap_offset_km': 0.6, 'route_membership': 'MAIN',
          'aggregations': ['tidal_peak_am'], 'observation_time_local': '16:10', 'converted_from_g_l': True, 'coordinate': [106.73, 10.27]},
         {'station': 'LONG_HAI', 'chainage_km': 2.5, 'ec_mS_m': 1500.0, 'coordinate_quality': 'APPROXIMATE', 'policy_tier': 'RESEARCH', 'snap_offset_km': 0.4, 'route_membership': 'MAIN',
          'aggregations': ['tidal_peak_am'], 'observation_time_local': None, 'converted_from_g_l': True, 'coordinate': [106.65, 10.28]}] if anchors else []
    obs = [{'station': 'VAM_KENH', 'ec_mS_m': 1953.1, 'aggregations': ['tidal_peak_am'], 'observation_time_local': '16:10', 'source_ids': ['x'], 'multi_value_day': False}] if day.startswith('202') and anchors else []
    return {'routes': [{'route_id': 'CUA_TIEU', 'anchors': a, 'anchor_spacing_km': [0.65] if anchors else [], 'anchor_domain_km': [1.85, 3.0] if anchors else None,
                        'status': 'INTERPOLATION_AVAILABLE' if anchors else 'INSUFFICIENT_ANCHORS'}], 'strict_segments': segs, 'daily_station_observations': obs,
            'observation_type': 'daily_max_2peaks', 'label_rule': 'LEGACY', 'anchor_policy': policy, 'policy_label': policy, 'layer_fully_verified': policy == 'STRICT', 'max_anchor_spacing_km': 20.0,
            'interpolation_method': 'LINEAR', 'interpolation_method_status': 'PROVISIONAL_DEFAULT_AFTER_B1', 'tier': 'RESEARCH_PROTOTYPE', 'gate_decision_eligible': False}


class LinkAvailabilityTests(unittest.TestCase):
    L = '/api/v1/hydro/link/'
    A = '/api/v1/hydro/availability/'

    def setUp(self):
        for fn in (hp._read_checked, hp._manifest_index, hc._points, hc._months, hc._month_frame, pp._wl, pp._q):
            fn.cache_clear()
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.addCleanup(app.dependency_overrides.pop, read_optional_user, None)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        env = mock.patch.dict(os.environ, {'WEBGIS_HYDRO_PRIVATE_DIR': str(self.root)})
        env.start(); self.addCleanup(env.stop)
        tr.build_store(self.root); tc.build_gtsm(self.root); tp.build(self.root)
        idx = pd.date_range('2018-01-01', '2026-12-31 23:00', freq='h')
        hrs = (idx - pd.Timestamp('2018-06-01')).total_seconds().to_numpy() / 3600.0
        fes = pd.DataFrame({'FES_CUA_TIEU': np.sin(2 * np.pi * hrs / 12.4206) * (2.0 + np.sin(2 * np.pi * hrs / (14.77 * 24))), 'FES_CUA_DAI': np.sin(2 * np.pi * hrs / 12.4206)}, index=idx)
        for target, new in ((hc, ('_fes', lambda: fes)),):
            p = mock.patch.object(target, new[0], new[1]); p.start(); self.addCleanup(p.stop)
        p = mock.patch.object(hl.spatial_simulation, 'simulation_daily_frame', lambda day, anchor_policy=None, **k: frame(day, anchor_policy or 'STRICT', anchor_policy == 'RESEARCH'))
        p.start(); self.addCleanup(p.stop)
        p = mock.patch.object(hl.spatial_simulation, 'simulation_daily_dates', lambda ot, pol, lr: {'items': ['2025-03-01', '2018-06-10'], 'anchor_counts': {'2025-03-01': 2, '2018-06-10': 0}, 'observed_station_counts': {'2025-03-01': 12, '2018-06-10': 0}})
        p.start(); self.addCleanup(p.stop)

    def login(self, role=Role.INSPECTOR):
        app.dependency_overrides[read_optional_user] = lambda: AuthenticatedUser('t', 't', 'T', role)

    def test_anonymous_reads_the_linked_view_without_any_bulletin_value(self):
        urls = [self.L + 'dates', self.L + 'day?date=2026-01-15&route=CUA_TIEU']
        for u in urls:
            self.assertEqual(self.client.get(u).status_code, 200, u)
        body = self.client.get(urls[1]).json()
        self.assertTrue(body['values_withheld'])
        for layer, rows in (('ec_observed', 'stations'), ('anchors', 'anchors')):
            self.assertTrue(all(r['ec_mS_m'] is None for r in body['layers'][layer].get(rows, [])))
        self.login()
        self.assertNotIn('values_withheld', self.client.get(urls[1]).json())

    def test_strict_policy_with_no_anchors_reports_no_data_and_never_invents_a_domain(self):
        self.login()
        b = self.client.get(self.L + 'day?date=2026-01-15&route=CUA_TIEU&policy=STRICT').json()
        self.assertEqual(b['layers']['anchors']['status'], 'NO_DATA')
        self.assertEqual(b['layers']['support_domain']['status'], 'NO_DATA')
        self.assertIsNone(b['layers']['support_domain']['domain_km'])
        self.assertIn('không thay đổi', b['dss'])
        self.assertFalse(b['gate_decision_eligible'])

    def test_research_policy_labels_anchors_and_limits_bed_to_support_domain(self):
        self.login()
        b = self.client.get(self.L + 'day?date=2026-01-15&route=CUA_TIEU&policy=RESEARCH').json()
        self.assertEqual(b['layers']['anchors']['status'], 'OK')
        self.assertFalse(b['layers']['anchors']['layer_fully_verified'])
        self.assertEqual(b['layers']['anchors']['anchors'][0]['coordinate_quality'], 'APPROXIMATE')
        self.assertEqual(b['layers']['support_domain']['domain_km'], [1.85, 3.0])
        bed = b['layers']['bed_2018']
        self.assertTrue(bed['bounded_by_support_domain'])
        self.assertIn('không phải cao trình đáy của ngày chọn', bed['survey'])
        self.assertEqual(bed['datum'], 'Hòn Dấu MSL')

    def test_missing_layers_are_explicit_no_data_with_reasons(self):
        self.login()
        b = self.client.get(self.L + 'day?date=2026-01-15&route=CUA_TIEU&policy=RESEARCH').json()
        q = b['layers']['upstream_discharge']
        self.assertEqual(q['status'], 'NO_DATA'); self.assertIn('đến 2018', q['reason'])
        tide = b['layers']['tide']
        self.assertEqual(tide['status'], 'OK'); self.assertIn('FES2022b', tide['source'])            # 2026: no GTSM, FES-only and labelled so
        self.assertIn('GTSM không có', tide['gtsm_status']); self.assertIsNone(tide['surge_mean_m'])
        self.assertIn('UTC+7', tide['time_basis'])
        c = b['concurrency']
        self.assertEqual(c['layers_total'], 6)
        self.assertIn('upstream_discharge', c['without_data']); self.assertIn('ec_observed', c['with_data'])
        self.assertEqual(len(c['with_data']) + len(c['without_data']), 6)

    def test_2018_day_has_hydrology_but_no_salinity(self):
        self.login()
        b = self.client.get(self.L + 'day?date=2018-06-10&route=CUA_TIEU&policy=RESEARCH').json()
        self.assertEqual(b['layers']['ec_observed']['status'], 'NO_DATA')
        self.assertEqual(b['layers']['tide']['status'], 'OK'); self.assertIn('GTSM', b['layers']['tide']['source'])
        self.assertIn('không phải trạm', b['layers']['tide']['point_note'])
        self.assertEqual(b['layers']['upstream_discharge']['status'], 'OK')
        self.assertEqual(b['layers']['upstream_discharge']['station'], 'Tân Châu')

    def test_no_hourly_salinity_series_is_ever_returned(self):
        self.login()
        b = self.client.get(self.L + 'day?date=2026-01-15&route=CUA_TIEU').json()
        text = str(b)
        self.assertNotIn('hourly_ec', text); self.assertNotIn('ec_hourly', text)
        self.assertIn('không tạo chuỗi theo giờ', ' '.join(b['limitations']))
        self.assertEqual(b['layers']['ec_observed']['unit'], 'mS/m')

    def test_invalid_inputs(self):
        self.login()
        self.assertEqual(self.client.get(self.L + 'day?date=2026-02-30&route=CUA_TIEU').status_code, 422)
        self.assertEqual(self.client.get(self.L + 'day?date=2026-01-15&route=SONG_HAU').status_code, 422)
        self.assertEqual(self.client.get(self.L + 'day?date=2026-01-15&route=CUA_TIEU&policy=LOOSE').status_code, 422)
        d = self.client.get(self.L + 'dates?policy=STRICT').json()
        self.assertEqual({i['date'] for i in d['items']}, {'2025-03-01', '2018-06-10'})
        self.assertTrue(next(i for i in d['items'] if i['date'] == '2018-06-10')['gtsm_year'])

    def test_availability_matrix_keeps_units_apart_and_has_no_total(self):
        tp_build = Path(self.root)
        base = tp_build / pp.RESULTS_DIR
        import hashlib, json
        files = json.loads((base / 'manifest.json').read_text(encoding='utf-8'))['files']
        for name, df in (('simultaneity_matrix_by_year.csv', pd.DataFrame([{'year': 2018, 'EC_rows_all_sources': 36, 'EC_stations': 3, 'EC_MRC_monthly_rows(MY_THO,TAN_CHAU,MY_THUAN)': 36,
                                                                           'EC_dense_daily_rows(bulletins,ODM)': 0, 'HullQ_unique_hours_all_stations': 43800, 'HullWL_hours_all_stations': 70000,
                                                                           'FES2022b_hours(2 mouths proxies)': 17520, 'UHSLC_VungTau_hours': 8760, 'GTSM_v3_point_hours(14 pts x 2 vars)': 245616,
                                                                           'Bathymetry_Hull_2018_single_beam': 1, 'Bathymetry_PANGAEA_2018_multibeam(EGM2008)': 1},
                                                                          {'year': 2026, 'EC_rows_all_sources': 5092, 'EC_stations': 23, 'EC_MRC_monthly_rows(MY_THO,TAN_CHAU,MY_THUAN)': 0,
                                                                           'EC_dense_daily_rows(bulletins,ODM)': 5025, 'HullQ_unique_hours_all_stations': 0, 'HullWL_hours_all_stations': 0,
                                                                           'FES2022b_hours(2 mouths proxies)': 17520, 'UHSLC_VungTau_hours': 0, 'GTSM_v3_point_hours(14 pts x 2 vars)': 0,
                                                                           'Bathymetry_Hull_2018_single_beam': 0, 'Bathymetry_PANGAEA_2018_multibeam(EGM2008)': 0}])),
                         ('pairwise_overlap_years.csv', pd.DataFrame([{'A': 'EC dense daily', 'B': 'GTSM', 'years_overlap': 0, 'years': '[]'}]))):
            data = df.to_csv(index=False).encode()
            (base / name).write_bytes(data)
            files.append({'file': name, 'sha256': hashlib.sha256(data).hexdigest()})
        (base / 'manifest.json').write_bytes(json.dumps({'files': files}).encode())
        hp._manifest_index.cache_clear(); hp._read_checked.cache_clear()
        self.login()
        m = self.client.get(self.A + 'matrix').json()
        self.assertNotIn('total', ' '.join(m.keys()).lower())
        self.assertIn('không được cộng', m['rule'])
        units = {q['key']: q['count_unit'] for q in m['quantities']}
        self.assertGreaterEqual(len(set(units.values())), 9)      # each measured quantity keeps its own unit of count (the two survey flags share 'có/không')
        self.assertEqual(units['HullQ_unique_hours_all_stations'].startswith('giờ'), True)
        u18 = {q['id']: q for q in self.client.get(self.A + 'usability?year=2018').json()['questions']}
        u26 = {q['id']: q for q in self.client.get(self.A + 'usability?year=2026').json()['questions']}
        self.assertTrue(u18['tide_propagation']['usable']); self.assertFalse(u26['tide_propagation']['usable'])
        self.assertTrue(u26['daily_salinity_interpolation']['usable']); self.assertFalse(u18['daily_salinity_interpolation']['usable'])
        self.assertFalse(u18['hourly_salinity_tide_sync']['usable']); self.assertFalse(u26['hourly_salinity_tide_sync']['usable'])
        self.assertFalse(u26['salinity_with_hydrology_same_year']['usable'])
        self.assertEqual(self.client.get(self.A + 'usability?year=1900').status_code, 404)


if __name__ == '__main__':
    unittest.main()
