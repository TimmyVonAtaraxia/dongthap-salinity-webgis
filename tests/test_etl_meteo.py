"""Unit and rolled-back DB integration tests for scripts/etl_meteo."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import os
import unittest
from unittest import mock
import uuid

import pandas as pd

from scripts.etl_meteo.load_pg import (
    connect_pg,
    fetch_active_stations,
    finish_etl_run,
    insert_forecast_snapshots,
    start_etl_run,
    upsert_daily_observed,
    upsert_feature_mart,
)
from scripts.etl_meteo.transform import (
    aggregate_hourly_payload,
    build_feature_mart,
    compute_wind_components,
)


def _hourly_day(day_str: str, hours: int = 24, **overrides) -> dict:
    times = [f"{day_str}T{h:02d}:00" for h in range(hours)]
    base = {
        "time": times,
        "precipitation": [1.0] * hours,
        "temperature_2m": [28.0 + (h % 5) for h in range(hours)],
        "relative_humidity_2m": [75.0] * hours,
        "et0_fao_evapotranspiration": [0.2] * hours,
        "shortwave_radiation": [500.0] * hours,
        "pressure_msl": [1010.0] * hours,
        "wind_speed_10m": [4.0] * hours,
        "wind_gusts_10m": [7.0] * hours,
        "wind_direction_10m": [115.0] * hours,
        "vapour_pressure_deficit": [1.2] * hours,
    }
    base.update(overrides)
    return base


class TestTransformAndFeatures(unittest.TestCase):
    def test_wind_components_onshore_vs_offshore(self):
        # Wind FROM 115 deg (ESE, onshore axis) -> u < 0, v > 0, onshore == +speed, dom_deg == 115
        u, v, onshore, dom = compute_wind_components([5.0, 5.0], [115.0, 115.0], onshore_axis_deg=115.0)
        self.assertAlmostEqual(onshore, 5.0, places=6)
        self.assertLess(u, 0.0)
        self.assertAlmostEqual(dom, 115.0, places=6)

        # Wind FROM 295 deg (WNW, opposite onshore axis) -> onshore == -speed
        _, _, offshore, dom_off = compute_wind_components([5.0], [295.0], onshore_axis_deg=115.0)
        self.assertAlmostEqual(offshore, -5.0, places=6)
        self.assertAlmostEqual(dom_off, 295.0, places=6)

    def test_aggregate_valid_partial_and_quarantine(self):
        d1 = _hourly_day("2026-12-01", hours=24)
        d2 = _hourly_day("2026-12-02", hours=18)
        d3 = _hourly_day("2026-12-03", hours=24, precipitation=[-5.0] + [0.0] * 23, relative_humidity_2m=[120.0] * 24)
        combined = {k: d1[k] + d2[k] + d3[k] for k in d1}
        retrieved = datetime(2026, 12, 3, 1, 0, tzinfo=timezone.utc)

        res = aggregate_hourly_payload(
            {"hourly": combined},
            station_code="VAM_KENH",
            onshore_axis_deg=115.0,
            retrieved_at_utc=retrieved,
            server_today_vn=date(2026, 12, 3),
            mode="forecast",
        )
        obs = {r["obs_date"]: r for r in res["observed"]}
        fc = {r["target_date"]: r for r in res["forecasts"]}

        self.assertEqual(obs[date(2026, 12, 1)]["quality_flag"], "VALID")
        self.assertEqual(obs[date(2026, 12, 1)]["hourly_coverage_count"], 24)
        self.assertAlmostEqual(obs[date(2026, 12, 1)]["shortwave_rad_mj_m2"], 24 * 500.0 * 0.0036, places=6)

        self.assertEqual(obs[date(2026, 12, 2)]["quality_flag"], "PARTIAL_HOURS")
        self.assertEqual(obs[date(2026, 12, 2)]["hourly_coverage_count"], 18)

        # Day 2026-12-03 == server_today_vn goes to forecasts and is quarantined for invalid precip & RH
        self.assertIn(date(2026, 12, 3), fc)
        self.assertEqual(fc[date(2026, 12, 3)]["issue_date"], date(2026, 12, 3))
        self.assertEqual(fc[date(2026, 12, 3)]["quality_flag"], "INVALID")
        self.assertIsNone(fc[date(2026, 12, 3)]["precip_sum_mm"])
        self.assertIsNone(fc[date(2026, 12, 3)]["rh_mean_pct"])
        self.assertEqual(res["quarantined"], 1)

    def test_feature_mart_rolling_and_zero_leakage(self):
        start = date(2026, 11, 1)
        obs_rows = []
        for i in range(32):
            d = start + timedelta(days=i)
            # Make day 31 (2026-12-02, the forecast issue_date) have huge rainfall 999.0 to detect any leakage
            precip = 999.0 if d == date(2026, 12, 2) else (2.0 if i % 2 == 0 else 0.0)
            obs_rows.append(
                {
                    "station_code": "VAM_KENH",
                    "source_code": "OPENMETEO_ERA5",
                    "obs_date": d,
                    "precip_sum_mm": precip,
                    "et0_sum_mm": 4.0,
                    "onshore_wind_mean_ms": 2.5,
                    "wind_speed_max_ms": 6.0,
                    "msl_pressure_mean_hpa": 1010.0 + (1.0 if i == 30 else 0.0),
                    "temp_max_c": 32.0,
                    "vpd_mean_kpa": 1.1,
                }
            )
        fc_rows = [
            {
                "station_code": "VAM_KENH",
                "issue_date": date(2026, 12, 2),
                "target_date": date(2026, 12, 2),
                "precip_sum_mm": 1.5,
                "temp_max_c": 33.0,
                "et0_sum_mm": 4.5,
                "wind_speed_max_ms": 5.5,
                "onshore_wind_mean_ms": 3.0,
                "msl_pressure_mean_hpa": 1011.0,
            },
            {
                "station_code": "VAM_KENH",
                "issue_date": date(2026, 12, 2),
                "target_date": date(2026, 12, 3),
                "precip_sum_mm": 2.5,
                "temp_max_c": 33.5,
                "et0_sum_mm": 4.2,
                "wind_speed_max_ms": 6.2,
                "onshore_wind_mean_ms": 3.2,
                "msl_pressure_mean_hpa": 1010.5,
            },
        ]

        mart = build_feature_mart(pd.DataFrame(obs_rows), pd.DataFrame(fc_rows))
        asof = {(r["ref_date"], r["target_date"]): r for r in mart if r["feature_mode"] == "ASOF_FORECAST"}
        hist = {r["target_date"]: r for r in mart if r["feature_mode"] == "OBSERVED_HISTORY"}

        # Day 30 (2026-12-01) has full 30-day history
        self.assertTrue(hist[date(2026, 12, 1)]["is_complete_14d"])
        self.assertAlmostEqual(hist[date(2026, 12, 1)]["precip_sum_30d"], 30.0, places=6)
        self.assertAlmostEqual(hist[date(2026, 12, 1)]["msl_anomaly_7d"], 1.0, places=6)

        # ASOF_FORECAST issued on 2026-12-02 MUST use observed history up to 2026-12-01 only (no 999.0 leak!)
        lead0 = asof[(date(2026, 12, 2), date(2026, 12, 2))]
        lead1 = asof[(date(2026, 12, 2), date(2026, 12, 3))]
        self.assertEqual(lead0["precip_sum_1d"], 2.0)  # value of 2026-12-01 (i=30)
        self.assertAlmostEqual(lead0["fc_precip_sum_to_target_mm"], 1.5, places=6)
        self.assertAlmostEqual(lead1["fc_precip_sum_to_target_mm"], 4.0, places=6)
        self.assertTrue(lead1["is_complete_14d"])


class TestPostgresLoaderRolledBack(unittest.TestCase):
    def test_idempotent_upsert_and_append_only_snapshot(self):
        try:
            # connect_pg loads .env into os.environ; keep that out of later tests in the same process
            with mock.patch.dict(os.environ):
                conn = connect_pg()
        except Exception as exc:
            self.skipTest(f"PostgreSQL unavailable: {exc}")
            return

        with conn:
            conn.autocommit = False
            stations = fetch_active_stations(conn)
            self.assertEqual(len(stations), 9)

            run_id = str(uuid.uuid4())
            start_etl_run(conn, run_id=run_id, source_code="OPENMETEO_FORECAST", run_mode="DAILY_INCREMENTAL", stations_requested=1)

            obs_sample = _hourly_day("2026-11-25", hours=24)
            now = datetime(2026, 11, 26, 0, 0, tzinfo=timezone.utc)
            tr1 = aggregate_hourly_payload(
                {"hourly": obs_sample},
                station_code="VAM_KENH",
                onshore_axis_deg=115.0,
                retrieved_at_utc=now,
                server_today_vn=date(2026, 11, 26),
                mode="era5",
            )
            self.assertEqual(upsert_daily_observed(conn, tr1["observed"], run_id), 1)
            # Re-run same day -> still 1 row
            self.assertEqual(upsert_daily_observed(conn, tr1["observed"], run_id), 1)
            cnt_obs = conn.execute(
                "SELECT count(*) FROM meteo_etl.daily_observed WHERE station_code='VAM_KENH' AND obs_date='2026-11-25' AND source_code='OPENMETEO_ERA5'"
            ).fetchone()[0]
            self.assertEqual(cnt_obs, 1)

            # Forecast snapshot insert twice -> second returns 0 (ON CONFLICT DO NOTHING)
            fc_row = {
                "station_code": "VAM_KENH",
                "source_code": "OPENMETEO_FORECAST",
                "model_name": "best_match",
                "issue_date": date(2026, 11, 26),
                "target_date": date(2026, 11, 27),
                **{k: tr1["observed"][0][k] for k in tr1["observed"][0] if k in (
                    "precip_sum_mm", "temp_mean_c", "temp_max_c", "temp_min_c", "rh_mean_pct",
                    "et0_sum_mm", "shortwave_rad_mj_m2", "msl_pressure_mean_hpa", "msl_pressure_min_hpa",
                    "wind_speed_mean_ms", "wind_speed_max_ms", "wind_gust_max_ms", "wind_dir_dominant_deg",
                    "wind_u_mean_ms", "wind_v_mean_ms", "onshore_wind_mean_ms", "vpd_mean_kpa"
                )},
                "hourly_coverage_count": 24,
                "quality_flag": "VALID",
                "retrieved_at_utc": now,
            }
            self.assertEqual(insert_forecast_snapshots(conn, [fc_row], run_id), 1)
            self.assertEqual(insert_forecast_snapshots(conn, [{**fc_row, "precip_sum_mm": 99.0}], run_id), 0)
            kept = conn.execute(
                "SELECT precip_sum_mm FROM meteo_etl.daily_forecast_snapshot WHERE station_code='VAM_KENH' AND issue_date='2026-11-26' AND target_date='2026-11-27'"
            ).fetchone()[0]
            self.assertAlmostEqual(kept, 24.0, places=6)

            mart = build_feature_mart(pd.DataFrame(tr1["observed"]), pd.DataFrame([fc_row]))
            self.assertGreaterEqual(upsert_feature_mart(conn, mart, run_id), 1)
            finish_etl_run(conn, run_id=run_id, status="SUCCESS", stations_succeeded=1, rows_observed_upserted=1, rows_forecast_inserted=1)
            conn.rollback()


if __name__ == "__main__":
    unittest.main()
