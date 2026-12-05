"""WP-H3 Tidal Propagation Explorer API. Synthetic stores in a temp dir (SYNTHETIC_TEST_FIXTURE values only)."""
import gzip
import hashlib
import io
import json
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
from backend.services import hydro_private as hp
from backend.services import hydro_propagation as pp


def sha(b):
    return hashlib.sha256(b).hexdigest()


def csv_bytes(df):
    return df.to_csv(index=False).encode()


def put(base, rel, data, files):
    p = base / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)
    files.append({'file': rel, 'sha256': sha(data)})


def build(root):
    # results store
    base = root / pp.RESULTS_DIR
    files = []
    for variant in ('published', 'utc7'):
        shift = 0.0 if variant == 'published' else 0.5
        rows = [dict(source=src, reference='Hull_Vungtau', year=yr, window=w, constituent='M2', amplitude_m=0.5, amp_ci_lo=0.49, amp_ci_hi=0.51, ref_amplitude_m=0.8,
                     amp_ratio_to_ref=ratio + shift, phase_lag_h_vs_ref=2.0, lag_ci_lo=1.9, lag_ci_hi=2.1, n_hours=8000)
                for src, ratio in (('Hull_Mythuan', 0.9), ('Hull_Cantho', 0.6), ('GTSM_39086_TWL', 0.84)) for yr in (2016, 2018) for w in ('year', '2-4', '8-10')]
        put(base, f'{variant}/harmonics_vs_hull_vungtau.csv', csv_bytes(pd.DataFrame(rows)), files)
        amp = [dict(source=src, kind='k', year=yr, window=w, n_hours=8000, M2_amp_m=.5, S2_amp_m=.2, K1_amp_m=.3, O1_amp_m=.2, mean_daily_range_m=1.0, spring_top20_m=1.5,
                    neap_bottom20_m=.6, mean_level_m=0.1, spring_over_neap=2.5) for src in ('Hull_Mythuan', 'Hull_Vungtau') for yr in (2016, 2018) for w in ('year', 'dry Feb-Apr', 'flood Aug-Oct')]
        put(base, f'{variant}/amplitudes_range_by_source_year_window.csv', csv_bytes(pd.DataFrame(amp)), files)
        put(base, f'{variant}/range_ratio_vs_upstream_discharge.csv', csv_bytes(pd.DataFrame([dict(year=2016, inland_station='Mythuan', n_days=364)])), files)
        put(base, f'{variant}/range_prediction_cross_year.csv', csv_bytes(pd.DataFrame([dict(inland_station='Mythuan', train_year=2016)])), files)
    av = pd.DataFrame([dict(variant=v, station='Mythuan', year=2016, n_days=364, R2_coast_only=.6, R2_coast_plus_lnQ=.8, R2_coast_plus_season=.78, R2_coast_season_lnQ=.79,
                            dR2_lnQ_over_coast=.2, dR2_lnQ_over_coast_and_season=.01, dR2_block_ci_lo=.1, dR2_block_ci_hi=.3, dR2_iid_ci_lo=.15, dR2_iid_ci_hi=.25,
                            resid_lag1_autocorr=.7, n_eff_lag1=60., std_inland_range_m=.3) for v in ('centred25', 'trailing25')])
    put(base, 'published/audit_discharge_range_variants.csv', csv_bytes(av), files)
    ac = pd.DataFrame([dict(variant=v, station='Mythuan', train_year=2016, test_year=2018, MAE_m_coast_only=.15, MAE_m_coast_lnQ=.11) for v in ('centred25', 'trailing25')])
    put(base, 'published/audit_discharge_range_cross_year_variants.csv', csv_bytes(ac), files)
    put(base, 'published/audit_discharge_range_notes.json', json.dumps({'definitions': {'R2': 'x'}, 'q_checks': {}, 'stored_numbers_reproduced': True}).encode(), files)
    (base / 'manifest.json').write_bytes(json.dumps({'files': files}).encode())
    # Hull water level store: 2018-06-01..06-30, ranges known
    idx = pd.date_range('2018-01-01', '2018-12-31 23:00', freq='h')
    t = np.arange(len(idx), dtype=float)
    wl = []
    for st, amp in (('Vungtau', 1.5), ('Mythuan', 1.0), ('Cantho', .6), ('Binhdai', 1.5)):
        wl.append(pd.DataFrame({'station': st, 'time_local_naive': idx, 'wl_m': amp * np.sin(2 * np.pi * t / 12.4206) + 5.0, 'year': 2018}))
    wl = pd.concat(wl)
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode='wb', mtime=0) as g:
        g.write(wl.to_csv(index=False).encode())
    wfiles = []
    put(root / pp.HULL_WL_DIR, 'derived/waterlevel_long.csv.gz', buf.getvalue(), wfiles)
    (root / pp.HULL_WL_DIR / 'manifest.json').write_bytes(json.dumps({'files': wfiles}).encode())
    q = pd.DataFrame({'station': 'TanChau', 'block': 1, 'excel_row': 1, 'time_raw': '', 't': idx, 'q_m3s': 8000 + 4000 * np.sin(2 * np.pi * t / (24 * 365)), 'qflags': ''})
    q.loc[q.index[:5], 'q_m3s'] = -100.0
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode='wb', mtime=0) as g:
        g.write(q.to_csv(index=False).encode())
    qfiles = []
    put(root / pp.HULL_Q_DIR, 'derived/discharge_long_flagged.csv.gz', buf.getvalue(), qfiles)
    (root / pp.HULL_Q_DIR / 'manifest.json').write_bytes(json.dumps({'files': qfiles}).encode())


class PropagationApiTests(unittest.TestCase):
    P = '/api/v1/hydro/tide/'
    URLS = [P + 'options', P + 'harmonics?year=2018', P + 'ranges?year=2018', P + 'series?year=2018&start=2018-06-01&end=2018-06-05&stations=Vungtau,Mythuan',
            P + 'discharge-relation', P + 'discharge-daily?station=Mythuan&year=2018', P + 'discharge-summary?year=2018']

    def setUp(self):
        for fn in (hp._read_checked, hp._manifest_index, pp._wl, pp._q):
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

    def login(self, role=Role.INSPECTOR):
        app.dependency_overrides[read_optional_user] = lambda: AuthenticatedUser('t', 't', 'T', role)

    def test_authorization_and_missing_store(self):
        for url in self.URLS[1:]:
            self.assertEqual(self.client.get(url).status_code, 503, url)          # no store, no fallback
        build(self.root)
        for fn in (hp._read_checked, hp._manifest_index, pp._wl, pp._q):
            fn.cache_clear()
        for url in self.URLS:
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_options_hide_positions_and_state_the_limits(self):
        self.login()
        o = self.client.get(self.URLS[0]).json()
        self.assertTrue(all(s['position'] == 'UNVERIFIED_NOT_SHOWN' for s in o['stations']))
        self.assertFalse(any('lon' in s or 'lat' in s for s in o['stations']))
        text = ' '.join(o['caveats'])
        for phrase in ('UTC+7 là giả thuyết', 'UHSLC', 'Tọa độ', 'Datum', 'Bình Đại và Bến Trại', 'không phải thời gian vận chuyển', 'không diễn giải là dòng ngược', 'không phải mô hình dự báo'):
            self.assertIn(phrase, text)
        dep = {s['id']: s for s in o['stations']}
        self.assertFalse(dep['Binhdai']['independent']); self.assertFalse(dep['Bentrai']['independent'])
        self.assertEqual(o['mode'], 'RETROSPECTIVE_RESEARCH_NOT_OPERATIONAL_FORECAST')

    def test_harmonics_filter_by_year_season_and_keep_both_clock_variants_separate(self):
        build(self.root); self.login()
        pub = self.client.get(self.P + 'harmonics?year=2016&season=flood&variant=published').json()
        hyp = self.client.get(self.P + 'harmonics?year=2016&season=flood&variant=utc7').json()
        self.assertEqual({r['source'] for r in pub['rows']}, {'Hull_Mythuan', 'Hull_Cantho', 'GTSM_39086_TWL'})
        self.assertEqual(len(pub['rows']), 3)
        mt = lambda b: next(r for r in b['rows'] if r['station'] == 'Mythuan')['amp_ratio_to_ref']
        self.assertAlmostEqual(mt(pub), 0.9); self.assertAlmostEqual(mt(hyp), 1.4)    # the variants are separate tables, never mixed
        self.assertIn('GIẢ THUYẾT', hyp['variant_label']); self.assertNotIn('GIẢ THUYẾT', pub['variant_label'])
        self.assertTrue(any(r['kind'] == 'Mô hình GTSM' for r in pub['rows']))
        self.assertIn('không phải thời gian vận chuyển', pub['definitions']['phase_lag_h'])
        self.assertEqual(self.client.get(self.P + 'harmonics?year=2017').status_code, 422)
        self.assertEqual(self.client.get(self.P + 'harmonics?year=2016&season=spring').status_code, 422)
        self.assertEqual(self.client.get(self.P + 'harmonics?year=2016&variant=utc8').status_code, 422)

    def test_series_refuses_dependent_stations_long_windows_and_shifts_only_for_hypothesis(self):
        build(self.root); self.login()
        base = self.P + 'series?year=2018&start=2018-06-01&end=2018-06-05&stations='
        self.assertEqual(self.client.get(base + 'Binhdai,Bentrai').status_code, 422)
        both = self.client.get(base + 'Vungtau,Binhdai,Mythuan').json()
        self.assertEqual(sorted(both['stations']), ['Mythuan', 'Vungtau'])           # the dependent copy is dropped, not plotted
        self.assertEqual(self.client.get(self.P + 'series?year=2018&start=2018-01-01&end=2018-06-05&stations=Vungtau').status_code, 422)
        self.assertEqual(self.client.get(self.P + 'series?year=2018&start=2018-06-01&end=2018-06-05&stations=Zzz').status_code, 422)
        hyp = self.client.get(base + 'Vungtau&variant=utc7').json()
        pub = self.client.get(base + 'Vungtau').json()
        v = pub['stations']['Vungtau']['values_m']; h = hyp['stations']['Vungtau']['values_m']
        self.assertAlmostEqual(h[0], v[7], places=3)           # hypothesis re-labels the clock by 7 h
        self.assertIn('naive', pub['clock'])

    def test_discharge_daily_and_summary_keep_sign_convention_unclaimed(self):
        build(self.root); self.login()
        d = self.client.get(self.P + 'discharge-daily?station=Mythuan&year=2018').json()
        self.assertGreater(d['n_days'], 300)
        it = d['items'][100]
        self.assertAlmostEqual(it['ln_q'], round(float(np.log(it['q_m3s'])), 3), places=2)
        self.assertGreater(it['q_m3s'], 0)                    # ln is taken on the smoothed daily value
        self.assertEqual(self.client.get(self.P + 'discharge-daily?station=Binhdai&year=2018').status_code, 422)
        s = self.client.get(self.P + 'discharge-summary?year=2018').json()
        jan = next(r for r in s['rows'] if r['month'] == 1)
        self.assertEqual(jan['negative_hours'], 5)
        self.assertIn('không được diễn giải là dòng ngược', s['sign_note'])

    def test_discharge_relation_exposes_season_control_and_block_ci(self):
        build(self.root); self.login()
        r = self.client.get(self.P + 'discharge-relation').json()
        row = r['in_sample'][0]
        for key in ('R2_coast_only', 'R2_coast_plus_lnQ', 'dR2_lnQ_over_coast_and_season', 'dR2_block_ci_lo', 'resid_lag1_autocorr', 'n_eff_lag1'):
            self.assertIn(key, row)
        self.assertTrue(all(x['variant'] == 'centred25' for x in r['in_sample']))
        self.assertTrue(r['stored_numbers_reproduced'])
        self.assertIn('không phải độ chính xác dự báo', ' '.join(r['reading']))


if __name__ == '__main__':
    unittest.main()
