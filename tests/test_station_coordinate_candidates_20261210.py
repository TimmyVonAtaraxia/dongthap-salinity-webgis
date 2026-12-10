import csv
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CSV = ROOT / 'data/metadata/stations/station_coordinate_candidates_20261210/candidates.csv'


class CoordinateCandidatesTests(unittest.TestCase):
    def test_candidates_stay_unapproved_and_unused(self):
        rows = list(csv.DictReader(CSV.open(encoding='utf-8')))
        self.assertEqual(len(rows), 6)
        self.assertEqual({r['review_state'] for r in rows}, {'PENDING_OWNER_REVIEW'})
        self.assertEqual({r['coordinate_quality'] for r in rows}, {'APPROXIMATE'})
        for r in rows:
            self.assertAlmostEqual(float(r['distance_km_check']), float(r['distance_km_reported']), delta=0.05)
        hits = subprocess.run(['git', 'grep', '-l', 'station_coordinate_candidates_20261210', '--', 'backend', 'frontend/src'],
                              cwd=ROOT, capture_output=True, text=True).stdout.strip()
        self.assertEqual(hits, '')


if __name__ == '__main__':
    unittest.main()
