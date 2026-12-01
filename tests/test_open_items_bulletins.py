"""Tests for Task 1: 2016/2020 salinity bulletin normalization and provenance."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scripts.open_items.collect_bulletins_2016_2020 import (
    EXPECTED_COLUMNS,
    build_wayback_record,
    parse_salinity_cell,
    split_and_write_salinity_csvs,
    _parse_range_midpoint,
    is_verified_station,
    parse_siwrr_pdf,
    mark_historical_probes,
)


class TestOpenItemsBulletins(unittest.TestCase):
    def test_columns_match_existing_bulletins(self) -> None:
        expected = [
            "station_id",
            "station_name",
            "observation_time",
            "time_precision",
            "source_time_text",
            "available_at",
            "available_at_status",
            "aggregation_type",
            "parameter",
            "value",
            "unit",
            "depth_m",
            "data_type",
            "quality_flag",
            "source_id",
            "source_url",
            "bulletin_date",
            "source_row",
            "source_column",
            "raw_cell",
        ]
        self.assertEqual(EXPECTED_COLUMNS, expected)
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            obs_path, fc_path = split_and_write_salinity_csvs(
                [
                    {
                        "station_id": "TG_VAM_KENH",
                        "station_name": "Vàm Kênh",
                        "observation_time": "2020-03-15",
                        "time_precision": "date_only",
                        "source_time_text": "3h10",
                        "available_at": "2020-03-16",
                        "available_at_status": "wayback_capture",
                        "aggregation_type": "tidal_peak",
                        "parameter": "salinity",
                        "value": 10.2,
                        "unit": "g/L",
                        "depth_m": "unknown",
                        "data_type": "REPORTED_BULLETIN",
                        "quality_flag": "SOURCE_REPORTED_PEAK",
                        "source_id": "wayback_thuyloitiengiang",
                        "source_url": "https://web.archive.org/web/20200316080000/http://thuyloitiengiang.vn/web/thuyloitiengiang/chi-tiet-tin-tuc?id=123",
                        "bulletin_date": "2020-03-16",
                        "source_row": 2,
                        "source_column": 3,
                        "raw_cell": "10,20(3h10)",
                        "kind_hint": "thực đo",
                    },
                    {
                        "station_id": "TG_VAM_KENH",
                        "station_name": "Vàm Kênh",
                        "observation_time": "2020-03-20",
                        "time_precision": "date_only",
                        "source_time_text": "",
                        "available_at": "2020-03-16",
                        "available_at_status": "wayback_capture",
                        "aggregation_type": "forecast_max",
                        "parameter": "salinity",
                        "value": 12.5,
                        "unit": "g/L",
                        "depth_m": "unknown",
                        "data_type": "FORECAST",
                        "quality_flag": "SOURCE_FORECAST",
                        "source_id": "wayback_thuyloitiengiang",
                        "source_url": "https://web.archive.org/web/20200316080000/http://thuyloitiengiang.vn/web/thuyloitiengiang/chi-tiet-tin-tuc?id=123",
                        "bulletin_date": "2020-03-16",
                        "source_row": 2,
                        "source_column": 4,
                        "raw_cell": "12,5",
                        "kind_hint": "dự báo",
                    },
                ],
                tmp_path,
            )
            obs_header = obs_path.read_text(encoding="utf-8-sig").splitlines()[0].split(",")
            fc_header = fc_path.read_text(encoding="utf-8-sig").splitlines()[0].split(",")
            self.assertEqual(obs_header, expected)
            self.assertEqual(fc_header, expected)

    def test_observed_forecast_separated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            records = [
                {
                    "station_name": "Mỹ Tho",
                    "observation_time": "2020-03-10",
                    "value": 3.4,
                    "raw_cell": "3,4",
                    "source_url": "https://web.archive.org/web/20200311000000/https://example.vn/a",
                    "kind_hint": "thực đo tuần qua",
                    "quality_flag": "SOURCE_REPORTED_MAX",
                },
                {
                    "station_name": "Mỹ Tho",
                    "observation_time": "2020-03-15",
                    "value": 4.1,
                    "raw_cell": "4,1",
                    "source_url": "https://web.archive.org/web/20200311000000/https://example.vn/a",
                    "kind_hint": "dự báo tuần tới",
                    "quality_flag": "SOURCE_FORECAST",
                },
                {
                    "station_name": "Mỹ Tho",
                    "observation_time": "2020-03-12",
                    "value": 3.8,
                    "raw_cell": "3,8",
                    "source_url": "https://web.archive.org/web/20200311000000/https://example.vn/a",
                    "kind_hint": "độ mặn trạm",
                    "quality_flag": "SOURCE_REPORTED_MAX",
                },
            ]
            obs_path, fc_path = split_and_write_salinity_csvs(records, tmp_path)
            import csv

            with obs_path.open("r", encoding="utf-8-sig", newline="") as f:
                obs_rows = list(csv.DictReader(f))
            with fc_path.open("r", encoding="utf-8-sig", newline="") as f:
                fc_rows = list(csv.DictReader(f))

            self.assertEqual(len(obs_rows), 2)
            self.assertEqual(len(fc_rows), 1)
            self.assertEqual(fc_rows[0]["value"], "4.1")
            ambiguous = [r for r in obs_rows if r["observation_time"] == "2020-03-12"]
            self.assertEqual(len(ambiguous), 1)
            self.assertIn("OBSERVED_FORECAST_AMBIGUOUS", ambiguous[0]["quality_flag"])

    def test_wayback_provenance(self) -> None:
        wb_url = "https://web.archive.org/web/20200315102030/http://thuyloitiengiang.vn/web/thuyloitiengiang/chi-tiet-tin-tuc?id=999"
        rec = build_wayback_record(
            station="Vàm Kênh",
            observed="2020-03-14",
            aggregation="tidal_peak",
            raw_cell="10,20(3h10)",
            wayback_url=wb_url,
            bulletin_date="2020-03-15",
            source_id="wayback_thuyloitiengiang",
            source_row=5,
            source_column=2,
            quality_flag="SOURCE_REPORTED_PEAK",
        )
        self.assertRegex(rec["source_url"], r"/web/\d{14}/")
        self.assertEqual(rec["source_url"], wb_url)
        self.assertEqual(rec["raw_cell"], "10,20(3h10)")

    def test_decimal_comma(self) -> None:
        val, clock = parse_salinity_cell("10,20(3h10)")
        self.assertEqual(val, 10.2)
        self.assertEqual(clock, "3h10")

    def test_forecast_range_is_not_invented_point_value(self) -> None:
        value, flag = _parse_range_midpoint("21-23")
        self.assertIsNone(value)
        self.assertIn("RANGE", flag)

    def test_forecast_station_rejects_prose(self) -> None:
        self.assertTrue(is_verified_station("Hòa Bình"))
        self.assertFalse(is_verified_station("xuất hiện nước ngọt đến hết mùa khô. Giao Long"))
        self.assertFalse(is_verified_station("Vàm"))

    def test_single_month_april_bulletin_forecast_is_kept(self) -> None:
        pdf = Path(__file__).resolve().parents[1] / "data/raw/observations/bulletins_2016_2020_20261129/siwrr/raw/siwrr_369.pdf"
        _, forecasts = parse_siwrr_pdf(pdf.read_bytes(), "https://siwrr.org.vn/source.pdf", "2016-04-25")
        matches = [row for row in forecasts if row["station_id"] == "BINH_DAI"
                   and row["observation_time"] == "2016-05-01" and row["raw_cell"] == "22-24"]
        self.assertEqual(len(matches), 1)
        self.assertIsNone(matches[0]["value"])

    def test_unchecked_portal_probe_is_marked_historical(self) -> None:
        rows = [{"candidate": "Open Development Mekong CKAN salinity search",
                 "found": "2021-2022_only", "archived_via": "live API",
                 "note": "10 matching packages"}]
        result = mark_historical_probes(rows)
        self.assertEqual(result[0]["archived_via"], "prior_probe_not_rechecked")
        self.assertIn("not rechecked", result[0]["note"])


if __name__ == "__main__":
    unittest.main()
