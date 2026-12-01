"""Tests for the independent acceptance database (WP C).

Unit tests run without PostgreSQL. Database tests run only when ACC_DB_DSN points to a
database named dongthap_gis_acc with migrations 42-44 applied; they work inside a
transaction that is always rolled back.
"""
import csv
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import struct
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
SQL = ROOT / "sql"


def _load(name, relative):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


acc = _load("load_acceptance", "scripts/db/load_acceptance.py")
locked = _load("check_locked_assets", "scripts/spatial/check_locked_assets.py")

LOCATION_FIELDS = ["location_id", "canonical_station", "scope_source_ids", "scope_station_ids",
                   "scope_aggregations", "lat", "lon", "location_kind", "coordinate_quality",
                   "uncertainty_m", "uncertainty_basis", "review_state", "link_status", "link_evidence",
                   "anchor_eligibility", "evidence", "reason", "constraints", "supersedes"]


def location_row(**overrides):
    row = dict(location_id="LOC_MY_THO_MRC", canonical_station="MY_THO", scope_source_ids="mrc_raw",
               scope_station_ids="MRC_019805", scope_aggregations="", lat="10.35912163",
               lon="106.3529997", location_kind="MRC_PORTAL_POINT", coordinate_quality="VERIFIED",
               uncertainty_m="300", uncertainty_basis="portal metadata", review_state="APPROVED",
               link_status="VERIFIED", link_evidence="MRC code 019805", anchor_eligibility="STRICT",
               evidence="inventory.json", reason="", constraints="", supersedes="")
    row.update(overrides)
    return row


class GuardTests(unittest.TestCase):
    def test_only_acceptance_database_is_accepted(self):
        acc.guard_target("dongthap_gis_acc")
        for name in ("dongthap_gis", "DONGTHAP_GIS_ACC", "", "postgres", "dongthap_gis_acc2", None):
            with self.assertRaises(acc.GuardError, msg=name):
                acc.guard_target(name)

    def test_migrations_and_down_files_are_guarded_and_grant_nothing_to_writer(self):
        names = ["42_station_master_acc", "43_station_observation_acc", "44_river_links_views_acc"]
        for name in names:
            for path in (SQL / f"{name}.sql", SQL / f"{name}_down.sql"):
                text = path.read_text(encoding="utf-8")
                self.assertIn("current_database() <> 'dongthap_gis_acc'", text, path.name)
                self.assertNotRegex(text, r"(?i)grant[^;]*webgis_writer", path.name)
                self.assertNotRegex(text, r"(?i)(insert\s+into|update|delete\s+from)\s+public\.source_dataset",
                                    path.name)
                self.assertNotRegex(text, r"(?i)alter\s+table\s+(public\.)?(irrigation_gate|"
                                          r"conductivity_observation|measurement_site|source_dataset)", path.name)

    def test_reader_only_gets_select_on_views(self):
        text = "\n".join((SQL / f"{n}.sql").read_text(encoding="utf-8") for n in
                         ["42_station_master_acc", "43_station_observation_acc", "44_river_links_views_acc"])
        grants = re.findall(r"(?is)grant\s+(.*?)\s+on\s+(.*?)\s+to\s+(\w+)", text)
        self.assertTrue(grants)
        for privilege, objects, role in grants:
            self.assertEqual(role.lower(), "webgis_reader")
            self.assertEqual(privilege.strip().upper(), "SELECT")
            for obj in objects.split(","):
                self.assertRegex(obj.strip(), r"^dss_reference\.v_", obj)


class ConversionTests(unittest.TestCase):
    def test_mrc_conductivity_is_kept_as_recorded(self):
        out = acc.conversion_fields(is_mrc=True, source_value="12.2", source_unit="mS/m", ec_ms_m=12.2)
        self.assertFalse(out["is_converted"])
        self.assertEqual(out["original_parameter"], "conductivity")
        self.assertEqual(out["original_unit"], "mS/m")
        self.assertAlmostEqual(out["original_value"], 12.2)
        self.assertEqual(out["original_value_status"], "SOURCE_ROW")
        self.assertIsNone(out["conversion_factor"])
        self.assertEqual(out["conversion_rule"], "NONE")

    def test_salinity_keeps_source_value_and_flags_conversion(self):
        out = acc.conversion_fields(is_mrc=False, source_value="6,52", source_unit="g/L", ec_ms_m=6.52 / 0.0064)
        self.assertTrue(out["is_converted"])
        self.assertEqual(out["original_parameter"], "salinity")
        self.assertAlmostEqual(out["original_value"], 6.52)
        self.assertEqual(out["original_unit"], "g/L")
        self.assertAlmostEqual(out["conversion_factor"], 0.0064)
        self.assertEqual(out["conversion_rule"], "EC_MS_M = SALINITY / 0.0064")
        self.assertEqual(out["original_value_status"], "SOURCE_ROW")

    def test_permille_unit_is_preserved(self):
        out = acc.conversion_fields(is_mrc=False, source_value="0.1", source_unit="‰", ec_ms_m=0.1 / 0.0064)
        self.assertEqual(out["original_unit"], "‰")
        self.assertTrue(out["is_converted"])

    def test_missing_source_value_is_recovered_by_inverse_conversion_and_flagged(self):
        out = acc.conversion_fields(is_mrc=False, source_value=None, source_unit=None, ec_ms_m=1018.75)
        self.assertEqual(out["original_value_status"], "RECOVERED_INVERSE_CONVERSION")
        self.assertAlmostEqual(out["original_value"], 6.52)
        self.assertEqual(out["original_unit"], "g/L")

    def test_source_value_that_disagrees_with_unified_ec_is_rejected(self):
        with self.assertRaises(ValueError):
            acc.conversion_fields(is_mrc=False, source_value="7.0", source_unit="g/L", ec_ms_m=6.52 / 0.0064)

    def test_recover_original(self):
        self.assertAlmostEqual(acc.recover_original(1018.75), 6.52)


class SourceRowTests(unittest.TestCase):
    def test_source_station_code(self):
        self.assertEqual(acc.source_station_code("mrc_raw", {"Station Code": "019805"}), "MRC_019805")
        self.assertEqual(acc.source_station_code("new_data_search_20261029", {"station_code": "ST_TIEN_VAMKENH"}),
                         "ST_TIEN_VAMKENH")
        self.assertEqual(acc.source_station_code("odm_salinity_20261129", {"station_id": "ODM_CAU_NOI"}),
                         "ODM_CAU_NOI")

    def test_time_fields(self):
        out = acc.time_fields("2026-05-29", "03:10")
        self.assertEqual(out["time_precision"], "local_clock_utc7")
        self.assertEqual(out["observation_time"].isoformat(), "2026-05-29T03:10:00+07:00")
        self.assertEqual(str(out["observation_date"]), "2026-05-29")
        out = acc.time_fields("2026-05-29", "")
        self.assertEqual(out["time_precision"], "date_only")
        self.assertIsNone(out["observation_time"])

    def test_available_at(self):
        self.assertEqual(acc.available_at_fields("unknown", None), (None, "unknown", None))
        value, status, raw = acc.available_at_fields("2026-06-01 07:53:12.0", "site_createdDate_timezone_unknown")
        self.assertEqual(status, "timezone_unknown")
        self.assertEqual(value.isoformat(), "2026-06-01T07:53:12+07:00")
        self.assertEqual(raw, "2026-06-01 07:53:12.0")
        value, status, _ = acc.available_at_fields("2026-03-10T15:30:00+07:00", "known")
        self.assertEqual(status, "known")
        self.assertEqual(value.isoformat(), "2026-03-10T15:30:00+07:00")

    def test_idempotency_key_and_duplicates(self):
        rows = [dict(source_file="a.csv", source_row=2), dict(source_file="a.csv", source_row=3)]
        self.assertEqual(acc.idempotency_key(7, rows[0]), (7, "a.csv", 2))
        self.assertEqual(acc.duplicate_keys(1, rows), [])
        self.assertEqual(acc.duplicate_keys(1, rows + [rows[0]]), [(1, "a.csv", 2)])


class LocationTests(unittest.TestCase):
    def _parse(self, rows):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "station_location_v3.csv"
            with path.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=LOCATION_FIELDS)
                writer.writeheader()
                writer.writerows(rows)
            return acc.parse_location_csv(path)

    def test_valid_rows_and_scope_lists(self):
        valid, invalid = self._parse([location_row(scope_source_ids="mrc_raw;mrc_inventory_20261129")])
        self.assertEqual(invalid, [])
        self.assertEqual(valid[0]["scope_source_ids"], ["mrc_raw", "mrc_inventory_20261129"])
        self.assertEqual(valid[0]["scope_aggregations"], [])
        self.assertAlmostEqual(valid[0]["lat"], 10.35912163)

    def test_invalid_rows_carry_reasons(self):
        rows = [location_row(location_id="A", coordinate_quality="APPROXIMATE"),
                location_row(location_id="B", lat="", lon=""),
                location_row(location_id="C", coordinate_quality="GOOD"),
                location_row(location_id="D", lat="10.3", lon=""),
                location_row(location_id="E", lat="95", lon="106"),
                location_row(location_id="F", lat="", lon="", coordinate_quality="PENDING",
                             anchor_eligibility="RESEARCH_IF_APPROVED")]
        valid, invalid = self._parse(rows)
        self.assertEqual(valid, [])
        reasons = {item["location_id"]: item["reason"] for item in invalid}
        self.assertIn("STRICT_REQUIRES_VERIFIED", reasons["A"])
        self.assertIn("ELIGIBLE_WITHOUT_COORDINATE", reasons["B"])
        self.assertIn("BAD_COORDINATE_QUALITY", reasons["C"])
        self.assertIn("LAT_LON_PAIR", reasons["D"])
        self.assertIn("COORDINATE_RANGE", reasons["E"])
        self.assertIn("ELIGIBLE_WITHOUT_COORDINATE", reasons["F"])

    def test_pending_without_coordinate_is_valid_with_none(self):
        valid, invalid = self._parse([location_row(location_id="P", lat="", lon="", coordinate_quality="PENDING",
                                                   anchor_eligibility="NONE", review_state="PENDING")])
        self.assertEqual(invalid, [])
        self.assertIsNone(valid[0]["lat"])

    def test_content_hash_is_stable_and_sensitive(self):
        valid, _ = self._parse([location_row()])
        again, _ = self._parse([location_row()])
        changed, _ = self._parse([location_row(uncertainty_m="500")])
        self.assertEqual(valid[0]["content_sha256"], again[0]["content_sha256"])
        self.assertNotEqual(valid[0]["content_sha256"], changed[0]["content_sha256"])

    def test_scope_matching(self):
        loc = dict(canonical_station="MY_THO", scope_source_ids=["mrc_raw"], scope_station_ids=["MRC_019805"],
                   scope_aggregations=[])
        obs = dict(station="MY_THO", source_id="mrc_raw", source_station_code="MRC_019805", aggregation="sample")
        self.assertTrue(acc.location_matches(loc, obs))
        self.assertFalse(acc.location_matches(loc, dict(obs, source_id="odm_salinity_20261129")))
        self.assertFalse(acc.location_matches(loc, dict(obs, source_station_code="ZENODO_MY_THO")))
        self.assertFalse(acc.location_matches(loc, dict(obs, station="MY_THUAN")))
        open_scope = dict(loc, scope_source_ids=[], scope_station_ids=[], scope_aggregations=["tidal_peak_am"])
        self.assertFalse(acc.location_matches(open_scope, obs))
        self.assertTrue(acc.location_matches(open_scope, dict(obs, aggregation="tidal_peak_am")))

    def test_anchor_policy_strict_vs_research(self):
        strict = dict(lat=10.3, lon=106.5, coordinate_quality="VERIFIED", review_state="APPROVED",
                      anchor_eligibility="STRICT", link_status="VERIFIED")
        self.assertEqual(acc.anchor_policies(strict, "VERIFIED"), {"STRICT", "RESEARCH"})
        # An unproven link between the scoped source codes and the station blocks STRICT only.
        self.assertEqual(acc.anchor_policies(dict(strict, link_status="UNVERIFIED"), "VERIFIED"), {"RESEARCH"})
        self.assertEqual(acc.anchor_policies(dict(strict, link_status="REJECTED"), "VERIFIED"), set())
        self.assertTrue(acc.has_eligible_coordinate(strict))
        self.assertFalse(acc.has_eligible_coordinate(dict(strict, review_state="PENDING")))
        self.assertEqual(acc.anchor_policies(strict, "PROVISIONAL"), {"RESEARCH"})
        self.assertEqual(acc.anchor_policies(strict, "REJECTED"), set())
        self.assertEqual(acc.anchor_policies(strict, None), set())
        research = dict(strict, coordinate_quality="APPROXIMATE", anchor_eligibility="RESEARCH_IF_APPROVED")
        self.assertEqual(acc.anchor_policies(research, "VERIFIED"), {"RESEARCH"})
        self.assertEqual(acc.anchor_policies(dict(research, review_state="PENDING"), "VERIFIED"), set())
        self.assertEqual(acc.anchor_policies(dict(strict, anchor_eligibility="NONE"), "VERIFIED"), set())
        self.assertEqual(acc.anchor_policies(dict(strict, lat=None, lon=None), "VERIFIED"), set())


class TypedValueTests(unittest.TestCase):
    def test_single_and_repeated_values(self):
        self.assertEqual(acc.typed_value([5.0]), (5.0, False))
        self.assertEqual(acc.typed_value([5.0, 5.0]), (5.0, False))

    def test_distinct_values_are_flagged_not_maxed(self):
        self.assertEqual(acc.typed_value([5.0, 9.0]), (None, True))

    def test_daily_max_two_peaks(self):
        self.assertEqual(acc.daily_max_2peaks([3.0], [4.5]), (4.5, "COMPLETE"))
        self.assertEqual(acc.daily_max_2peaks([3.0], []), (None, "MISSING_PM"))
        self.assertEqual(acc.daily_max_2peaks([], [3.0]), (None, "MISSING_AM"))
        self.assertEqual(acc.daily_max_2peaks([3.0, 6.0], [4.0]), (None, "MULTI_VALUE_PEAK"))


class AliasTests(unittest.TestCase):
    def test_unverified_proposals_are_not_merged(self):
        stations = ["CAU_TAN_AN", "TAN_AN", "VAM_KENH"]
        def n_groups(proposals):
            return len(set(acc.physical_groups(stations, proposals).values()))

        self.assertEqual(n_groups([]), 3)
        self.assertEqual(n_groups([("CAU_TAN_AN", "TAN_AN", "UNVERIFIED")]), 3)
        self.assertEqual(n_groups([("CAU_TAN_AN", "TAN_AN", "REJECTED")]), 3)
        groups = acc.physical_groups(stations, [("CAU_TAN_AN", "TAN_AN", "VERIFIED")])
        self.assertEqual(len(set(groups.values())), 2)
        self.assertEqual(groups["TAN_AN"], groups["CAU_TAN_AN"])

    def test_alias_table_rejects_one_code_for_two_stations(self):
        pairs = [("TG_A", "A"), ("TG_A", "A"), ("TG_B", "A")]
        self.assertEqual(acc.build_aliases(pairs), {"TG_A": "A", "TG_B": "A"})
        with self.assertRaises(ValueError):
            acc.build_aliases(pairs + [("TG_A", "B")])


class AccountingTests(unittest.TestCase):
    def test_uncoordinated_rows(self):
        rows = [dict(station="A"), dict(station="A"), dict(station="B"), dict(station="C")]
        self.assertEqual(acc.uncoordinated(rows, {"B"}), (3, 2))

    def test_mythuan_reconciliation(self):
        multisite = [dict(date="2014-12-15", value=20.0, source_row=2),
                     dict(date="2015-01-15", value=30.0, source_row=3),
                     dict(date="2015-02-15", value=31.0, source_row=4)]
        unified = [dict(date="2015-01-15", value=30.0), dict(date="2015-02-15", value=31.0)]
        result = acc.reconcile_mythuan(multisite, unified)
        self.assertTrue(result["ok"])
        self.assertEqual(result["overlap_matched"], 2)
        self.assertEqual([r["source_row"] for r in result["to_load"]], [2])
        bad = acc.reconcile_mythuan(multisite, [dict(date="2015-01-15", value=30.5), unified[1]])
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["overlap_mismatched"], 1)
        missing = acc.reconcile_mythuan(multisite, unified[:1])
        self.assertFalse(missing["ok"])


class GpkgTests(unittest.TestCase):
    def test_blob_to_wkb_with_and_without_envelope(self):
        wkb = struct.pack("<BIIdddd", 1, 2, 2, 106.0, 10.0, 106.1, 10.1)
        plain = b"GP" + bytes([0, 0b00000001]) + struct.pack("<i", 4326) + wkb
        envelope = b"GP" + bytes([0, 0b00000011]) + struct.pack("<i", 4326) + struct.pack("<4d", 1, 2, 3, 4) + wkb
        self.assertEqual(acc.gpkg_to_wkb(plain), wkb)
        self.assertEqual(acc.gpkg_to_wkb(envelope), wkb)
        with self.assertRaises(ValueError):
            acc.gpkg_to_wkb(b"XX" + plain[2:])


class LockedAssetTests(unittest.TestCase):
    def test_compare_detects_changes_and_accepts_append_only_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "runs").mkdir()
            (root / "a.json").write_text("{}", encoding="utf-8")
            (root / "runs" / "m.joblib").write_bytes(b"model")
            log = root / "log.csv"
            log.write_text("h1\nrow1\n", encoding="utf-8")
            spec = dict(files=[str(root / "a.json")], trees=[str(root / "runs")], append_only=[str(log)])
            first = locked.snapshot(spec)
            self.assertEqual(locked.compare(first, locked.snapshot(spec))["status"], "UNCHANGED")
            with log.open("a", encoding="utf-8") as stream:
                stream.write("row2\n")
            self.assertEqual(locked.compare(first, locked.snapshot(spec))["status"], "UNCHANGED")
            (root / "runs" / "m.joblib").write_bytes(b"model2")
            result = locked.compare(first, locked.snapshot(spec))
            self.assertEqual(result["status"], "CHANGED")
            self.assertIn(str(root / "runs" / "m.joblib"), result["changed"])
            log.write_text("h1\nrowX\nrow2\n", encoding="utf-8")
            result = locked.compare(first, locked.snapshot(spec))
            self.assertIn(str(log), result["changed"])

    def test_missing_and_new_files_are_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "t").mkdir()
            (root / "t" / "x").write_text("1", encoding="utf-8")
            spec = dict(files=[str(root / "missing.json")], trees=[str(root / "t")], append_only=[])
            first = locked.snapshot(spec)
            self.assertEqual(first["files"][str(root / "missing.json")], None)
            (root / "t" / "y").write_text("2", encoding="utf-8")
            result = locked.compare(first, locked.snapshot(spec))
            self.assertEqual(result["status"], "CHANGED")
            self.assertIn(str(root / "t" / "y"), result["added"])


class FakeCursor:
    def __init__(self, rows):
        self.rows, self.calls = rows, []
        self.description = [type("C", (), {"name": n})() for n in
                            ("observation_date", "value_type", "route_code", "canonical_station", "lat", "lon",
                             "value_ec_ms_m", "any_converted", "coordinate_quality", "river_link_status")]

    def execute(self, sql, params=None):
        self.calls.append((sql, params))

    def fetchall(self):
        return self.rows

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeConnection:
    def __init__(self, rows):
        self.cur = FakeCursor(rows)

    def cursor(self):
        return self.cur


class AcceptanceRepositoryTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(ROOT))
        from backend.repositories import acceptance as repo

        self.repo = repo

    def test_policy_selects_whitelisted_view_and_params_are_bound(self):
        conn = FakeConnection([("2026-03-01", "at_07h", "CUA_TIEU_AXIS", "VAM_KENH", 10.27, 106.73, 900.0, True,
                                "VERIFIED", "VERIFIED")])
        out = self.repo.fetch_anchors(conn, "2026-03-01", "at_07h", "CUA_TIEU_AXIS", "STRICT")
        sql, params = conn.cur.calls[0]
        self.assertIn("dss_reference.v_daily_anchor_strict", sql)
        self.assertEqual(params, ("2026-03-01", "at_07h", "CUA_TIEU_AXIS", "CUA_TIEU_AXIS"))
        self.assertEqual(out["type"], "FeatureCollection")
        feature = out["features"][0]
        self.assertEqual(feature["geometry"], {"type": "Point", "coordinates": [106.73, 10.27]})
        self.assertTrue(feature["properties"]["any_converted"])
        self.assertEqual(out["policy"], "STRICT")
        self.repo.fetch_anchors(conn, "2026-03-01", "at_07h", None, "RESEARCH")
        self.assertIn("dss_reference.v_daily_anchor_research", conn.cur.calls[1][0])

    def test_bad_inputs_are_rejected(self):
        conn = FakeConnection([])
        for args in (("2026-3-1", "at_07h", None, "STRICT"), ("2026-03-01", "x;drop", None, "STRICT"),
                     ("2026-03-01", "at_07h", None, "ANY"), ("2026-03-01", "at_07h", "bad route!", "STRICT")):
            with self.assertRaises(ValueError, msg=args):
                self.repo.fetch_anchors(conn, *args)
        self.assertEqual(conn.cur.calls, [])

    def test_acceptance_connection_refuses_other_databases(self):
        with self.assertRaises(RuntimeError):
            self.repo.check_database_name("dongthap_gis")
        self.repo.check_database_name("dongthap_gis_acc")


class AcceptanceApiTests(unittest.TestCase):
    def setUp(self):
        sys.path.insert(0, str(ROOT))
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from backend.api import acceptance as api

        self.api = api
        app = FastAPI()
        app.include_router(api.router, prefix="/api/v1")
        self.rows = [("2026-01-17", "tidal_peak_am", "CUA_TIEU_AXIS", "VAM_KENH", 10.27, 106.73, 2390.6, True,
                      "VERIFIED", "VERIFIED")]
        app.dependency_overrides[api.acceptance_connection] = lambda: FakeConnection(self.rows)
        self.client = TestClient(app)

    def test_anchor_endpoint_returns_geojson(self):
        response = self.client.get("/api/v1/acceptance/anchors",
                                   params=dict(date="2026-01-17", type="tidal_peak_am", route="CUA_TIEU_AXIS"))
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["policy"], "STRICT")
        self.assertEqual(body["features"][0]["properties"]["canonical_station"], "VAM_KENH")

    def test_invalid_parameters_are_422(self):
        for params in (dict(date="17/01/2026", type="tidal_peak_am"), dict(date="2026-01-17", type="max"),
                       dict(date="2026-01-17", type="at_07h", policy="ALL")):
            self.assertEqual(self.client.get("/api/v1/acceptance/anchors", params=params).status_code, 422, params)


DSN = os.environ.get("ACC_DB_DSN")


@unittest.skipUnless(DSN, "ACC_DB_DSN is not set")
class DatabaseTests(unittest.TestCase):
    """Run inside one transaction per test; everything is rolled back."""

    def setUp(self):
        import psycopg

        self.conn = psycopg.connect(DSN, autocommit=False)
        self.cur = self.conn.cursor()
        self.assertEqual(self.q("SELECT current_database()")[0][0], "dongthap_gis_acc")

    def tearDown(self):
        self.conn.rollback()
        self.conn.close()

    def q(self, sql, params=None):
        self.cur.execute(sql, params)
        return self.cur.fetchall() if self.cur.description else []

    def seed(self, frozen=False):
        digest = hashlib.sha256(os.urandom(16)).hexdigest()
        dv = self.q("""INSERT INTO dss_reference.dataset_version(dataset_code, source_kind, path, sha256, row_count,
                       manifest, frozen) VALUES (%s,'TEST','test.csv',%s,0,'{}'::jsonb,%s)
                       RETURNING dataset_version_id""", ("TEST_" + digest[:12], digest, frozen))[0][0]
        self.q("""INSERT INTO dss_reference.observation_source(source_id, source_name, data_type)
                  VALUES ('test_src','test','REPORTED_BULLETIN') ON CONFLICT DO NOTHING""")
        ids = {}
        for name in ("TEST_A", "TEST_B", "TEST_NOCOORD"):
            ids[name] = self.q("""INSERT INTO dss_reference.station(canonical_station) VALUES (%s)
                                  RETURNING station_id""", (name,))[0][0]
        return dv, ids

    def obs(self, dv, station_id, row, agg, ec, date="2026-03-01", code="TEST_CODE"):
        self.cur.execute(
            """INSERT INTO dss_reference.station_observation(dataset_version_id, source_file, source_row, source_id,
               source_station_code, station_id, unified_station, original_parameter, original_value,
               original_value_status, original_unit, ec_ms_m, conversion_rule, conversion_factor, is_converted,
               aggregation_type, observation_date, time_precision, available_at_status)
               VALUES (%s,'test.csv',%s,'test_src',%s,%s,'X','salinity',%s,'SOURCE_ROW','g/L',%s,
               'EC_MS_M = SALINITY / 0.0064',0.0064,true,%s,%s,'date_only','unknown')
               ON CONFLICT (dataset_version_id, source_file, source_row) DO NOTHING""",
            (dv, row, code, station_id, ec * 0.0064, ec, agg, date))
        return self.cur.rowcount

    def locate(self, station, loc_id, quality="VERIFIED", review="APPROVED", eligibility="STRICT", geom=True):
        point = "ST_SetSRID(ST_MakePoint(106.70, 10.28), 4326)" if geom else "NULL"
        self.q(f"""INSERT INTO dss_reference.station_location(location_id, version, station_id, scope_source_ids,
                   scope_station_ids, scope_aggregations, geom, location_kind, coordinate_quality, review_state,
                   link_status, anchor_eligibility, evidence, content_sha256)
                   SELECT %s, 1, station_id, '{{}}', '{{}}', '{{}}', {point}, 'TEST', %s, %s, 'VERIFIED', %s,
                   'test', md5(%s) || md5(%s) FROM dss_reference.station WHERE canonical_station=%s""",
               (loc_id, quality, review, eligibility, loc_id, loc_id, station))

    def link(self, loc_id, status, method="OWNER_REVIEW", route="TEST_ROUTE"):
        net = self.q("""INSERT INTO dss_reference.river_network_version(network_code, source_path, sha256, n_segments)
                        VALUES (%s,'t.gpkg',md5(%s)||md5(%s),1) ON CONFLICT (network_code)
                        DO UPDATE SET n_segments=1 RETURNING network_version_id""",
                     ("TEST_NET", "n", "n"))[0][0]
        seg = self.q("""INSERT INTO dss_reference.river_segment(network_version_id, grit_fid, geom, length_km)
                        VALUES (%s, 1, ST_GeomFromText('LINESTRING(106.6 10.2, 106.8 10.3)', 4326), 24)
                        ON CONFLICT (network_version_id, grit_fid) DO UPDATE SET length_km=24
                        RETURNING segment_id""", (net,))[0][0]
        self.q("""INSERT INTO dss_reference.station_river_link(location_id, location_version, station_id,
                  network_version_id, segment_id, route_code, offset_km, method, link_status, evidence, reviewed_by)
                  SELECT location_id, version, station_id, %s, %s, %s, 0.1, %s, %s, 'test', 'test_fixture'
                  FROM dss_reference.station_location WHERE location_id=%s""",
               (net, seg, route, method, status, loc_id))

    def test_idempotent_insert(self):
        dv, ids = self.seed()
        self.assertEqual(self.obs(dv, ids["TEST_A"], 2, "at_07h", 100.0), 1)
        self.assertEqual(self.obs(dv, ids["TEST_A"], 2, "at_07h", 100.0), 0)

    def test_frozen_rows_are_immutable(self):
        import psycopg

        # Rows are inserted before the version is frozen; since migration 46 an INSERT into a frozen
        # version is rejected as well (tests/test_db_acceptance_v2.py).
        dv, ids = self.seed()
        self.obs(dv, ids["TEST_A"], 2, "at_07h", 100.0)
        self.q("UPDATE dss_reference.dataset_version SET frozen=true WHERE dataset_version_id=%s", (dv,))
        for statement in ("UPDATE dss_reference.station_observation SET ec_ms_m = 1 WHERE dataset_version_id=%s",
                          "DELETE FROM dss_reference.station_observation WHERE dataset_version_id=%s",
                          "UPDATE dss_reference.dataset_version SET frozen=false WHERE dataset_version_id=%s"):
            self.cur.execute("SAVEPOINT s")
            with self.assertRaises(psycopg.Error, msg=statement):
                self.cur.execute(statement, (dv,))
            self.cur.execute("ROLLBACK TO SAVEPOINT s")

    def test_multi_value_group_is_flagged_not_maxed(self):
        dv, ids = self.seed()
        self.obs(dv, ids["TEST_A"], 2, "at_07h", 100.0)
        self.obs(dv, ids["TEST_A"], 3, "at_07h", 250.0)
        rows = self.q("""SELECT value_ec_ms_m, multi_value, n_values FROM dss_reference.v_observation_typed
                         WHERE station_id=%s AND value_type='at_07h'""", (ids["TEST_A"],))
        self.assertEqual(rows, [(None, True, 2)])

    def test_daily_max_2peaks_needs_both_peaks(self):
        dv, ids = self.seed()
        self.obs(dv, ids["TEST_A"], 2, "tidal_peak_am", 100.0)
        self.obs(dv, ids["TEST_A"], 3, "tidal_peak_pm", 160.0)
        self.obs(dv, ids["TEST_B"], 4, "tidal_peak_am", 90.0)
        rows = self.q("""SELECT station_id, value_ec_ms_m FROM dss_reference.v_observation_typed
                         WHERE station_id IN (%s,%s) AND value_type='daily_max_2peaks' ORDER BY station_id""",
                      (ids["TEST_A"], ids["TEST_B"]))
        self.assertEqual(rows, [(ids["TEST_A"], 160.0)])

    def test_uncoordinated_station_is_stored_but_not_an_anchor(self):
        dv, ids = self.seed()
        self.obs(dv, ids["TEST_A"], 2, "at_07h", 100.0)
        self.obs(dv, ids["TEST_NOCOORD"], 3, "at_07h", 120.0)
        self.locate("TEST_A", "TEST_LOC_A")
        self.locate("TEST_NOCOORD", "TEST_LOC_N", quality="PENDING", review="PENDING", eligibility="NONE",
                    geom=False)
        self.link("TEST_LOC_A", "VERIFIED")
        stored = self.q("SELECT count(*) FROM dss_reference.station_observation WHERE station_id=%s",
                        (ids["TEST_NOCOORD"],))[0][0]
        self.assertEqual(stored, 1)
        for view in ("v_daily_anchor_strict", "v_daily_anchor_research"):
            anchors = self.q(f"""SELECT canonical_station FROM dss_reference.{view}
                                 WHERE observation_date='2026-03-01' AND value_type='at_07h'
                                 AND canonical_station LIKE 'TEST_%%'""")
            self.assertEqual(anchors, [("TEST_A",)], view)

    def test_strict_and_research_policies_differ(self):
        dv, ids = self.seed()
        self.obs(dv, ids["TEST_A"], 2, "at_07h", 100.0)
        self.obs(dv, ids["TEST_B"], 3, "at_07h", 120.0)
        self.locate("TEST_A", "TEST_LOC_A")
        self.locate("TEST_B", "TEST_LOC_B", quality="APPROXIMATE", eligibility="RESEARCH_IF_APPROVED")
        self.link("TEST_LOC_A", "VERIFIED")
        self.link("TEST_LOC_B", "PROVISIONAL", method="GEOMETRIC_SNAP")
        query = """SELECT canonical_station FROM dss_reference.{} WHERE observation_date='2026-03-01'
                   AND value_type='at_07h' AND route_code='TEST_ROUTE' ORDER BY 1"""
        self.assertEqual(self.q(query.format("v_daily_anchor_strict")), [("TEST_A",)])
        self.assertEqual(self.q(query.format("v_daily_anchor_research")), [("TEST_A",), ("TEST_B",)])

    def test_geometric_snap_cannot_be_verified(self):
        import psycopg

        dv, ids = self.seed()
        self.locate("TEST_A", "TEST_LOC_A")
        with self.assertRaises(psycopg.Error):
            self.link("TEST_LOC_A", "VERIFIED", method="GEOMETRIC_SNAP")

    def test_alias_proposals_are_not_merged_unless_verified(self):
        dv, ids = self.seed()
        self.q("""INSERT INTO dss_reference.station_merge_proposal(station_id, same_as_station_id, review_status,
                  evidence) VALUES (%s,%s,'UNVERIFIED','name similarity')""", (ids["TEST_B"], ids["TEST_A"]))
        groups = self.q("""SELECT count(DISTINCT physical_group_id) FROM dss_reference.v_station_physical
                           WHERE canonical_station IN ('TEST_A','TEST_B')""")[0][0]
        self.assertEqual(groups, 2)
        self.q("UPDATE dss_reference.station_merge_proposal SET review_status='VERIFIED' WHERE station_id=%s",
               (ids["TEST_B"],))
        groups = self.q("""SELECT count(DISTINCT physical_group_id) FROM dss_reference.v_station_physical
                           WHERE canonical_station IN ('TEST_A','TEST_B')""")[0][0]
        self.assertEqual(groups, 1)

    def test_grants(self):
        rows = self.q("""SELECT c.relname, c.relkind,
                                has_table_privilege('webgis_reader', c.oid, 'SELECT'),
                                has_table_privilege('webgis_writer', c.oid, 'SELECT,INSERT,UPDATE,DELETE')
                         FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                         WHERE n.nspname='dss_reference' AND c.relname IN
                         ('station','station_alias','station_merge_proposal','station_location','dataset_version',
                          'observation_source','station_observation','river_network_version','river_segment',
                          'station_river_link','gate_river_link','gate_code_crosswalk','v_observation_typed',
                          'v_daily_anchor_strict','v_daily_anchor_research','v_daily_anchor_coverage',
                          'v_station_coverage','v_mrc_reconciliation')""")
        self.assertEqual(len(rows), 18)
        for name, kind, reader, writer in rows:
            self.assertFalse(writer, name)
            self.assertEqual(reader, kind == "v", name)


class V3ContractTests(unittest.TestCase):
    """The real station_location_v3 file (owner decision vocabulary) must parse with no invalid row."""
    REAL = Path(__file__).resolve().parents[1] / "data/archive/metadata/station_location_v3_20261201/station_location_v3.csv"

    def test_v3_vocabulary_is_normalised(self):
        self.assertEqual(acc.normalise_v3_vocabulary(dict(review_state="OWNER_APPROVED", link_status="NONE")),
                         dict(review_state="APPROVED", link_status="UNVERIFIED"))
        self.assertEqual(acc.normalise_v3_vocabulary(dict(review_state="PROPOSED_FOR_OWNER", link_status="PROVISIONAL")),
                         dict(review_state="PROPOSED", link_status="PROVISIONAL"))
        self.assertEqual(acc.normalise_v3_vocabulary(dict(review_state="NOT_PROPOSED", link_status="REJECTED")),
                         dict(review_state="PENDING", link_status="REJECTED"))

    def test_real_v3_file_parses_and_only_owner_approved_rows_can_anchor(self):
        if not self.REAL.exists():
            self.skipTest("v3 file not on this machine")
        valid, invalid = acc.parse_location_csv(self.REAL)
        self.assertEqual((len(valid), len(invalid)), (103, 0))
        for row in valid:
            if row["review_state"] != "APPROVED":
                self.assertFalse(acc.has_eligible_coordinate(row), row["location_id"])


if __name__ == "__main__":
    unittest.main()
