"""Display streaks around off-route stations: geometry only, never a value and never on the Tiền chainage."""
import json
import math
import unittest
from pathlib import Path

from backend.services import station_research

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT / 'data/spatial/river_network/station_streaks_20261210'


@unittest.skipUnless((DIR / 'streaks.geojson').is_file(), 'station streaks not built')
class StationStreakTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.catalog = {s['station_id']: s for s in station_research.catalog(True)['stations']}
        cls.features = json.loads((DIR / 'streaks.geojson').read_text(encoding='utf-8'))['features']
        cls.manifest = json.loads((DIR / 'manifest.json').read_text(encoding='utf-8'))

    def test_only_located_off_route_stations_get_a_streak(self):
        with_streak = [s for s in self.catalog.values() if 'streak' in s]
        self.assertTrue(with_streak)
        for s in with_streak:
            self.assertIsNotNone(s['location'], s['station_id'])
            self.assertIsNone(s.get('chainage_km'), s['station_id'])
        for s in self.catalog.values():
            if not s.get('location'):   # DISPLAY_ONLY or no coordinate: never a streak
                self.assertNotIn('streak', s)

    def test_streak_carries_geometry_only(self):
        for s in self.catalog.values():
            if 'streak' in s:
                self.assertEqual(set(s['streak']), {'coordinates', 'station_fraction', 'waterway', 'waterway_name'})

    def test_streak_passes_near_its_station_and_stays_short(self):
        for f in self.features:
            loc = self.catalog[f['properties']['station']]['location']
            kx = math.cos(math.radians(loc['lat'])) * 111.32
            pts = [((x - loc['lon']) * kx, (y - loc['lat']) * 110.574) for x, y in f['geometry']['coordinates']]
            self.assertLessEqual(min(math.hypot(*p) for p in pts), 0.5 + 1e-3, f['id'])
            length = sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))
            self.assertLessEqual(length, 2.0 + 1e-3, f['id'])

    def test_manifest_hash_matches(self):
        import hashlib
        digest = hashlib.sha256((DIR / 'streaks.geojson').read_bytes()).hexdigest()
        self.assertEqual(self.manifest['outputs']['streaks.geojson'], digest)
        source = hashlib.sha256((DIR / self.manifest['source']['path']).read_bytes()).hexdigest()
        self.assertEqual(self.manifest['source']['sha256'], source)


if __name__ == '__main__':
    unittest.main()
