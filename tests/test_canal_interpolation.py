"""Plan 16/12, việc 11: salinity carried along the canal network."""
import math
import unittest

import numpy as np

from backend.domain.canal_interpolation import CanalGraph


def line(n, start=0.0, sea=10.0):
    """A straight canal of n nodes 1 km apart, every node equally far from the sea."""
    nodes = [(start + i, 0.0) for i in range(n)]
    edges = [(i, i + 1) for i in range(n - 1)]
    return CanalGraph(np.array(nodes), np.array(edges), np.ones(n - 1), np.full(n, sea))


class CanalInterpolationTests(unittest.TestCase):
    def test_station_keeps_its_reading_and_nothing_is_negative(self):
        z = line(5).estimate({0: 9.0, 4: 0.0}, min_stations=2)
        self.assertAlmostEqual(z[0], 9.0)
        self.assertAlmostEqual(z[4], 0.0)
        self.assertTrue((z >= 0).all())

    def test_between_two_stations_the_square_root_is_linear_along_the_canal(self):
        z = line(5).estimate({0: 1.0, 4: 9.0}, min_stations=2)
        np.testing.assert_allclose(np.sqrt(z), [1, 1.5, 2, 2.5, 3])

    def test_canals_that_do_not_connect_do_not_affect_each_other(self):
        nodes = np.array([(0, 0), (1, 0), (2, 0), (0, .01), (1, .01), (2, .01)])
        edges = np.array([(0, 1), (1, 2), (3, 4), (4, 5)])
        graph = CanalGraph(nodes, edges, np.ones(4), np.full(6, 10.0))
        z = graph.estimate({0: 4.0, 2: 4.0}, min_stations=2)
        self.assertTrue(np.isfinite(z[:3]).all())
        self.assertTrue(np.isnan(z[3:]).all(), 'no station on that canal means no value, not zero')

    def test_too_far_from_a_station_has_no_value(self):
        z = line(30).estimate({0: 4.0, 1: 4.0}, min_stations=2, max_km=20)
        self.assertTrue(np.isfinite(z[21]))
        self.assertTrue(np.isnan(z[22:]).all())

    def test_too_few_stations_gives_no_values(self):
        self.assertTrue(np.isnan(line(5).estimate({0: 4.0, 4: 1.0})).all())

    def test_nearer_the_sea_is_saltier_and_the_trend_never_reverses(self):
        sea = np.array([0., 10, 20, 30, 40, 50, 60])
        nodes = np.array([(i, 0.0) for i in range(7)])
        graph = CanalGraph(nodes, np.array([(i, i + 1) for i in range(6)]), np.ones(6), sea)
        a, b = graph.trend([0, 1, 2, 3, 4], [16.0, 9.0, 4.0, 1.0, 0.0])
        self.assertLess(b, 0)
        self.assertEqual(graph.trend([0, 1, 2, 3, 4], [0.0, 1.0, 4.0, 9.0, 16.0])[1], 0.0)

    def test_snap_refuses_a_station_far_from_every_canal(self):
        graph = CanalGraph(np.array([(106.0, 10.3), (106.01, 10.3)]), np.array([(0, 1)]), np.array([1.1]), np.zeros(2))
        self.assertEqual(graph.snap(106.0001, 10.3), 0)
        self.assertIsNone(graph.snap(106.2, 10.5))

    def test_three_mouth_ridge_and_schur_match_full_estimate(self):
        from backend.domain.canal_interpolation import solve_schur, solve_schur_loo

        # Two branches meeting at an inland junction (node 4): branch A salty (mouth 0), branch B fresh (mouth 1)
        nodes = [(0.0 + i * 0.01, 0.4) for i in range(5)] + [(0.04, 0.2 + i * 0.01) for i in range(5)]
        edges = [(0, 1), (1, 2), (2, 3), (3, 4), (4, 9), (5, 6), (6, 7), (7, 8), (8, 9)]
        sea = np.array([5, 15, 25, 35, 45, 5, 15, 25, 35, 45], dtype=float)
        # Mouth distances [soai_rap, cua_tieu, cua_dai]
        d3 = np.array([
            [5, 60, 80], [15, 65, 85], [25, 70, 90], [35, 75, 95], [45, 45, 90],
            [60, 5, 50], [65, 15, 55], [70, 25, 60], [75, 35, 65], [50, 40, 70],
        ], dtype=float)
        graph = CanalGraph(np.array(nodes), np.array(edges), np.ones(len(edges)), sea, d3)
        obs = {0: 10.0, 1: 6.0, 2: 3.0, 5: 2.0, 6: 0.5, 7: 0.0}
        full = graph.estimate(obs, max_km=100.0, min_stations=3)
        op = graph.schur_operator([0, 1, 2, 4, 5, 6, 7, 8, 9])
        schur = solve_schur(op, obs, min_stations=3)
        for node_idx in (4, 8, 9):
            self.assertAlmostEqual(schur[node_idx], float(full[node_idx]), places=6)
        self.assertLess(schur[8], 1.0)
        loo = solve_schur_loo(op, {**obs, 8: 0.0}, 8, min_stations=3)
        self.assertAlmostEqual(loo, schur[8], places=6)


if __name__ == '__main__':
    unittest.main()
