"""WP-H2 Coastal Water Level Explorer API. Synthetic store in a temp dir (SYNTHETIC_TEST_FIXTURE values only); FES and Hull are stubbed."""
import hashlib
import json
import math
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
from backend.services import hydro_coastal as hc
from backend.services import hydro_private as hp

POINTS = 'station,lon,lat\n16651,106.919,10.269\n16652,106.802,10.063\n39086,107.095,10.327\n'
JUNE = pd.date_range('2018-06-01', '2018-06-30 23:00', freq='h')
NAN_TWL = {pd.Timestamp('2018-06-10 05:00'), pd.Timestamp('2018-06-10 06:00')}


def sha(b):
    return hashlib.sha256(b).hexdigest()


def synthetic_twl():
    t = np.arange(len(JUNE), dtype=float)
    return 0.2 + np.sin(2 * np.pi * t / 12.4206) * (1.5 + 0.5 * np.sin(2 * np.pi * t / (14.77 * 24)))


def build_gtsm(root, months=('201806',), corrupt=False):
    base = root / hc.GTSM_DIR
    (base / 'extract').mkdir(parents=True)
    (base / 'provenance').mkdir(parents=True)
    files = {'provenance/gtsm_points.csv': POINTS.encode()}
    twl = synthetic_twl()
    for ym in months:
        for var in ('total_water_level', 'storm_surge_residual'):
            rows = ['station,lon,lat,time_utc,value_m,variable,version']
            for st, lon, lat in (('16651', 106.919, 10.269), ('16652', 106.802, 10.063), ('39086', 107.095, 10.327)):
                for t, v in zip(JUNE, twl):
                    val = v if var == 'total_water_level' else 0.1
                    if var == 'total_water_level' and t in NAN_TWL:
                        txt = ''
                    else:
                        txt = f'{val:.3f}'
                    rows.append(f'{st},{lon},{lat},{t:%Y-%m-%dT%H:%M:%SZ},{txt},{var},v3')
            files[f'extract/{var}_hourly_{ym}_v3.csv'] = ('\n'.join(rows) + '\n').encode()
    for rel, data in files.items():
        (base / rel).write_bytes(data)
    (base / 'manifest.json').write_bytes(json.dumps({'files': [{'file': r, 'sha256': sha(d)} for r, d in files.items()]}).encode())
    if corrupt:
        (base / 'extract/total_water_level_hourly_201806_v3.csv').write_bytes(b'x')


class CoastalApiTests(unittest.TestCase):
    def setUp(self):
        for fn in (hp._read_checked, hp._manifest_index, hc._points, hc._months, hc._month_frame):
            fn.cache_clear()
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.addCleanup(app.dependency_overrides.pop, read_optional_user, None)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        env = mock.patch.dict(os.environ, {'WEBGIS_HYDRO_PRIVATE_DIR': str(self.root)})
        env.start()
        self.addCleanup(env.stop)
        fes_idx = pd.date_range('2018-01-01', '2018-12-31 23:00', freq='h')
        hrs = (fes_idx - pd.Timestamp('2018-06-01')).total_seconds().to_numpy() / 3600.0   # same phase origin as the synthetic GTSM month
        fes = pd.DataFrame({'FES_CUA_TIEU': np.sin(2 * np.pi * hrs / 12.4206) * 1.4}, index=fes_idx)
        p1 = mock.patch.object(hc, '_fes', lambda: fes)
        p1.start(); self.addCleanup(p1.stop)
        hull = pd.Series(np.sin(2 * np.pi * (hrs - 7) / 12.4206) * 1.6 + 2.0, index=fes_idx)   # clock 7 h later than UTC
        p2 = mock.patch.object(hc, '_hull_vungtau', lambda: hull)
        p2.start(); self.addCleanup(p2.stop)

    def login(self, role=Role.FIELD_STAFF):
        app.dependency_overrides[read_optional_user] = lambda: AuthenticatedUser('t', 't', 'T', role)

    URLS = ['/api/v1/hydro/coastal/points', '/api/v1/hydro/coastal/series?point=16651&start=2018-06-01&end=2018-06-05',
            '/api/v1/hydro/coastal/daily?point=16651&year=2018', '/api/v1/hydro/coastal/compare?point=16651&start=2018-06-01&end=2018-06-30']

    def test_every_coastal_endpoint_is_readable_without_login(self):
        build_gtsm(self.root)
        for url in self.URLS:
            self.assertEqual(self.client.get(url).status_code, 200, url)
            self.assertIn(self.client.post(url).status_code, (404, 405))

    def test_missing_or_corrupt_store_gives_503_not_fake_data(self):
        self.login()
        r = self.client.get(self.URLS[0])
        self.assertEqual(r.status_code, 503)
        build_gtsm(self.root, corrupt=True)
        for fn in (hp._read_checked, hp._manifest_index, hc._points, hc._months, hc._month_frame):
            fn.cache_clear()
        r = self.client.get(self.URLS[1])
        self.assertEqual(r.status_code, 503)
        self.assertIn('Checksum', r.json()['detail']['message'])

    def test_years_without_data_and_cross_year_ranges_are_refused(self):
        build_gtsm(self.root); self.login()
        g = '/api/v1/hydro/coastal/'
        self.assertEqual(self.client.get(g + 'series?point=16651&start=2019-01-01&end=2019-01-05').status_code, 422)
        self.assertEqual(self.client.get(g + 'series?point=16651&start=2018-12-30&end=2021-01-02').status_code, 422)
        self.assertEqual(self.client.get(g + 'series?point=16651&start=2018-01-01&end=2018-06-01').status_code, 422)   # more than 62 hourly days
        self.assertEqual(self.client.get(g + 'daily?point=16651&year=2019').status_code, 422)
        self.assertEqual(self.client.get(g + 'series?point=99999&start=2018-06-01&end=2018-06-02').status_code, 404)
        self.assertEqual(self.client.get(g + 'series?point=16651&start=2018-06-31&end=2018-06-31').status_code, 422)

    def test_tide_is_twl_minus_surge_and_missing_hours_are_gaps_not_filled(self):
        build_gtsm(self.root); self.login()
        b = self.client.get('/api/v1/hydro/coastal/series?point=16651&start=2018-06-10&end=2018-06-10').json()
        twl, surge, tide = b['total_water_level_m'], b['storm_surge_residual_m'], b['tide_only_m']
        self.assertIsNone(twl[5]); self.assertIsNone(twl[6]); self.assertIsNone(tide[5]); self.assertIsNone(tide[6])
        self.assertEqual(surge[5], 0.1)                                   # surge present, so it is shown; tide stays undefined
        for i in (0, 1, 12, 20):
            self.assertAlmostEqual(tide[i], round(twl[i] - surge[i], 4), places=4)
        self.assertEqual(b['counts']['twl_missing'], 2)
        self.assertEqual([g['hours'] for g in b['gaps']], [2])
        self.assertEqual(b['time_basis'], 'UTC')
        # a month absent from the store is a gap, not a value
        far = self.client.get('/api/v1/hydro/coastal/series?point=16651&start=2018-07-01&end=2018-07-02').json()
        self.assertEqual(far['counts']['twl_present'], 0)
        self.assertEqual(far['gaps'][0]['hours'], 48)
        self.assertTrue(all(v is None for v in far['tide_only_m']))

    def test_representative_points_are_not_gauges_and_fes_pairing(self):
        build_gtsm(self.root); self.login()
        p = {x['point']: x for x in self.client.get(self.URLS[0]).json()['points']}
        self.assertEqual(p['16651']['role'], 'CUA_TIEU'); self.assertIn('không phải trạm', p['16651']['role_note'])
        self.assertEqual(p['16651']['fes_pair'], 'FES_CUA_TIEU'); self.assertIsNone(p['39086']['fes_pair'])
        self.assertFalse(any(x['is_gauge'] for x in p.values()))
        body = self.client.get(self.URLS[0]).json()
        self.assertEqual(body['years_with_data'], ['2016', '2018', '2021', '2022', '2023', '2024'])
        self.assertIn('không được nối', ' '.join(body['limitations']))

    def test_hull_overlay_is_never_shifted_unless_hypothesis_is_requested_and_is_labelled(self):
        build_gtsm(self.root); self.login()
        pub = self.client.get('/api/v1/hydro/coastal/series?point=39086&start=2018-06-02&end=2018-06-03&observed=hull_published').json()
        hyp = self.client.get('/api/v1/hydro/coastal/series?point=39086&start=2018-06-02&end=2018-06-03&observed=hull_utc7').json()
        none = self.client.get('/api/v1/hydro/coastal/series?point=39086&start=2018-06-02&end=2018-06-03').json()
        self.assertIsNone(none['observed_hull_vungtau_m'])
        self.assertIn('GIẢ THUYẾT', hyp['observed_clock']); self.assertIn('như công bố', pub['observed_clock'])
        self.assertIn('chưa xác minh', hyp['observed_station_note'])
        # the hypothesis reads the clock 7 h earlier: value at 07:00 (hypothesis) is the published value at 14:00
        self.assertAlmostEqual(hyp['observed_hull_vungtau_m'][7], pub['observed_hull_vungtau_m'][14], places=3)
        self.assertEqual(self.client.get('/api/v1/hydro/coastal/series?point=39086&start=2018-06-02&end=2018-06-03&observed=x').status_code, 422)

    def test_compare_uses_demeaned_metrics_lag_zero_and_does_not_apply_offsets(self):
        build_gtsm(self.root); self.login()
        c = self.client.get('/api/v1/hydro/coastal/compare?point=16651&start=2018-06-01&end=2018-06-30&observed=hull_utc7').json()
        self.assertEqual(c['lag_applied_h'], 0)
        self.assertIn('không áp dụng', c['metrics_basis'])
        rows = {r['series']: r for r in c['rows']}
        self.assertIn('FES2022b', rows); self.assertIn('Hull Vũng Tàu quan trắc', rows)
        fes = rows['FES2022b']
        self.assertGreater(fes['r_lag0'], 0.9)                           # same synthetic phase
        self.assertIn('mean_offset_m_NOT_APPLIED', fes)
        self.assertAlmostEqual(rows['Hull Vũng Tàu quan trắc']['mean_offset_m_NOT_APPLIED'], 2.0 - 0.1 + 0.0, delta=0.5)

    def test_daily_summary_flags_spring_and_neap_and_requires_20_hours(self):
        build_gtsm(self.root); self.login()
        d = self.client.get('/api/v1/hydro/coastal/daily?point=16651&year=2018').json()
        june = [i for i in d['items'] if i['date'].startswith('2018-06') and i['tide_range_m'] is not None]
        self.assertGreaterEqual(len(june), 25)
        self.assertTrue(any(i['class'] == 'SPRING_TOP20' for i in june) and any(i['class'] == 'NEAP_BOTTOM20' for i in june))
        july = [i for i in d['items'] if i['date'].startswith('2018-07')]
        self.assertTrue(all(i['tide_range_m'] is None for i in july))     # absent month: no value
        s = d['summary']
        self.assertGreater(s['spring_over_neap'], 1.0)
        self.assertIn('không phải lịch trăng', s['class_definition'])


if __name__ == '__main__':
    unittest.main()
