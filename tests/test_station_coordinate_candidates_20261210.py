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

    def test_batch2_only_owner_decisions_are_applied(self):
        rows = list(csv.DictReader(BATCH2.open(encoding='utf-8')))
        self.assertEqual(len(rows), 55)
        approved = {r['station_id'] for r in rows if r['review_state'] == 'OWNER_APPROVED'}
        self.assertEqual(approved, {'APP_MYTHO'})
        stations = {s['station_id']: s for s in station_research.catalog(True)['stations']}
        app, mrc = stations['APP_MYTHO']['location'], stations['MYTHO']['location']
        self.assertEqual((app['lat'], app['lon']), (mrc['lat'], mrc['lon']))
        self.assertEqual(app['coordinate_quality'], 'APPROXIMATE')
        self.assertEqual(mrc['coordinate_quality'], 'VERIFIED')
        for r in rows:
            if r['review_state'] != 'OWNER_APPROVED':
                self.assertIsNone(stations[r['station_id']]['location'], r['station_id'])


if __name__ == '__main__':
    unittest.main()
