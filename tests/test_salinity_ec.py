import math
import unittest

import gsw
import pandas as pd

from scripts.utilities import salinity_ec


class SalinityECTests(unittest.TestCase):
    def test_linear_conversion_preserves_zero_and_rejects_invalid_numbers(self):
        for salinity, expected in [(0, 0), (0.0064, 1), (4, 625), (35, 5468.75)]:
            with self.subTest(salinity=salinity):
                self.assertAlmostEqual(salinity_ec.ec_from_salinity(salinity), expected)
        for invalid in [-0.1, math.nan, math.inf]:
            self.assertTrue(math.isnan(salinity_ec.ec_from_salinity(invalid)))

    def test_pss78_at_25_c_round_trips_practical_salinity(self):
        self.assertTrue(5250 < salinity_ec.pss78_ec25(35) < 5350)
        for salinity in (0.5, 4, 19.3):
            conductivity = salinity_ec.pss78_ec25(salinity)
            self.assertAlmostEqual(float(gsw.SP_from_C(conductivity / 100, 25, 0)), salinity, places=4)
        self.assertTrue(math.isnan(salinity_ec.pss78_ec25(42.1)))

    def test_frame_preserves_rows_and_rejects_censored_and_wrong_unit_values(self):
        frame = pd.DataFrame({
            "value": [4, -1, None, 2, 0, "<0,1", "-", "10,20", math.inf],
            "unit": ["g/L", "g/L", "g/L", "mg/L", "PSS", "g/L", "g/L", "g/L", "g/L"],
        })
        original = frame.copy(deep=True)
        accepted, rejected = salinity_ec.convert_frame(frame)
        self.assertEqual(len(accepted), 3)
        for result, expected in zip(accepted.ec_mS_m, [625, 0, 1593.75]):
            self.assertAlmostEqual(result, expected)
        self.assertEqual(list(rejected.reject_reason), [
            "NEGATIVE", "MISSING_VALUE", "UNIT_NOT_CONVERTIBLE",
            "MISSING_VALUE", "MISSING_VALUE", "MISSING_VALUE",
        ])
        self.assertEqual(len(accepted) + len(rejected), len(frame))
        pd.testing.assert_frame_equal(frame, original)
