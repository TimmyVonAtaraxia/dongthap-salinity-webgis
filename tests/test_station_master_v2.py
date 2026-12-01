import unittest

from scripts.processing.build_enrichment_metadata_20261129 import stations


class StationMasterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.frame = stations()

    def test_vam_kenh_source_keys_resolve_to_one_station(self):
        aliases = self.frame.set_index("source_station_id").canonical_station
        for key in ("TG_VAM_KENH", "ODM_VAM_KENH", "MRC_985203"):
            self.assertEqual(aliases[key], "VAM_KENH")

    def test_ids_are_unique_short_and_preserve_source_names(self):
        self.assertTrue(self.frame.station_id.is_unique)
        self.assertLessEqual(self.frame.station_id.str.len().max(), 60)
        self.assertTrue(self.frame.original_name.notna().all())

    def test_coordinates_and_mytho_chainage_are_plausible(self):
        located = self.frame.dropna(subset=["latitude", "longitude"])
        self.assertTrue(located.latitude.between(9.0, 11.5).all())
        self.assertTrue(located.longitude.between(104.5, 107.5).all())
        for key in ("VAM_KENH", "RACH_MUONG", "HOA_BINH", "MY_THO"):
            self.assertIn(key, set(located.canonical_station))
        my_tho = located[located.canonical_station.eq("MY_THO")]
        self.assertTrue(my_tho.chainage_km.between(115, 125).all())

    def test_off_axis_stations_do_not_get_tien_chainage(self):
        branches = self.frame[self.frame.canonical_station.isin(["BINH_DAI", "CAU_CHO_GAO"])]
        self.assertTrue(branches.chainage_km.isna().all())
