from contextlib import redirect_stdout
import io
import json
import unittest
from unittest.mock import patch

from scripts import fetch_gated_sources_20261129 as fetch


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
