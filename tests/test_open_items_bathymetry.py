"""Geometry and vertical-reference guards for Task 2."""
import unittest

from scripts.open_items.find_riverbed_bathymetry import clip_points, validate_vertical_reference


class BathymetryTests(unittest.TestCase):
    def test_bbox_clip(self):
        rows = [
            {"lon": 106.5, "lat": 10.2, "z_m": -5},
            {"lon": 105.9, "lat": 10.2, "z_m": -6},
            {"lon": 106.5, "lat": 10.7, "z_m": -7},
        ]
        self.assertEqual(clip_points(rows), [rows[0]])

    def test_depth_sign_recorded(self):
        with self.assertRaises(ValueError):
            validate_vertical_reference({"depth_sign": "", "vertical_datum": "unknown"})
        self.assertTrue(validate_vertical_reference({
            "depth_sign": "positive_down", "vertical_datum": "MSL", "z_definition": "surveyed_depth_m"
        }))


if __name__ == "__main__":
    unittest.main()
