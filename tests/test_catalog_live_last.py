import os
import tempfile
import unittest
from unittest import mock

from backend.services import station_research


class CatalogLiveLastTest(unittest.TestCase):
    def test_catalogue_shows_newest_day_from_live_store(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, 'live.csv')
            with open(path, 'w', encoding='utf-8') as stream:
                stream.write('station,observation_date,observation_time_local,aggregation,ec_mS_m,source_id\n'
                             'VAM_KENH,2099-01-02,,spot_07h,100,tiengiang\n')
            with mock.patch.dict(os.environ, {'WEBGIS_EC_LIVE_FILE': path}):
                stations = {s['station_id']: s for s in station_research.catalog(False)['stations']}
        self.assertEqual(stations['VAM_KENH']['last'], '2099-01-02')
        self.assertNotEqual(station_research.snapshot()['stations']['VAM_KENH']['last'], '2099-01-02')


if __name__ == '__main__':
    unittest.main()
