"""WP-H1 Riverbed Profile API: authorization, missing store, checksum, datum separation, gaps, flags.

The synthetic store below is built in a temporary directory only and carries obviously artificial
values (SYNTHETIC_TEST_FIXTURE). Nothing from the private store is copied into the repository.
Integration checks against the real private store run only when it is installed locally.
"""
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi.testclient import TestClient

from backend.auth.current_user import AuthenticatedUser, read_optional_user
from backend.auth.roles import Role
from backend.main import app
from backend.services import hydro_private as hp

HULL_HEADER = ('route,chainage_km_bin,points,lateral_p05_m,lateral_p95_m,z_min_hondau_m,z_p05_m,z_median_m,z_p95_m,'
               'branch_ambiguity_share,transverse_candidates_50m_windows,max_lateral_span_50m_window_m\n')
PANG_HEADER = ('grit_gid,name,chainage_cua_tieu_km_bin,chainage_cua_tieu_km_min,chainage_cua_tieu_km_max,chainage_cua_dai_km_mean,'
               'cells_10m,dist_to_grit_line_m_median,bed_elev_egm2008_m_min,p05,median,p95,max,thalweg_lon,thalweg_lat\n')


def sha(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def build_store(root: Path, hull_tieu=None, hull_dai=None, pang=None, corrupt=False):
    hull = root / hp.HULL_DIR
    pa = root / hp.PANGAEA_DIR
    (hull / 'derived').mkdir(parents=True)
    (pa / 'derived').mkdir(parents=True)
    # km 0: dense; km 1: gap (no points); km 2: 5 points (low density) and high ambiguity; km 3: narrow swath
    tieu = hull_tieu or (HULL_HEADER
                         + 'CUA_TIEU,0,300,-200,200,-9.0,-8.0,-6.0,-5.0,0.01,2,350\n'
                         + 'CUA_TIEU,1,0,,,,,,,,,\n'
                         + 'CUA_TIEU,2,5,-50,50,-7.0,-6.9,-6.5,-6.1,0.45,0,60\n'
                         + 'CUA_TIEU,3,80,-20,30,-5.0,-4.9,-4.5,-4.1,0.0,0,40\n')
    dai = hull_dai or (HULL_HEADER + 'CUA_DAI,0,100,-300,300,-9.5,-8.5,-6.5,-5.5,0.0,0,500\n')
    summary = {'CUA_TIEU': {'radius_sensitivity': {'300': {'ambiguous_share': 0.037}, '1000': {'ambiguous_share': 0.141}}},
               'CUA_DAI': {'radius_sensitivity': {'300': {'ambiguous_share': 0.04}, '1000': {'ambiguous_share': 0.148}}}}
    diag = {'n': 10, 'diff_hondau_minus_egm2008_m': {'median': -0.9, 'p05': -1.5, 'p95': -0.4}}
    files = {'derived/bed_profile_CUA_TIEU.csv': tieu, 'derived/bed_profile_CUA_DAI.csv': dai,
             'derived/bed_profile_summary.json': json.dumps(summary), 'derived/bed_datum_diagnostic.json': json.dumps(diag)}
    for rel, text in files.items():
        (hull / rel).write_bytes(text.encode('utf-8'))
    (hull / 'manifest.json').write_bytes(json.dumps({'files': [{'file': r, 'sha256': sha(t)} for r, t in files.items()]}).encode('utf-8'))
    pang_text = pang or (PANG_HEADER
                         + '1,Mekong,95,95.0,96.0,96.5,500,300,-12.0,-11.0,-8.0,-4.0,-1.0,105.9,10.28\n'
                         + '1,Mekong,96,96.0,97.0,97.5,10,900,-10.0,-9.0,-7.0,-4.0,-1.0,105.91,10.29\n')
    (pa / 'derived/bed_elevation_by_grit_line_chainage_201805.csv').write_bytes(pang_text.encode('utf-8'))
    (pa / 'manifest.json').write_bytes(json.dumps({'files': [{'file': 'derived/bed_elevation_by_grit_line_chainage_201805.csv',
                                                            'sha256': sha(pang_text)}]}).encode('utf-8'))
    if corrupt:
        (hull / 'derived/bed_profile_CUA_TIEU.csv').write_text(tieu + 'CUA_TIEU,9,1,0,0,0,0,0,0,0,0,0\n', encoding='utf-8')


class RiverbedApiTests(unittest.TestCase):
    def setUp(self):
        hp._read_checked.cache_clear()
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.addCleanup(app.dependency_overrides.pop, read_optional_user, None)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        env = mock.patch.dict(os.environ, {'WEBGIS_HYDRO_PRIVATE_DIR': str(self.root)})
        env.start()
        self.addCleanup(env.stop)

    def login(self, role=Role.FIELD_STAFF):
        app.dependency_overrides[read_optional_user] = lambda: AuthenticatedUser('test', 'test', 'Test', role)

    # authorization ------------------------------------------------------------------------------
    def test_reading_is_public_and_the_file_download_stays_with_staff(self):
        build_store(self.root)
        urls = ['/api/v1/hydro/status', '/api/v1/hydro/riverbed/routes', '/api/v1/hydro/riverbed/profile?route=CUA_TIEU',
                '/api/v1/hydro/riverbed/point?route=CUA_TIEU&chainage_km=1', '/api/v1/hydro/riverbed/route-segment?route=CUA_TIEU']
        export = '/api/v1/hydro/riverbed/export.csv?route=CUA_TIEU'
        for url in urls:
            with self.subTest(url=url, who='anonymous'):
                self.assertEqual(self.client.get(url).status_code, 200, url)
                self.assertIn(self.client.post(url).status_code, (404, 405))          # nothing writable
        self.assertEqual(self.client.get(export).status_code, 401)
        self.login(Role.PUBLIC)
        self.assertEqual(self.client.get(export).status_code, 403)
        self.login(Role.INSPECTOR)
        self.assertEqual(self.client.get(export).status_code, 200)

    def test_responses_are_not_cacheable(self):
        build_store(self.root)
        self.login()
        r = self.client.get('/api/v1/hydro/riverbed/profile?route=CUA_TIEU')
        self.assertIn('no-store', r.headers['cache-control'])
        self.assertEqual(r.headers['x-data-access'], 'RESEARCH-READ-ONLY')

    # missing data, no fallback ------------------------------------------------------------------
    def test_missing_store_answers_503_without_sample_data(self):
        self.login()
        for url in ('/api/v1/hydro/riverbed/profile?route=CUA_TIEU', '/api/v1/hydro/riverbed/profile?route=CUA_TIEU&source=pangaea'):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 503)
            self.assertEqual(r.json()['detail']['code'], 'HYDRO_DATA_UNAVAILABLE')
            self.assertNotIn('bins', r.json())
        st = self.client.get('/api/v1/hydro/status').json()
        self.assertFalse(st['riverbed']['hull']['installed'])

    def test_checksum_mismatch_refuses_to_serve(self):
        build_store(self.root, corrupt=True)
        self.login()
        r = self.client.get('/api/v1/hydro/riverbed/profile?route=CUA_TIEU')
        self.assertEqual(r.status_code, 503)
        self.assertIn('Checksum', r.json()['detail']['message'])
        self.assertFalse(self.client.get('/api/v1/hydro/status').json()['riverbed']['hull']['installed'])
        # the other route file is intact
        self.assertEqual(self.client.get('/api/v1/hydro/riverbed/profile?route=CUA_DAI').status_code, 200)

    def test_kill_switch(self):
        build_store(self.root)
        self.login()
        with mock.patch.dict(os.environ, {'WEBGIS_HYDRO_DISABLED': 'true'}):
            self.assertEqual(self.client.get('/api/v1/hydro/riverbed/profile?route=CUA_TIEU').status_code, 503)

    # content --------------------------------------------------------------------------------------
    def test_hull_profile_flags_gaps_density_and_ambiguity(self):
        build_store(self.root)
        self.login()
        body = self.client.get('/api/v1/hydro/riverbed/profile?route=CUA_TIEU&source=hull').json()
        self.assertEqual(body['profile_kind'], 'ALONG_ROUTE_BED_ELEVATION_STATISTICS')
        self.assertEqual(body['source']['datum'], 'Hòn Dấu MSL')
        by_km = {b['chainage_from_km']: b for b in body['bins']}
        self.assertEqual(by_km[1.0]['flags'], ['NO_DATA'])
        self.assertIsNone(by_km[1.0]['z_median'])
        self.assertIn('LOW_DENSITY', by_km[2.0]['flags'])
        self.assertIn('BRANCH_AMBIGUITY_RISK', by_km[2.0]['flags'])
        self.assertIn('NARROW_SWATH', by_km[3.0]['flags'])
        self.assertIn('CROSS_CHANNEL_WINDOW_CANDIDATE', by_km[0.0]['flags'])
        self.assertEqual(by_km[0.0]['lateral_span_m'], 400)
        self.assertEqual(by_km[0.0]['z_median'], -6.0)          # value is passed through, not smoothed
        self.assertEqual(body['gaps'][0], {'from_km': 1.0, 'to_km': 2.0})
        self.assertEqual(body['gaps'][1]['from_km'], 4.0)       # fixture covers km 0-3 only; the rest of the route is a gap
        self.assertEqual(body['summary']['bins_branch_ambiguity_risk'], [2.0])
        text = ' '.join(body['warnings'])
        self.assertIn('không phải mặt cắt ngang', text)
        self.assertIn('1000 m không đáng tin', text)
        self.assertIn('không ghép Hull', text)
        for word in ('độ sâu thực tế', 'vận tốc', 'diện tích mặt cắt ướt', 'mặt cắt ngang'):
            self.assertIn(word, body['not_computed'])

    def test_chainage_range_filters_bins_and_validates(self):
        build_store(self.root)
        self.login()
        body = self.client.get('/api/v1/hydro/riverbed/profile?route=CUA_TIEU&from_km=2&to_km=4').json()
        self.assertEqual([b['chainage_from_km'] for b in body['bins']], [2.0, 3.0])
        self.assertEqual(self.client.get('/api/v1/hydro/riverbed/profile?route=CUA_TIEU&from_km=5&to_km=4').status_code, 422)
        self.assertEqual(self.client.get('/api/v1/hydro/riverbed/profile?route=CUA_TIEU&from_km=300&to_km=350').status_code, 422)
        self.assertEqual(self.client.get('/api/v1/hydro/riverbed/profile?route=SONG_HAU').status_code, 422)
        self.assertEqual(self.client.get('/api/v1/hydro/riverbed/profile?route=CUA_TIEU&source=gebco').status_code, 422)

    def test_hull_and_pangaea_never_merged_and_datum_labelled(self):
        build_store(self.root)
        self.login()
        hull = self.client.get('/api/v1/hydro/riverbed/profile?route=CUA_TIEU&source=hull').json()
        pang = self.client.get('/api/v1/hydro/riverbed/profile?route=CUA_TIEU&source=pangaea').json()
        self.assertEqual(hull['source']['datum'], 'Hòn Dấu MSL')
        self.assertIn('EGM2008', pang['source']['datum'])
        self.assertTrue(all('grit_gid' in b for b in pang['bins']))
        self.assertFalse(any('grit_gid' in b for b in hull['bins']))
        routes = self.client.get('/api/v1/hydro/riverbed/routes').json()
        self.assertEqual(routes['source_comparison']['label'], 'DIAGNOSTIC_NOT_A_DATUM_SHIFT')
        self.assertIn('không phải phép chuyển datum', routes['source_comparison']['note'])
        # the diagnostic value is never applied: PANGAEA z equals the file value
        self.assertEqual(pang['bins'][0]['z_median'], -8.0)

    def test_pangaea_flags_link_distance_and_unavailable_for_cua_dai(self):
        build_store(self.root)
        self.login()
        pang = self.client.get('/api/v1/hydro/riverbed/profile?route=CUA_TIEU&source=pangaea&from_km=90&to_km=100').json()
        self.assertEqual(len(pang['bins']), 2)
        self.assertIn('LINK_DISTANCE_LARGE', pang['bins'][1]['flags'])
        self.assertIn('LOW_DENSITY', pang['bins'][1]['flags'])
        dai = self.client.get('/api/v1/hydro/riverbed/profile?route=CUA_DAI&source=pangaea').json()
        self.assertEqual(dai['status'], 'NOT_AVAILABLE')
        self.assertEqual(dai['bins'], [])

    def test_pangaea_extent_is_not_clipped_to_route_length(self):
        # PANGAEA chainage (94-115 km in the real data) lies beyond the 99.8 km Hull route end
        far = PANG_HEADER + '1,Mekong,110,110.0,111.0,0,500,300,-12.0,-11.0,-8.0,-4.0,-1.0,105.8,10.27\n'
        build_store(self.root, pang=far)
        self.login()
        body = self.client.get('/api/v1/hydro/riverbed/profile?route=CUA_TIEU&source=pangaea').json()
        self.assertEqual([b['chainage_from_km'] for b in body['bins']], [110.0])
        self.assertEqual(body['range'], {'from_km': 110.0, 'to_km': 111.0})
        self.assertEqual(body['gaps'], [])

    def test_range_outside_survey_reports_no_data_not_invented_values(self):
        build_store(self.root)
        self.login()
        body = self.client.get('/api/v1/hydro/riverbed/profile?route=CUA_TIEU&source=pangaea&from_km=10&to_km=20').json()
        self.assertEqual(body['status'], 'NO_DATA_IN_RANGE')
        self.assertEqual(body['bins'], [])
        self.assertEqual(body['gaps'], [{'from_km': 10.0, 'to_km': 20.0}])

    # map link -------------------------------------------------------------------------------------
    def test_point_and_segment_link_chart_to_map(self):
        build_store(self.root)
        self.login()
        pt = self.client.get('/api/v1/hydro/riverbed/point?route=CUA_TIEU&chainage_km=0.5&source=hull').json()
        self.assertEqual(pt['bin']['chainage_from_km'], 0.0)
        self.assertTrue(pt['in_survey'])
        lon, lat = pt['route_lon_lat']
        self.assertTrue(106.0 < lon < 107.0 and 10.0 < lat < 10.5)
        gap = self.client.get('/api/v1/hydro/riverbed/point?route=CUA_TIEU&chainage_km=1.5&source=hull').json()
        self.assertFalse(gap['in_survey'])
        self.assertIsNone(gap['bin']['z_median'])
        seg = self.client.get('/api/v1/hydro/riverbed/route-segment?route=CUA_TIEU&from_km=10&to_km=20').json()
        self.assertEqual(seg['geometry']['type'], 'LineString')
        self.assertGreaterEqual(len(seg['geometry']['coordinates']), 2)
        self.assertEqual(self.client.get('/api/v1/hydro/riverbed/point?route=CUA_TIEU&chainage_km=250').status_code, 422)

    def test_export_has_licence_header_and_flags(self):
        build_store(self.root)
        self.login()
        r = self.client.get('/api/v1/hydro/riverbed/export.csv?route=CUA_TIEU&source=hull')
        self.assertEqual(r.status_code, 200)
        self.assertIn('text/csv', r.headers['content-type'])
        self.assertIn('CC BY-NC-SA', r.text.splitlines()[0])
        self.assertIn('Hòn Dấu MSL', r.text.splitlines()[0])
        self.assertIn('NO_DATA', r.text)


@unittest.skipUnless((hp.ROOT / 'data/raw' / hp.HULL_DIR / 'manifest.json').is_file(), 'private store not installed here')
class RealStoreTests(unittest.TestCase):
    """Runs only on a machine that holds the private store; checks counts recorded in the manifests."""
    def setUp(self):
        hp._read_checked.cache_clear()
        self.client = TestClient(app)
        self.addCleanup(self.client.close)
        self.addCleanup(app.dependency_overrides.pop, read_optional_user, None)
        app.dependency_overrides[read_optional_user] = lambda: AuthenticatedUser('t', 't', 'T', Role.INSPECTOR)

    def test_real_profiles_match_recorded_audit(self):
        tieu = self.client.get('/api/v1/hydro/riverbed/profile?route=CUA_TIEU').json()
        dai = self.client.get('/api/v1/hydro/riverbed/profile?route=CUA_DAI').json()
        self.assertEqual(tieu['summary']['n_bins'], 100)
        self.assertEqual(dai['summary']['n_bins'], 101)
        self.assertEqual(len(tieu['summary']['bins_branch_ambiguity_risk']), 22)
        self.assertEqual(len(dai['summary']['bins_branch_ambiguity_risk']), 25)
        self.assertEqual(tieu['radius_sensitivity']['1000']['ambiguous_share'], 0.141)
        self.assertEqual(self.client.get('/api/v1/hydro/riverbed/profile?route=CUA_TIEU&source=pangaea').json()['source']['datum'][:7], 'EGM2008')


if __name__ == '__main__':
    unittest.main()
