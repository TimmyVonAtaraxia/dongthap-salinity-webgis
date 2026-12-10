import csv
import subprocess
import unittest
from pathlib import Path

from backend.services import station_research

ROOT = Path(__file__).resolve().parents[1]
CSV = ROOT / 'data/metadata/stations/station_coordinate_candidates_20261210/candidates.csv'
BATCH2 = CSV.with_name('candidates_batch2.csv')
IDS = {'XUAN_HOA', 'CONG_SO_3_ST', 'CONG_SO_1_ST', 'BEN_DO_XUAN_DONG', 'RACH_BANG', 'RACH_VACH'}


class CoordinateCandidatesTests(unittest.TestCase):
    def test_owner_approved_approximate_points(self):
        rows = list(csv.DictReader(CSV.open(encoding='utf-8')))
        self.assertEqual({r['station_id'] for r in rows}, IDS)
        self.assertEqual({r['review_state'] for r in rows}, {'OWNER_APPROVED'})
        self.assertEqual({r['coordinate_quality'] for r in rows}, {'APPROXIMATE'})
        self.assertEqual({r['source'] for r in rows if r['station_id'] == 'XUAN_HOA'}, {'satellite_structure'})
        for r in rows:
            self.assertAlmostEqual(float(r['distance_km_check']), float(r['distance_km_reported']), delta=0.05)

    def test_only_station_research_reads_the_file(self):
        hits = subprocess.run(['git', 'grep', '-l', 'station_coordinate_candidates_20261210', '--', 'backend', 'frontend/src'],
                              cwd=ROOT, capture_output=True, text=True).stdout.split()
        self.assertEqual(hits, ['backend/services/station_research.py'])

    def test_catalogue_gets_points_but_snapshot_and_anchors_do_not(self):
        stations = {s['station_id']: s for s in station_research.catalog(True)['stations']}
        for sid in IDS:
            loc = stations[sid]['location']
            self.assertTrue(loc['overlay'])
            self.assertEqual(loc['coordinate_quality'], 'APPROXIMATE')
            self.assertFalse(stations[sid]['expanded']['eligible'])
        # Rạch Vách keeps its own code; Hòa Bình keeps the verified MRC point
        self.assertEqual(stations['HOA_BINH']['location']['coordinate_quality'], 'VERIFIED')
        self.assertNotIn('overlay', stations['HOA_BINH']['location'])
        base = station_research.base_snapshot()['stations']
        self.assertTrue(all(base[sid]['location'] is None for sid in IDS))

    def test_batch2_owner_decisions(self):
        rows = list(csv.DictReader(BATCH2.open(encoding='utf-8')))
        self.assertEqual(len(rows), 55)
        stations = {s['station_id']: s for s in station_research.catalog(True)['stations']}
        app, mrc = stations['APP_MYTHO']['location'], stations['MYTHO']['location']
        self.assertEqual((app['lat'], app['lon']), (mrc['lat'], mrc['lon']))
        self.assertEqual(mrc['coordinate_quality'], 'VERIFIED')
        for r in rows:
            s = stations[r['station_id']]
            if r['tier'] in ('A', 'B', 'ALIAS') or r['station_id'] == 'APP_MYTHO':
                self.assertEqual((r['review_state'], r['coordinate_quality']), ('OWNER_APPROVED', 'APPROXIMATE'))
                self.assertEqual(s['location']['coordinate_quality'], 'APPROXIMATE', r['station_id'])
                self.assertNotIn('display_location', s)
            elif r['tier'] == 'C':
                self.assertEqual((r['review_state'], r['coordinate_quality']), ('OWNER_APPROVED', 'DISPLAY_ONLY'))
                # never a `location`: distance, chainage, nearest-cell and interpolation code read only `location`
                self.assertIsNone(s['location'], r['station_id'])
                self.assertEqual(s['display_location']['coordinate_quality'], 'DISPLAY_ONLY')
                self.assertFalse(s['expanded']['eligible'])
                self.assertIn('DISPLAY_ONLY_POSITION', s['expanded']['reasons'])
                self.assertIsNone(s.get('chainage_km'))
            else:
                self.assertEqual(r['review_state'], 'NO_CANDIDATE')
                self.assertIsNone(s['location'], r['station_id'])
                self.assertNotIn('display_location', s)
        self.assertEqual(sum(r['tier'] == 'C' for r in rows), 9)
        self.assertEqual(sum(r['review_state'] == 'NO_CANDIDATE' for r in rows), 13)

    def test_display_only_points_stay_out_of_the_snapshot(self):
        base = station_research.base_snapshot()['stations']
        rows = [r for r in csv.DictReader(BATCH2.open(encoding='utf-8')) if r['coordinate_quality'] == 'DISPLAY_ONLY']
        for r in rows:   # MEKONG app buoys are supplement-only stations, absent from the locked snapshot
            station = base.get(r['station_id'], {})
            self.assertIsNone(station.get('location'))
            self.assertNotIn('display_location', station)

if __name__ == '__main__':
    unittest.main()
