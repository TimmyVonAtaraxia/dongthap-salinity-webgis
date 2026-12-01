import unittest

from scripts.training.calibrate_estuary_boundary_v2_20261129 import boundary_value, calibrate, DRY_MONTHS, score_fixed_boundary


class BoundaryV2Tests(unittest.TestCase):
    def test_current_rule(self):
        self.assertAlmostEqual(boundary_value(100, 20, 3, 6.0, 1.5), 632)
        self.assertAlmostEqual(boundary_value(100, 20, 8, 6.0, 1.5), 182)

    def test_cap_applied(self):
        self.assertEqual(boundary_value(1000, 20, 3, 16, 11), 5468.75)

    def test_json_schema(self):
        config, pairs, metrics = calibrate()
        self.assertTrue({
            "version", "dry_months", "dry_factor", "wet_factor", "upstream_gradient_factor",
            "cap_ec_mS_m", "chainage_km", "calibration_target", "n_pairs", "metrics", "sha256_inputs",
        } <= set(config))
        self.assertEqual(config["dry_months"], DRY_MONTHS)
        self.assertEqual(config["n_pairs"], len(pairs[pairs.station.eq("VAM_KENH")]))
        self.assertGreaterEqual(config["n_pairs"], 1)
        self.assertEqual(set(metrics.method), {"current", "son_doc", "vam_kenh_fit"})

    def test_published_v2_is_scored_at_chainage(self):
        config, _, _ = calibrate()
        self.assertAlmostEqual(config["dry_factor"], 83.5103715762)
        self.assertEqual(config["calibration_source"], "ODM_PERIOD_MAX")
        pairs, scores = score_fixed_boundary(config)
        hoa_binh = scores.set_index("station").loc["HOA_BINH"]
        self.assertEqual(hoa_binh.chainage_km, 157)
        self.assertEqual(hoa_binh.n, 6)
        for station in ("VAM_GIONG", "LONG_HAI", "DONG_TAM"):
            self.assertIn(station, set(scores.station))
        downstream = pairs[pairs.chainage_km.gt(125) & pairs.estuary_v2.gt(pairs.MYTHO)]
        self.assertTrue((downstream.predicted_v2 < downstream.estuary_v2).all())
