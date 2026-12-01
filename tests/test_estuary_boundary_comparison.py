import math
import unittest

from scripts.evaluation.compare_estuary_boundaries_20261129 import downstream_profile


class BoundaryComparisonTests(unittest.TestCase):
    def test_log_profile_endpoints_and_midpoint(self):
        anchors = [(0, 20), (125, 100), (175, 10000)]
        self.assertAlmostEqual(downstream_profile(125, anchors, True), 100)
        self.assertAlmostEqual(downstream_profile(175, anchors, True), 10000)
        self.assertAlmostEqual(downstream_profile(150, anchors, True), math.sqrt(100 * 10000))
        self.assertEqual(downstream_profile(100, anchors, True), downstream_profile(100, anchors))

    def test_zero_endpoint_preserves_linear_profile(self):
        anchors = [(0, 0), (125, 0), (175, 100)]
        self.assertEqual(downstream_profile(150, anchors, True), 50)
