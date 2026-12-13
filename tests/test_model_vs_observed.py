import unittest

from backend.services import model_vs_observed as m

ROWS = [
    dict(origin='2026-01-01', target_date='2026-01-02', y='5.0', persistence='3.0', pred='3.5'),
    dict(origin='2026-01-02', target_date='2026-01-03', y='1.0', persistence='1.0', pred='4.5'),
    dict(origin='2026-01-03', target_date='2026-01-04', y='2.0', persistence='', pred='2.1'),
]


class PairStatsTests(unittest.TestCase):
    def test_stats_use_only_pairs_that_have_a_held_value(self):
        stats = m.pair_stats(m.build_pairs(ROWS, {}, internal=True))
        self.assertEqual(stats['n'], 2)
        self.assertAlmostEqual(stats['mae'], 2.5)
        self.assertAlmostEqual(stats['persistence_mae'], 1.0)
        self.assertAlmostEqual(stats['bias'], 1.0)
        self.assertEqual((stats['missed_4'], stats['false_4']), (1, 1))
        self.assertAlmostEqual(stats['share_within_0_5'], 0.0)
        self.assertEqual(m.pair_stats([])['n'], 0)

    def test_guest_sees_public_days_only_and_no_restricted_held_value(self):
        pairs = m.build_pairs(ROWS, {'2026-01-02': 1, '2026-01-03': 1}, internal=False)
        self.assertEqual([p['date'] for p in pairs], ['2026-01-02', '2026-01-03'])
        self.assertIsNone(pairs[0]['persistence'])          # origin 01-01 is not public
        self.assertEqual(pairs[1]['persistence'], 1.0)

    def test_date_window(self):
        pairs = m.build_pairs(ROWS, {}, internal=True, date_from='2026-01-03', date_to='2026-01-03')
        self.assertEqual([p['date'] for p in pairs], ['2026-01-03'])


class ServingRunTests(unittest.TestCase):
    def test_reads_the_serving_run_test_set(self):
        result = m.compare('VAM_KENH', 'h07', 1, internal=True)
        self.assertEqual(result['status'], 'OK')
        self.assertGreater(result['stats']['n'], 30)
        self.assertEqual([row['h'] for row in result['by_horizon']], list(range(1, 8)))
        self.assertGreaterEqual(min(p['date'] for p in result['pairs']), '2025-10-01')
        guest = m.compare('VAM_KENH', 'h07', 1, internal=False)
        self.assertLessEqual(guest['stats']['n'], result['stats']['n'])
        self.assertIsNone(guest['prospective'])


if __name__ == '__main__':
    unittest.main()
