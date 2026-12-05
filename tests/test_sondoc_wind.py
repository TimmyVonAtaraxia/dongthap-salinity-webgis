"""Synthetic checks of the wind decomposition used for the Son Doc study: known wind vectors, no real data."""
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts' / 'data_acquisition'))
from sondoc_era5 import SEAWARD_AZIMUTH, wind_variables  # noqa: E402


def vector_from(from_deg, speed=5.0):
    """u, v of a wind that comes FROM `from_deg` (meteorological convention)."""
    a = np.radians(from_deg)
    return np.array([-speed * np.sin(a)]), np.array([-speed * np.cos(a)])


class WindDecomposition(unittest.TestCase):
    def test_wind_from_the_sea_is_onshore_positive(self):
        on, along = wind_variables(*vector_from(117.0), 117.0)
        self.assertAlmostEqual(float(on[0]), 5.0)
        self.assertAlmostEqual(float(along[0]), 0.0)

    def test_wind_from_the_land_is_negative(self):
        on, _ = wind_variables(*vector_from(297.0), 117.0)
        self.assertAlmostEqual(float(on[0]), -5.0)

    def test_equals_projection_on_the_landward_bearing(self):
        # u*sin(theta) + v*cos(theta) with theta = 297 deg, the direction the air moves toward when blowing onshore
        u, v = np.array([-3.0, 2.0, 0.0]), np.array([1.0, -4.0, 6.0])
        theta = np.radians(297.0)
        np.testing.assert_allclose(wind_variables(u, v, 117.0)[0], u * np.sin(theta) + v * np.cos(theta))

    def test_using_117_directly_would_flip_the_sign(self):
        u, v = vector_from(117.0)
        theta = np.radians(117.0)
        self.assertAlmostEqual(float((u * np.sin(theta) + v * np.cos(theta))[0]), -5.0)

    def test_alongshore_positive_toward_north_northeast(self):
        a = np.radians(27.0)
        on, along = wind_variables(np.array([4 * np.sin(a)]), np.array([4 * np.cos(a)]), 117.0)
        self.assertAlmostEqual(float(along[0]), 4.0)
        self.assertAlmostEqual(float(on[0]), 0.0)

    def test_northeast_monsoon_blows_onshore_at_this_coast(self):
        self.assertGreater(float(wind_variables(*vector_from(90.0), SEAWARD_AZIMUTH)[0][0]), 0)
        self.assertLess(float(wind_variables(*vector_from(240.0), SEAWARD_AZIMUTH)[0][0]), 0)


if __name__ == '__main__':
    unittest.main()
