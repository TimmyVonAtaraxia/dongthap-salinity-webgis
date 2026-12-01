from contextlib import redirect_stdout
import io
import json
import unittest
from unittest.mock import Mock, patch

from scripts.collection import fetch_gated_sources_20261129 as fetch


class GatedSourceTests(unittest.TestCase):
    def test_default_is_dry_run(self):
        with patch.object(fetch, "execute") as execute, redirect_stdout(io.StringIO()) as output:
            self.assertEqual(fetch.main(["era5", "--start", "2024-01-01", "--end", "2024-12-31"]), 0)
        execute.assert_not_called()
        self.assertEqual(json.loads(output.getvalue())["source"], "era5")

    def test_cmems_bbox_dates(self):
        plan = fetch.build_request("cmems", "2015-01-01", "2024-12-31")
        glorys = plan["requests"][0]["query"]
        self.assertEqual((glorys["minimum_latitude"], glorys["maximum_latitude"]), (9.9, 10.5))
        self.assertEqual((glorys["minimum_longitude"], glorys["maximum_longitude"]), (106.6, 107.1))
        self.assertEqual(glorys["start_datetime"], "2015-01-01")
        self.assertEqual(glorys["end_datetime"], "2024-12-31")
        self.assertEqual(glorys["maximum_depth"], 30)

    def test_era5_split_by_year(self):
        plan = fetch.build_request("era5", "2023-01-01", "2024-12-31")
        batches = plan["requests"]
        self.assertEqual([batch["query"]["year"] for batch in batches], [["2023"], ["2023"], ["2024"], ["2024"]])
        self.assertEqual(batches[0]["query"]["month"], ["01", "02", "03", "04", "05", "06"])
        self.assertEqual(batches[1]["query"]["month"], ["07", "08", "09", "10", "11", "12"])

    def test_provider_cost_limit_is_distinct_from_authorization(self):
        status, _ = fetch.failure_message(RuntimeError("403 Forbidden: cost limits exceeded"))
        self.assertEqual(status, "REQUEST_LIMIT")

    def test_no_secret_printed(self):
        with patch.dict("os.environ", CDSAPI_KEY="SECRET123"), redirect_stdout(io.StringIO()) as output:
            self.assertEqual(fetch.main(["era5"]), 0)
        self.assertNotIn("SECRET123", output.getvalue())

    def test_size_guard(self):
        with patch.object(fetch, "estimate_mb", return_value=501), patch.object(fetch, "execute") as execute:
            with redirect_stdout(io.StringIO()):
                self.assertEqual(fetch.main(["era5", "--execute"]), 2)
        execute.assert_not_called()

    def test_deferred_gtsm_has_no_requests(self):
        plan = fetch.build_request("gtsm", "2015-01-01", "2024-12-31")
        self.assertEqual(plan["requests"], [])
        self.assertIn("2024", plan["reason"])

    def test_glofas_uses_the_start_day_of_the_average(self):
        import numpy as np
        import pandas as pd
        import xarray as xr

        d = xr.Dataset({"avg_dis": (("valid_time", "latitude", "longitude"), [[[200.0]]])},
                       coords={"valid_time": pd.to_datetime(["1985-01-02T00:00"]), "latitude": [12.475], "longitude": [106.025]})
        rows = pd.concat(fetch.extract_series(d, "glofas", np, pd))
        self.assertTrue(rows.date_local.eq("1985-01-01").all())

    def test_glofas_requests_the_catalogue_gap_from_intermediate(self):
        plan = fetch.build_request("glofas", "2024-01-01", "2024-12-31")
        supplement = plan["requests"][-1]
        self.assertEqual(supplement["query"]["product_type"], ["intermediate"])
        self.assertEqual(supplement["query"]["day"], ["31"])
        self.assertEqual(supplement["query"]["month"], ["12"])
        self.assertEqual(fetch.build_request("glofas", "2024-12-31", "2024-12-31")["requests"], [supplement])

    def test_era5_area_series_keeps_the_same_bbox_and_variables(self):
        plan = fetch.era5_area_plan("2015-01-01", "2026-11-23")
        request, = plan["requests"]
        self.assertEqual(request["query"]["area"], fetch.OCEAN_AREA)
        self.assertEqual(request["query"]["variable"], fetch.ERA5_VARIABLES)
        self.assertEqual(request["query"]["date"], "2015-01-01/2026-11-23")
        self.assertLess(fetch.estimate_mb(request), fetch.MAX_FILE_MB)

    def test_batch_queue_reuses_existing_remote_requests(self):
        batches = fetch.build_request("glofas", "2000-01-01", "2002-12-31")["requests"]
        existing = Mock(collection_id=batches[0]["dataset"], status="running", request=batches[0]["query"])
        client = Mock()
        client.client.get_jobs.return_value.request_ids = ["existing"]
        client.client.get_remote.return_value = existing
        with patch.object(fetch, "download", return_value=(None, {})) as download, redirect_stdout(io.StringIO()):
            iterator = fetch.download_batches("glofas", batches, None, client, 2)
            first, _ = next(iterator)
            self.assertEqual(first, batches[0])
            self.assertIs(download.call_args.args[-1], existing)
            self.assertEqual(client.client.submit.call_count, 1)
            list(iterator)
            self.assertEqual(client.client.submit.call_count, 2)
