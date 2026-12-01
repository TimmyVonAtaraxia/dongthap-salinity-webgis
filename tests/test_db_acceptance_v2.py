"""Tests for the WP C extension (migrations 45-48): tide peak events, frozen-insert guard,
station_location_v4, river structure, table classification and the read-only precheck.

Unit tests run without PostgreSQL. Database tests run only when ACC_DB_DSN points to a database
named dongthap_gis_acc with migrations 42-48 applied; each test works in one transaction that is
always rolled back. RealLoadTests additionally need ACC_EXPECT_REAL_LOAD=1 (set by the private
cluster runner after the loader has applied the real files).
"""
import csv
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import unittest

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
SQL = ROOT / "sql"
SPATIAL = ROOT  # inputs now live in this acceptance worktree
V4_FILE = SPATIAL / "data/archive/metadata/station_location_v4_20261201/station_location_v4.csv"
PEAK_DIR = SPATIAL / "data/derived/ec_peak_events_20261201"
TOPOLOGY_DIR = SPATIAL / "outputs/spatial/topology_review_20261201"
# Same blobs as branch fix/daily-map-strict (worktree TLCN-mapfix removed 01/12/2026); read the tracked copy.
ROUTES_DIR = ROOT / "data/spatial/river_network/routes_v1"
NEW_MIGRATIONS = ["45_tide_peak_events_acc", "46_frozen_insert_guard_acc", "47_station_location_v4_acc",
                  "48_river_structure_acc", "50_route_decision_acc"]
# SHA-256 of the reviewed migrations at commit 02f4492; they must never be edited.
REVIEWED = {
    "41_enrichment_observation_staging.sql": None,
    "42_station_master_acc.sql": None, "42_station_master_acc_down.sql": None,
    "43_station_observation_acc.sql": None, "43_station_observation_acc_down.sql": None,
    "44_river_links_views_acc.sql": None, "44_river_links_views_acc_down.sql": None,
}
REVIEWED_SHA_FILE = ROOT / "tests/fixtures_reviewed_migrations.json"
DAILY_RESEARCH = {"LV3_VAM_KENH__BULLETIN", "LV3_LONG_HAI__CAT", "LV3_VAM_GIONG__GATE", "LV3_TAN_MY_CHANH__CAT"}
# The real load uses station_location_v5 (owner decision 01/12/2026 section 3): Cau Truong Chinh Tri is added.
DAILY_RESEARCH_V5 = DAILY_RESEARCH | {"LV3_CAU_TRUONG_CHINH_TRI__CAT"}


def _load(name, relative):
    spec = importlib.util.spec_from_file_location(name, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


acc = _load("load_acceptance_v2", "scripts/db/load_acceptance.py")


def sql_objects(names):
    """(kind, name) of every CREATE TABLE / VIEW in the given migration files."""
    found = []
    for name in names:
        text = (SQL / f"{name}.sql").read_text(encoding="utf-8")
        for kind, obj in re.findall(r"(?i)create\s+(table|view)\s+dss_reference\.(\w+)", text):
            found.append((kind.lower(), obj))
    return found


class MigrationFileTests(unittest.TestCase):
    def test_new_migrations_exist_with_down_files_and_guard(self):
        for name in NEW_MIGRATIONS:
            for path in (SQL / f"{name}.sql", SQL / f"{name}_down.sql"):
                self.assertTrue(path.exists(), path.name)
                text = path.read_text(encoding="utf-8")
                self.assertIn("current_database() <> 'dongthap_gis_acc'", text, path.name)
                self.assertNotRegex(text, r"(?i)grant[^;]*webgis_writer", path.name)
                self.assertNotRegex(text, r"(?i)(insert\s+into|update|delete\s+from)\s+public\.", path.name)
                self.assertNotRegex(text, r"(?i)alter\s+table\s+(public\.)", path.name)

    def test_reader_only_gets_select_on_new_views(self):
        text = "\n".join((SQL / f"{n}.sql").read_text(encoding="utf-8") for n in NEW_MIGRATIONS)
        grants = re.findall(r"(?is)\bgrant\s+(.*?)\s+on\s+(.*?)\s+to\s+(\w+)", text)
        self.assertTrue(grants)
        for privilege, objects, role in grants:
            self.assertEqual(role.lower(), "webgis_reader")
            self.assertEqual(privilege.strip().upper(), "SELECT")
            for obj in objects.split(","):
                self.assertRegex(obj.strip(), r"^dss_reference\.v_", obj)

    def test_every_new_object_is_revoked_from_application_roles(self):
        for name in NEW_MIGRATIONS:
            text = (SQL / f"{name}.sql").read_text(encoding="utf-8")
            revoked = " ".join(re.findall(r"(?is)revoke\s+all\s+on\s+(.*?)\s+from\s+public,\s*webgis_reader,\s*"
                                          r"webgis_writer", text))
            for kind, obj in sql_objects([name]):
                self.assertIn(f"dss_reference.{obj}", revoked, f"{name}: {obj} not revoked")

    def test_reviewed_migrations_are_unchanged(self):
        recorded = json.loads(REVIEWED_SHA_FILE.read_text(encoding="utf-8"))
        self.assertEqual(sorted(recorded), sorted(REVIEWED))
        for name, digest in recorded.items():
            # Line endings are normalised (core.autocrlf may write CRLF in the working tree).
            actual = hashlib.sha256((SQL / name).read_bytes().replace(b"\r\n", b"\n")).hexdigest()
            self.assertEqual(actual, digest, name)

    def test_event_migration_keeps_raw_text_columns(self):
        text = (SQL / "45_tide_peak_events_acc.sql").read_text(encoding="utf-8")
        for column in ("raw_cell", "peak_time_local_text", "nominal_time_local_text", "created_local_raw",
                       "first_seen_created_raw", "label_phase_reparsed", "parser_aggregation"):
            self.assertIn(column, text)
        for kind in ("FIRST", "REPUBLISH", "REPUBLISH_COLUMN_SHIFT", "CORRECTION", "BLANK_CELL"):
            self.assertIn(f"'{kind}'", text)
        for status in ("COMPLETE", "INCOMPLETE", "INVALID_PAIR_SPACING", "UNDETERMINED", "NOT_EVENT_RESOLVED"):
            self.assertIn(f"'{status}'", text)


class LocationV4Tests(unittest.TestCase):
    def _write(self, rows, fields):
        tmp = tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8", newline="")
        with tmp:
            writer = csv.DictWriter(tmp, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        self.addCleanup(os.unlink, tmp.name)
        return Path(tmp.name)

    def base(self, **overrides):
        row = dict(location_id="LOC_A", canonical_station="VAM_KENH", scope_source_ids="", scope_station_ids="",
                   scope_aggregations="", lat="10.27", lon="106.73", location_kind="BULLETIN_POINT",
                   coordinate_quality="APPROXIMATE", uncertainty_m="500", uncertainty_basis="x",
                   review_state="OWNER_APPROVED", link_status="PROVISIONAL", link_evidence="", anchor_eligibility=
                   "RESEARCH_IF_APPROVED", evidence="e", reason="", constraints="", supersedes="")
        row.update(overrides)
        return row

    def v4(self, **overrides):
        row = self.base(research_use="DAILY_ANCHOR_RESEARCH", route_condition="CUA_TIEU", display_allowed="true",
                        owner_decision="d", derived_from="station_location_v3:abc")
        row.update(overrides)
        return row

    def test_real_v4_file(self):
        if not V4_FILE.exists():
            self.skipTest("v4 file not on this machine")
        self.assertEqual(acc.location_file_kind(V4_FILE), "V4")
        valid, invalid = acc.parse_location_csv(V4_FILE)
        self.assertEqual((len(valid), len(invalid)), (103, 0))
        self.assertEqual(sum(r["review_state"] == "APPROVED" for r in valid), 13)
        approved = [r for r in valid if r["review_state"] == "APPROVED"]
        self.assertEqual(sorted(r["coordinate_quality"] for r in approved).count("VERIFIED"), 5)
        self.assertEqual(sorted(r["coordinate_quality"] for r in approved).count("APPROXIMATE"), 8)
        self.assertEqual(sum(r["anchor_eligibility"] == "STRICT" for r in valid), 0)
        self.assertEqual({r["location_id"] for r in valid if r["research_use"] == "DAILY_ANCHOR_RESEARCH"},
                         DAILY_RESEARCH)
        self.assertIs(next(r for r in valid if r["location_id"] == "LV3_VAM_KENH__BULLETIN")["display_allowed"], True)

    def test_v3_file_kind_and_hash_unchanged(self):
        fields = list(acc.LOCATION_COLUMNS)
        path = self._write([self.base()], fields)
        self.assertEqual(acc.location_file_kind(path), "V3")
        valid, invalid = acc.parse_location_csv(path)
        self.assertEqual(invalid, [])
        self.assertIsNone(valid[0]["research_use"])
        # Hash formula of commit 02f4492: normalised contract columns only.
        expected = acc.normalise_v3_vocabulary({k: self.base()[k] for k in acc.LOCATION_COLUMNS})
        for key in ("coordinate_quality", "review_state", "link_status", "anchor_eligibility"):
            expected[key] = expected[key].upper()
        digest = hashlib.sha256(json.dumps(expected, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        self.assertEqual(valid[0]["content_sha256"], digest)

    def test_v4_hash_differs_from_v3_hash_of_same_contract_row(self):
        v3, _ = acc.parse_location_csv(self._write([self.base()], list(acc.LOCATION_COLUMNS)))
        v4, _ = acc.parse_location_csv(self._write([self.v4()], list(acc.LOCATION_COLUMNS) + acc.V4_COLUMNS))
        self.assertNotEqual(v3[0]["content_sha256"], v4[0]["content_sha256"])

    def test_v4_validation(self):
        fields = list(acc.LOCATION_COLUMNS) + acc.V4_COLUMNS
        rows = [self.v4(location_id="BAD_USE", research_use="ANYTHING"),
                self.v4(location_id="BAD_DISPLAY", display_allowed="maybe"),
                self.v4(location_id="DAILY_NONE", anchor_eligibility="NONE"),
                self.v4(location_id="DAILY_PENDING", review_state="NOT_PROPOSED", anchor_eligibility="NONE",
                        coordinate_quality="PENDING", lat="", lon="")]
        valid, invalid = acc.parse_location_csv(self._write(rows, fields))
        self.assertEqual(valid, [])
        reasons = {i["location_id"]: i["reason"] for i in invalid}
        self.assertIn("BAD_RESEARCH_USE", reasons["BAD_USE"])
        self.assertIn("BAD_DISPLAY_ALLOWED", reasons["BAD_DISPLAY"])
        self.assertIn("DAILY_ANCHOR_REQUIRES_ELIGIBILITY", reasons["DAILY_NONE"])
        self.assertIn("DAILY_ANCHOR_REQUIRES_APPROVAL", reasons["DAILY_PENDING"])

    def test_partial_v4_header_is_rejected(self):
        path = self._write([dict(self.base(), research_use="NONE")], list(acc.LOCATION_COLUMNS) + ["research_use"])
        with self.assertRaises(ValueError):
            acc.parse_location_csv(path)


class FrozenDatasetActionTests(unittest.TestCase):
    def test_new_or_unfrozen_dataset_is_loaded(self):
        self.assertEqual(acc.dataset_action(False, {"rows": 0}, {"rows": 5}), "LOAD")
        self.assertEqual(acc.dataset_action(False, {"rows": 5}, {"rows": 5}), "LOAD")

    def test_frozen_complete_dataset_is_already_loaded(self):
        self.assertEqual(acc.dataset_action(True, {"rows": 5, "events": 2}, {"rows": 5, "events": 2}),
                         "ALREADY_LOADED")

    def test_frozen_incomplete_dataset_is_an_error(self):
        with self.assertRaises(ValueError):
            acc.dataset_action(True, {"rows": 4}, {"rows": 5})


class PeakEventFileTests(unittest.TestCase):
    def test_event_row_parsing(self):
        raw = dict(event_id="1|A|0|3", station="A", source_id="tiengiang_dry_bulletins_20261129",
                   peak_time_local="2025-02-10 03:00", nominal_time_local="2025-02-10 03:00",
                   time_zone="Asia/Ho_Chi_Minh", time_method="M", time_dev_h="1.45", time_status="INFERRED_HIGH",
                   calendar_date="2025-02-10", nominal_date="2025-02-10", value_first_published_g_L="0.42",
                   ec_first_published_mS_m="65.625", first_seen_article="1",
                   first_seen_created_local="2025-02-11 08:59:43.0", value_latest_g_L="0.42",
                   ec_latest_mS_m="65.625", latest_article="1", n_appearances="1", n_revisions="1",
                   n_label_variants="1", flags="")
        out = acc.parse_event_row(raw)
        self.assertEqual(out["peak_time"].isoformat(), "2025-02-10T03:00:00+07:00")
        self.assertEqual(out["peak_time_local_text"], "2025-02-10 03:00")
        self.assertEqual(out["flags"], [])
        self.assertEqual(str(out["calendar_date"]), "2025-02-10")
        unresolved = acc.parse_event_row(dict(raw, peak_time_local="", calendar_date="", time_status="UNRESOLVED",
                                              time_dev_h="9.4", flags="TIME_DEV_GT_6H;BOUNDARY_07H"))
        self.assertIsNone(unresolved["peak_time"])
        self.assertIsNone(unresolved["calendar_date"])
        self.assertEqual(unresolved["flags"], ["TIME_DEV_GT_6H", "BOUNDARY_07H"])
        with self.assertRaises(ValueError):
            acc.parse_event_row(dict(raw, time_status="UNRESOLVED"))
        with self.assertRaises(ValueError):
            acc.parse_event_row(dict(raw, flags="SOMETHING_NEW"))

    def test_appearance_row_keeps_raw_and_blank(self):
        raw = dict(event_id="e", article_id="7", column="2", dup_row="0", station="A", raw_cell="", value_g_L="",
                   clock_min="", created_local="2025-02-11 08:59:43.0", report_date="2025-02-11",
                   label_phase_reparsed="chiều", label_date_reparsed="", parser_aggregation="",
                   parser_label_mismatch="False", observed_salinity_line="", ec_unified_source_row="",
                   ec_unified_aggregation="", ec_unified_observation_date="", link_kind="exact",
                   appearance_kind="BLANK_CELL")
        out = acc.parse_appearance_row(raw)
        self.assertIsNone(out["value_g_l"])
        self.assertEqual(out["raw_cell"], "")
        self.assertEqual(out["created_local_raw"], "2025-02-11 08:59:43.0")
        with self.assertRaises(ValueError):
            acc.parse_appearance_row(dict(raw, appearance_kind="FIRST"))
        with self.assertRaises(ValueError):
            acc.parse_appearance_row(dict(raw, appearance_kind="UNKNOWN"))

    def test_revision_row_correction_of(self):
        base = dict(event_id="e", revision_no="1", article_id="7", created_local="2025-02-11 08:59:43.0",
                    value_g_L="0.2", ec_mS_m="31.25", raw_cell="0,20(7h00)", correction_of_article="",
                    reason="FIRST_PUBLISHED")
        self.assertIsNone(acc.parse_revision_row(base)["correction_of_revision_no"])
        second = acc.parse_revision_row(dict(base, revision_no="2", correction_of_article="7", article_id="9",
                                             reason="SOURCE_REVISION"))
        self.assertEqual(second["correction_of_revision_no"], 1)
        with self.assertRaises(ValueError):
            acc.parse_revision_row(dict(base, revision_no="2"))

    def test_manifest_hash_mismatch_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "a.csv").write_text("x\n1\n", encoding="utf-8")
            manifest = dict(outputs={"data/derived/x/a.csv": "0" * 64})
            with self.assertRaises(ValueError):
                acc.verify_manifest_outputs(d, manifest, ["a.csv"])
            manifest["outputs"]["data/derived/x/a.csv"] = hashlib.sha256((d / "a.csv").read_bytes()).hexdigest()
            acc.verify_manifest_outputs(d, manifest, ["a.csv"])

    def test_real_peak_event_files(self):
        if not PEAK_DIR.exists():
            self.skipTest("peak event dataset not on this machine")
        data = acc.read_peak_events(PEAK_DIR, unified_sha256=None)
        stats = data["stats"]
        self.assertEqual(stats["events"], 6151)
        self.assertEqual(stats["appearances"], 12444)
        self.assertEqual(stats["revisions"], 6179)
        self.assertEqual(stats["daily_labels"], 3334)
        self.assertEqual(stats["daily_status"]["COMPLETE"], 2683)
        self.assertEqual(stats["event_flags"]["AM_PM_DOUBLE_COUNTED"], 309)
        self.assertEqual(stats["appearances_with_unified_row"], 6462)
        self.assertEqual(stats["distinct_unified_rows"], 6462)
        self.assertEqual(stats["appearance_kinds"], {"REPUBLISH": 6188, "FIRST": 6151, "CORRECTION": 70,
                                                     "BLANK_CELL": 33, "REPUBLISH_COLUMN_SHIFT": 2})


class RouteTests(unittest.TestCase):
    def test_parse_membership(self):
        self.assertEqual(acc.parse_membership("CUA_TIEU:MAIN;CUA_DAI:MAIN"),
                         [("CUA_TIEU", "MAIN"), ("CUA_DAI", "MAIN")])
        self.assertEqual(acc.parse_membership("OFF_ROUTE"), [])
        with self.assertRaises(ValueError):
            acc.parse_membership("CUA_TIEU:SIDE")

    def test_resolve_association(self):
        braid = acc.resolve_association([("CUA_TIEU", "BRAID"), ("CUA_DAI", "BRAID")], within_snap=True,
                                        route_systems={"CUA_TIEU": "TIEN", "CUA_DAI": "TIEN"})
        self.assertEqual(braid, dict(resolved_route_code="NONE", connectivity_status="ON_BRAID",
                                     river_system_code="TIEN"))
        main = acc.resolve_association([("CUA_TIEU", "MAIN"), ("CUA_DAI", "MAIN")], within_snap=True,
                                       route_systems={"CUA_TIEU": "TIEN", "CUA_DAI": "TIEN"})
        self.assertEqual(main["resolved_route_code"], "CUA_DAI;CUA_TIEU")
        self.assertEqual(main["connectivity_status"], "ON_ROUTE_MAIN")
        off = acc.resolve_association([], within_snap=True, route_systems={})
        self.assertEqual(off, dict(resolved_route_code="NONE", connectivity_status="OFF_ROUTE",
                                   river_system_code=None))
        far = acc.resolve_association([("CUA_TIEU", "MAIN")], within_snap=False, route_systems={"CUA_TIEU": "TIEN"})
        self.assertEqual(far, dict(resolved_route_code="NONE", connectivity_status="NOT_SNAPPED",
                                   river_system_code=None))

    def test_route_review_status(self):
        self.assertEqual(acc.route_review_status("CUA_TIEU", dict(review_state="APPROVED",
                                                                  route_condition="CUA_TIEU")),
                         "OWNER_ROUTE_CONDITION")
        self.assertEqual(acc.route_review_status("CUA_DAI", dict(review_state="APPROVED",
                                                                 route_condition="CUA_TIEU;CUA_DAI(SHARED_SEGMENT)")),
                         "OWNER_ROUTE_CONDITION")
        self.assertEqual(acc.route_review_status("CUA_DAI", dict(review_state="APPROVED",
                                                                 route_condition="CUA_TIEU")), "NOT_REVIEWED")
        self.assertEqual(acc.route_review_status("CUA_TIEU", dict(review_state="APPROVED",
                                                                  route_condition="PENDING_ROUTE_REVIEW")),
                         "PENDING_OWNER")
        self.assertEqual(acc.route_review_status("CUA_TIEU", dict(review_state="PENDING",
                                                                  route_condition="CUA_TIEU")), "NOT_REVIEWED")

    def test_derive_branches_partition_route_segments(self):
        routes = {"A": dict(line_gids=[1, 2, 3, 4]), "B": dict(line_gids=[9, 3, 4])}
        braids = [dict(route="A", from_node=10, to_node=11, gids=[7, 8]),
                  dict(route="B", from_node=10, to_node=11, gids=[7, 8])]
        branches = acc.derive_branches(routes, braids, system="TIEN")
        by_code = {b["branch_code"]: b for b in branches}
        self.assertEqual(sorted(by_code["SHARED_TRUNK"]["gids"]), [3, 4])
        self.assertEqual(by_code["A_ONLY"]["gids"], [1, 2])
        self.assertEqual(by_code["B_ONLY"]["gids"], [9])
        self.assertEqual(by_code["BRAID_10_11"]["gids"], [7, 8])
        self.assertEqual(by_code["BRAID_10_11"]["branch_kind"], "BRAID")
        all_gids = [g for b in branches for g in b["gids"]]
        self.assertEqual(len(all_gids), len(set(all_gids)))

    def test_real_route_files(self):
        if not (ROUTES_DIR.exists() and TOPOLOGY_DIR.exists()):
            self.skipTest("route artifacts not on this machine")
        data = acc.read_routes(ROUTES_DIR, TOPOLOGY_DIR, network_sha256=None, location_sha256=None)
        self.assertEqual(sorted(data["routes"]), ["CUA_DAI", "CUA_TIEU"])
        self.assertEqual(len(data["routes"]["CUA_TIEU"]["line_gids"]), 12)
        self.assertEqual(len(data["routes"]["CUA_DAI"]["line_gids"]), 14)
        self.assertEqual(len(data["memberships"]), 79)
        ctct = next(m for m in data["memberships"] if m["location_id"] == "LV3_CAU_TRUONG_CHINH_TRI__CAT")
        self.assertEqual(ctct["grit_id"], 330065466)
        self.assertEqual(ctct["routes"], [("CUA_TIEU", "BRAID"), ("CUA_DAI", "BRAID")])


class RepositoryTests(unittest.TestCase):
    def test_repository_never_selects_original_or_recovered_values(self):
        sys.path.insert(0, str(ROOT))
        from backend.repositories import acceptance as repo

        self.assertNotIn("original_value", repo.ANCHOR_SQL)
        self.assertNotIn("recovered", repo.ANCHOR_SQL.lower())
        self.assertEqual(set(repo.VIEWS.values()), {"dss_reference.v_daily_anchor_strict",
                                                    "dss_reference.v_daily_anchor_research"})

    def test_analysis_view_never_labels_recovered_values_as_source(self):
        text = (SQL / "46_frozen_insert_guard_acc.sql").read_text(encoding="utf-8")
        self.assertRegex(text, r"(?s)WHEN o\.original_value_status = 'SOURCE_ROW' THEN o\.original_value END AS "
                               r"source_value")
        self.assertIn("recovered_value_not_source", text)


class ClassificationTests(unittest.TestCase):
    CSV = ROOT / "docs/operations/db_table_classification.csv"
    INVENTORY = SPATIAL / "outputs/spatial/spatial_audit_20261201/db_inventory.csv"
    COLUMNS = ["object_name", "object_type", "schema", "domain", "source_of_truth", "written_by", "read_by",
               "frozen_or_versioned", "keep_deprecate_unknown", "notes"]
    DOMAINS = {"reference/master", "observation", "derived/analysis", "event/provenance", "DSS/gate",
               "security/app", "staging", "cache", "postgis_system"}

    def rows(self):
        with self.CSV.open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream)
            self.assertEqual(reader.fieldnames, self.COLUMNS)
            return list(reader)

    def test_every_inventoried_and_acceptance_object_is_classified(self):
        rows = self.rows()
        keys = [(r["schema"], r["object_name"]) for r in rows]
        self.assertEqual(len(keys), len(set(keys)))
        if self.INVENTORY.exists():
            with self.INVENTORY.open(encoding="utf-8", newline="") as stream:
                inventory = {(r["schema"], r["relation"]) for r in csv.DictReader(stream)}
            self.assertEqual(len(inventory), 51)
            self.assertTrue(inventory <= set(keys), inventory - set(keys))
        names = ["42_station_master_acc", "43_station_observation_acc", "44_river_links_views_acc"] + NEW_MIGRATIONS
        for kind, obj in sql_objects(names):
            self.assertIn(("dss_reference", obj), keys, obj)

    def test_values_are_in_vocabulary(self):
        for r in self.rows():
            self.assertIn(r["domain"], self.DOMAINS, r["object_name"])
            self.assertIn(r["source_of_truth"], {"yes", "no", "UNKNOWN"}, r["object_name"])
            self.assertIn(r["keep_deprecate_unknown"], {"keep", "deprecate", "unknown"}, r["object_name"])
            self.assertIn(r["object_type"], {"table", "view"}, r["object_name"])


class PrecheckAndRunbookTests(unittest.TestCase):
    PRECHECK = ROOT / "scripts/db/acc_precheck_readonly.sql"
    DOC = ROOT / "docs/operations/thiet_ke_csdl_nghiem_thu.md"

    def test_precheck_is_read_only_and_complete(self):
        text = self.PRECHECK.read_text(encoding="utf-8")
        body = re.sub(r"--[^\n]*", "", text)
        self.assertRegex(body, r"(?i)begin\s+(transaction\s+)?(isolation\s+level\s+repeatable\s+read\s+)?read\s+only")
        self.assertNotRegex(body, r"(?i)\b(insert\s+into|update\s+\w|delete\s+from|create\s|alter\s|drop\s|grant\s|"
                                  r"revoke\s|truncate\s|copy\s)")
        for needle in ("has_database_privilege", "pg_has_role", "has_table_privilege", "pg_database_size",
                       "pg_current_snapshot", "pg_current_wal_lsn", "inet_server_port", "current_user"):
            self.assertIn(needle, text)

    def test_runbook_covers_owner_checks(self):
        text = self.DOC.read_text(encoding="utf-8")
        for needle in ("pg_has_role", "has_database_privilege", "has_table_privilege", "pg_database_size",
                       "pg_current_snapshot", "pg_current_wal_lsn", "pgpass", "-W", "08:45", "16:45",
                       "acc_precheck_readonly.sql", "45_tide_peak_events_acc", "48_river_structure_acc",
                       "Get-Acl", "Get-PSDrive"):
            self.assertIn(needle, text)
        self.assertNotRegex(text, r"(?i)PGPASSWORD\s*=")


DSN = os.environ.get("ACC_DB_DSN")


@unittest.skipUnless(DSN, "ACC_DB_DSN is not set")
class DatabaseV2Tests(unittest.TestCase):
    """Inside one transaction per test; everything is rolled back."""

    def setUp(self):
        import psycopg

        self.psycopg = psycopg
        self.conn = psycopg.connect(DSN, autocommit=False)
        self.cur = self.conn.cursor()
        self.assertEqual(self.q("SELECT current_database()")[0][0], "dongthap_gis_acc")

    def tearDown(self):
        self.conn.rollback()
        self.conn.close()

    def q(self, sql, params=None):
        self.cur.execute(sql, params)
        return self.cur.fetchall() if self.cur.description else []

    def raises(self, sql, params=None):
        self.cur.execute("SAVEPOINT s")
        with self.assertRaises(self.psycopg.Error, msg=sql):
            self.cur.execute(sql, params)
        self.cur.execute("ROLLBACK TO SAVEPOINT s")

    def dataset(self, kind="EC_UNIFIED", frozen=False):
        digest = hashlib.sha256(os.urandom(16)).hexdigest()
        return self.q("""INSERT INTO dss_reference.dataset_version(dataset_code, source_kind, path, sha256, row_count,
                         manifest, frozen) VALUES (%s,%s,'t.csv',%s,0,'{}'::jsonb,%s) RETURNING dataset_version_id""",
                      ("T2_" + digest[:12], kind, digest, frozen))[0][0]

    def station(self, name):
        return self.q("INSERT INTO dss_reference.station(canonical_station) VALUES (%s) RETURNING station_id",
                      (name,))[0][0]

    def source(self, source_id="t2_src", data_type="REPORTED_BULLETIN"):
        self.q("""INSERT INTO dss_reference.observation_source(source_id, source_name, data_type)
                  VALUES (%s,'t',%s) ON CONFLICT DO NOTHING""", (source_id, data_type))
        return source_id

    def obs(self, dv, station_id, row, agg="tidal_peak_am", ec=100.0, day="2026-03-01", status="SOURCE_ROW",
            source_id="t2_src"):
        return self.q("""INSERT INTO dss_reference.station_observation(dataset_version_id, source_file, source_row,
                         source_id, source_station_code, station_id, unified_station, original_parameter,
                         original_value, original_value_status, original_unit, ec_ms_m, conversion_rule,
                         conversion_factor, is_converted, aggregation_type, observation_date, time_precision,
                         available_at_status)
                         VALUES (%s,'t.csv',%s,%s,'C',%s,'X','salinity',%s,%s,'g/L',%s,'EC_MS_M = SALINITY / 0.0064',
                                 0.0064,true,%s,%s,'date_only','unknown') RETURNING observation_id""",
                      (dv, row, source_id, station_id, ec * 0.0064, status, ec, agg, day))[0][0]

    def freeze(self, dv):
        self.q("UPDATE dss_reference.dataset_version SET frozen=true WHERE dataset_version_id=%s", (dv,))

    def event(self, dv, station_id, event_id="E1", source_id="t2_src", status="INFERRED_HIGH",
              peak="2026-03-01 03:00+07", day="2026-03-01", ec=100.0, flags="{}", n_rev=1):
        self.q("""INSERT INTO dss_reference.tide_peak_event(dataset_version_id, event_id, station_id,
                  source_station_label, source_id, peak_time, peak_time_local_text, nominal_time,
                  nominal_time_local_text, time_zone, time_method, time_dev_h, time_status, calendar_date,
                  nominal_date, value_first_published_g_l, ec_first_published_ms_m, first_seen_article,
                  first_seen_created_local, first_seen_created_raw, value_latest_g_l, ec_latest_ms_m, latest_article,
                  n_appearances, n_revisions, n_label_variants, flags)
                  VALUES (%s,%s,%s,'S',%s,%s::timestamptz,%s,%s::timestamptz,%s,'Asia/Ho_Chi_Minh','M',1,%s,%s,%s,
                          %s,%s,'7','2026-03-02 08:00:00','2026-03-02 08:00:00.0',%s,%s,'7',1,%s,1,%s::text[])""",
               (dv, event_id, station_id, source_id, peak, (peak or "")[:16] or None, peak, (peak or "")[:16] or None,
                status, day, day, ec * 0.0064, ec, ec * 0.0064, ec, n_rev, flags))

    def appearance(self, dv, event_id, article, kind, value=0.64, observation_id=None, source_row=None,
                   agg=None, day=None, column=2):
        self.q("""INSERT INTO dss_reference.event_appearance(dataset_version_id, event_id, article_id, bulletin_column,
                  dup_row, source_station_label, raw_cell, value_g_l, clock_min, created_local, created_local_raw,
                  report_date, label_phase_reparsed, label_date_reparsed, parser_aggregation, parser_label_mismatch,
                  observed_salinity_line, ec_unified_source_row, ec_unified_aggregation, ec_unified_observation_date,
                  observation_id, link_kind, appearance_kind)
                  VALUES (%s,%s,%s,%s,0,'S',%s,%s,180,'2026-03-02 08:00:00','2026-03-02 08:00:00.0','2026-03-02',
                          'sáng','2026-03-01','tidal_peak_sáng',false,%s,%s,%s,%s,%s,'x',%s)""",
               (dv, event_id, article, column, "" if value is None else f"{value}(3h00)", value, source_row,
                source_row, agg, day, observation_id, kind))

    # -------------------------------------------------------------- frozen datasets
    def test_insert_into_frozen_observation_dataset_is_rejected(self):
        dv = self.dataset()
        station = self.station("T2_A")
        self.source()
        self.obs(dv, station, 2)
        self.freeze(dv)
        self.raises("""INSERT INTO dss_reference.station_observation(dataset_version_id, source_file, source_row,
                       source_id, source_station_code, station_id, unified_station, original_parameter, original_value,
                       original_value_status, original_unit, ec_ms_m, conversion_rule, conversion_factor, is_converted,
                       aggregation_type, observation_date, time_precision, available_at_status)
                       SELECT dataset_version_id, source_file, 99, source_id, source_station_code, station_id,
                       unified_station, original_parameter, original_value, original_value_status, original_unit,
                       ec_ms_m, conversion_rule, conversion_factor, is_converted, aggregation_type, observation_date,
                       time_precision, available_at_status FROM dss_reference.station_observation
                       WHERE dataset_version_id=%s""", (dv,))
        # ON CONFLICT DO NOTHING does not bypass the guard either.
        self.raises("""INSERT INTO dss_reference.station_observation(dataset_version_id, source_file, source_row,
                       source_id, source_station_code, station_id, unified_station, original_parameter, original_value,
                       original_value_status, original_unit, ec_ms_m, conversion_rule, conversion_factor, is_converted,
                       aggregation_type, observation_date, time_precision, available_at_status)
                       SELECT dataset_version_id, source_file, source_row, source_id, source_station_code, station_id,
                       unified_station, original_parameter, original_value, original_value_status, original_unit,
                       ec_ms_m, conversion_rule, conversion_factor, is_converted, aggregation_type, observation_date,
                       time_precision, available_at_status FROM dss_reference.station_observation
                       WHERE dataset_version_id=%s ON CONFLICT DO NOTHING""", (dv,))

    def test_frozen_event_tables_reject_insert_update_delete(self):
        ev_dv = self.dataset(kind="TIDE_PEAK_EVENTS")
        station = self.station("T2_EV")
        self.source()
        self.event(ev_dv, station)
        self.appearance(ev_dv, "E1", "7", "FIRST")
        self.freeze(ev_dv)
        self.raises("UPDATE dss_reference.tide_peak_event SET ec_latest_ms_m = 1 WHERE dataset_version_id=%s", (ev_dv,))
        self.raises("DELETE FROM dss_reference.event_appearance WHERE dataset_version_id=%s", (ev_dv,))
        cur = self.conn.cursor()
        cur.execute("SAVEPOINT s")
        with self.assertRaises(self.psycopg.Error):
            self.event(ev_dv, station, event_id="E2")
        cur.execute("ROLLBACK TO SAVEPOINT s")
        self.raises("TRUNCATE dss_reference.daily_peak_label_event")

    def test_loader_rerun_on_frozen_version_is_a_no_op(self):
        dv = self.dataset()
        station = self.station("T2_NOOP")
        self.source()
        self.obs(dv, station, 2)
        self.freeze(dv)
        result = acc.load_observation_dataset(self.cur, dv, frozen=True, rows=[dict(source_row=2)],
                                              station_ids={}, expected_rows=1)
        self.assertEqual(result["status"], "ALREADY_LOADED")
        self.assertEqual(result["inserted"], 0)

    # -------------------------------------------------------------- recovered values
    def test_recovered_value_is_never_a_verified_source_value(self):
        dv = self.dataset(kind="EC_UNIFIED")
        station = self.station("T2_REC")
        self.source()
        ok = self.obs(dv, station, 2, status="SOURCE_ROW", ec=100.0)
        rec = self.obs(dv, station, 3, status="RECOVERED_INVERSE_CONVERSION", ec=200.0, agg="at_07h")
        rows = dict((r[0], r[1:]) for r in self.q(
            """SELECT observation_id, value_is_verified_source, source_value::float8, recovered_value_not_source::float8
               FROM dss_reference.v_observation_analysis WHERE observation_id IN (%s,%s)""", (ok, rec)))
        self.assertEqual(rows[ok][0], True)
        self.assertAlmostEqual(rows[ok][1], 0.64)
        self.assertIsNone(rows[ok][2])
        self.assertEqual(rows[rec][0], False)
        self.assertIsNone(rows[rec][1])
        self.assertAlmostEqual(rows[rec][2], 1.28)

    def test_analysis_view_flags_mrc_double_count(self):
        dv1, dv2 = self.dataset(kind="EC_UNIFIED"), self.dataset(kind="MRC_SUPPLEMENT")
        station = self.station("T2_MRC")
        self.source("t2_mrc", "OBSERVED_MRC")
        self.obs(dv1, station, 2, agg="sample", ec=50.0, source_id="t2_mrc")
        self.assertEqual(self.q("""SELECT count(*) FROM dss_reference.v_observation_analysis_mrc_duplicates
                                   WHERE canonical_station='T2_MRC'""")[0][0], 0)
        self.obs(dv2, station, 2, agg="sample", ec=50.0, source_id="t2_mrc")
        self.assertEqual(self.q("""SELECT count(*) FROM dss_reference.v_observation_analysis_mrc_duplicates
                                   WHERE canonical_station='T2_MRC'""")[0][0], 1)

    # -------------------------------------------------------------- events
    def test_republication_and_correction_are_distinguishable(self):
        udv, edv = self.dataset(kind="EC_UNIFIED"), self.dataset(kind="TIDE_PEAK_EVENTS")
        station = self.station("T2_REP")
        self.source()
        o1 = self.obs(udv, station, 10, agg="tidal_peak_am")
        o2 = self.obs(udv, station, 11, agg="tidal_peak_am", day="2026-03-02")
        self.event(edv, station, flags="{REVISED}", n_rev=2)
        self.appearance(edv, "E1", "7", "FIRST", observation_id=o1, source_row=10, agg="tidal_peak_am",
                        day="2026-03-01")
        self.appearance(edv, "E1", "8", "REPUBLISH")
        self.appearance(edv, "E1", "9", "CORRECTION", value=0.70)
        self.q("""INSERT INTO dss_reference.event_revision(dataset_version_id, event_id, revision_no, article_id,
                  created_local, created_local_raw, value_g_l, ec_ms_m, raw_cell, correction_of_article,
                  correction_of_revision_no, reason)
                  VALUES (%s,'E1',1,'7','2026-03-02','2026-03-02 00:00:00.0',0.64,100,'0,64(3h00)',NULL,NULL,
                          'FIRST_PUBLISHED'),
                         (%s,'E1',2,'9','2026-03-03','2026-03-03 00:00:00.0',0.70,109.375,'0,70(3h00)','7',1,
                          'SOURCE_REVISION')""", (edv, edv))
        kinds = dict(self.q("""SELECT appearance_kind, count(*) FROM dss_reference.event_appearance
                               WHERE dataset_version_id=%s GROUP BY 1""", (edv,)))
        self.assertEqual(kinds, {"FIRST": 1, "REPUBLISH": 1, "CORRECTION": 1})
        self.assertEqual(self.q("""SELECT correction_of_revision_no FROM dss_reference.event_revision
                                   WHERE dataset_version_id=%s AND revision_no=2""", (edv,)), [(1,)])
        # Unknown kind, blank with value, a link to a non-matching row and a bad correction_of are rejected.
        self.raises("""UPDATE dss_reference.event_appearance SET appearance_kind='EDIT'
                       WHERE dataset_version_id=%s AND article_id='8'""", (edv,))
        cur = self.conn.cursor()
        for args in (dict(kind="BLANK_CELL", value=0.5), dict(kind="REPUBLISH", observation_id=o2, source_row=10,
                                                              agg="tidal_peak_am", day="2026-03-01")):
            cur.execute("SAVEPOINT s")
            with self.assertRaises(self.psycopg.Error, msg=args):
                self.appearance(edv, "E1", "99", args.pop("kind"), **args)
            cur.execute("ROLLBACK TO SAVEPOINT s")
        self.raises("""INSERT INTO dss_reference.event_revision(dataset_version_id, event_id, revision_no, article_id,
                       created_local, created_local_raw, value_g_l, ec_ms_m, raw_cell, correction_of_article,
                       correction_of_revision_no, reason)
                       VALUES (%s,'E1',3,'10','2026-03-04','x',0.7,109.375,'x','9',1,'SOURCE_REVISION')""", (edv,))

    def test_daily_label_value_only_for_complete(self):
        edv = self.dataset(kind="TIDE_PEAK_EVENTS")
        station = self.station("T2_DAY")
        self.source()
        self.event(edv, station, event_id="A", peak="2026-03-01 03:00+07", ec=100.0)
        self.event(edv, station, event_id="B", peak="2026-03-01 15:00+07", ec=160.0)
        for day, status, value in (("2026-03-01", "COMPLETE", 160.0), ("2026-03-02", "INCOMPLETE", 90.0),
                                   ("2026-03-03", "INVALID_PAIR_SPACING", 95.0)):
            self.q("""INSERT INTO dss_reference.daily_peak_label(dataset_version_id, station_id, source_station_label,
                      label_date, season, status, n_events, ec_max_first_published_ms_m, ec_max_latest_ms_m,
                      event_ids, peak_times, flags)
                      VALUES (%s,%s,'S',%s,'dry_2025_26',%s,%s,%s,%s,%s,'{}','{}')""",
                   (edv, station, day, status, 2 if status == "COMPLETE" else 1, value, value,
                    ["A", "B"] if status == "COMPLETE" else []))
        self.q("""INSERT INTO dss_reference.daily_peak_label_event(dataset_version_id, station_id, label_date,
                  event_id, ordinal) VALUES (%s,%s,'2026-03-01','A',1),(%s,%s,'2026-03-01','B',2)""",
               (edv, station, edv, station))
        rows = self.q("""SELECT label_date::text, status, value_ec_ms_m, value_consistent_with_events
                         FROM dss_reference.v_daily_peak_label WHERE station_id=%s ORDER BY 1""", (station,))
        self.assertEqual(rows, [("2026-03-01", "COMPLETE", 160.0, True), ("2026-03-02", "INCOMPLETE", None, True),
                                ("2026-03-03", "INVALID_PAIR_SPACING", None, True)])
        self.raises("""INSERT INTO dss_reference.daily_peak_label(dataset_version_id, station_id, source_station_label,
                       label_date, season, status, n_events) VALUES (%s,%s,'S','2026-03-04','x','COMPLETE',2)""",
                    (edv, station))
        self.raises("""INSERT INTO dss_reference.daily_peak_label(dataset_version_id, station_id, source_station_label,
                       label_date, season, status, n_events) VALUES (%s,%s,'S','2026-03-05','x','DONE',2)""",
                    (edv, station))

    # -------------------------------------------------------------- river structure
    def test_station_on_braid_is_in_system_but_not_on_route(self):
        net = self.q("""INSERT INTO dss_reference.river_network_version(network_code, source_path, sha256, n_segments)
                        VALUES ('T2_NET','t',md5('a')||md5('b'),2) RETURNING network_version_id""")[0][0]
        segs = [self.q("""INSERT INTO dss_reference.river_segment(network_version_id, grit_fid, global_id, geom)
                          VALUES (%s,%s,%s,ST_GeomFromText(%s,4326)) RETURNING segment_id""",
                       (net, fid, 9000 + fid, f"LINESTRING(106.{fid} 10.2, 106.{fid + 1} 10.3)"))[0][0]
                for fid in (1, 2)]
        self.q("""INSERT INTO dss_reference.river_system(river_system_code, name, evidence)
                  VALUES ('T2_SYS','t','test') ON CONFLICT DO NOTHING""")
        routes = [self.q("""INSERT INTO dss_reference.river_route(network_version_id, route_code, river_system_code,
                            label, outlet_node, terminus_node, length_km, definition, artifact_path, artifact_sha256,
                            manifest_sha256) VALUES (%s,%s,'T2_SYS','l',1,2,10,'d','p',md5('r')||md5('r'),
                            md5('m')||md5('m')) RETURNING route_id""", (net, code))[0][0] for code in ("T2_R1", "T2_R2")]
        # One segment on two routes is allowed; MAIN needs a sequence number.
        for route in routes:
            self.q("""INSERT INTO dss_reference.river_route_segment(route_id, network_version_id, segment_id,
                      membership, seq_from_outlet) VALUES (%s,%s,%s,'MAIN',1)""", (route, net, segs[0]))
        self.raises("""INSERT INTO dss_reference.river_route_segment(route_id, network_version_id, segment_id,
                       membership, seq_from_outlet) VALUES (%s,%s,%s,'MAIN',NULL)""", (routes[0], net, segs[1]))
        station = self.station("T2_BRAID")
        self.q("""INSERT INTO dss_reference.station_location(location_id, version, station_id, geom, location_kind,
                  coordinate_quality, review_state, link_status, anchor_eligibility, content_sha256, research_use,
                  route_condition, display_allowed)
                  VALUES ('T2_LOC',1,%s,ST_SetSRID(ST_MakePoint(106.15,10.25),4326),'T','APPROXIMATE','APPROVED',
                          'PROVISIONAL','NONE',md5('l')||md5('l'),'DISPLAY_ONLY_UNTIL_ROUTE_CONFIRMED',
                          'PENDING_ROUTE_REVIEW',true)""", (station,))
        for route, code in zip(routes, ("T2_R1", "T2_R2")):
            self.q("""INSERT INTO dss_reference.station_route_membership(location_id, location_version, station_id,
                      network_version_id, route_id, route_code, membership, segment_id, snap_km, within_snap,
                      chainage_km, review_status, evidence, evidence_sha256)
                      VALUES ('T2_LOC',1,%s,%s,%s,%s,'BRAID',%s,0.7,true,49.9,'PENDING_OWNER','t',
                              md5('e')||md5('e'))""", (station, net, route, code, segs[1]))
        self.q("""INSERT INTO dss_reference.station_river_association(location_id, location_version, station_id,
                  network_version_id, river_system_code, declared_axis_class, declared_axis_source,
                  resolved_route_code, connectivity_status, hydrological_link_status, route_review_status, evidence)
                  VALUES ('T2_LOC',1,%s,%s,'T2_SYS','UNKNOWN','station_master_v2','NONE','ON_BRAID','NOT_REVIEWED',
                          'PENDING_OWNER','t')""", (station, net))
        row = self.q("""SELECT river_system_code, declared_axis_class, resolved_route_code, connectivity_status,
                               route_review_status, anchor_eligibility, braid_route_codes
                        FROM dss_reference.v_station_river_structure WHERE location_id='T2_LOC'""")
        self.assertEqual(row, [("T2_SYS", "UNKNOWN", "NONE", "ON_BRAID", "PENDING_OWNER", "NONE",
                                ["T2_R1", "T2_R2"])])
        # A resolved route needs a MAIN connectivity, and OFF_ROUTE rows have no route.
        self.raises("""UPDATE dss_reference.station_river_association SET resolved_route_code='T2_R1'
                       WHERE location_id='T2_LOC'""")
        self.raises("""UPDATE dss_reference.station_route_membership SET membership='OFF_ROUTE'
                       WHERE location_id='T2_LOC'""")
        self.raises("""UPDATE dss_reference.station_river_association SET hydrological_link_status='VERIFIED'
                       WHERE location_id='T2_LOC'""")

    def test_daily_research_use_needs_eligibility(self):
        station = self.station("T2_V4")
        self.raises("""INSERT INTO dss_reference.station_location(location_id, version, station_id, geom,
                       location_kind, coordinate_quality, review_state, link_status, anchor_eligibility,
                       content_sha256, research_use)
                       VALUES ('T2_V4',1,%s,ST_SetSRID(ST_MakePoint(106.1,10.2),4326),'T','APPROXIMATE','APPROVED',
                               'PROVISIONAL','NONE',md5('v')||md5('v'),'DAILY_ANCHOR_RESEARCH')""", (station,))
        self.raises("""INSERT INTO dss_reference.station_location(location_id, version, station_id, geom,
                       location_kind, coordinate_quality, review_state, link_status, anchor_eligibility,
                       content_sha256, research_use)
                       VALUES ('T2_V4',1,%s,NULL,'T','PENDING','PENDING','UNVERIFIED','NONE',md5('w')||md5('w'),
                               'SOMETHING')""", (station,))

    # -------------------------------------------------------------- privileges
    def test_new_objects_privileges(self):
        rows = self.q("""SELECT c.relname, c.relkind,
                                has_table_privilege('webgis_reader', c.oid, 'SELECT'),
                                has_table_privilege('webgis_writer', c.oid, 'SELECT,INSERT,UPDATE,DELETE,TRUNCATE')
                         FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
                         WHERE n.nspname='dss_reference' AND c.relkind IN ('r','v')
                           AND c.relname <> 'schema_migrations'""")
        reader_views = {"v_observation_typed", "v_daily_anchor_strict", "v_daily_anchor_research",
                        "v_daily_anchor_coverage", "v_station_coverage", "v_mrc_reconciliation",
                        "v_station_location_current", "v_station_physical", "v_observation_analysis",
                        "v_daily_peak_label", "v_station_location_current_v4", "v_station_river_structure",
                        # migration 49 (acceptance integration WP C+D), reader SELECT only
                        "v_daily_anchor_location_v4", "v_daily_anchor_v4", "v_daily_peak_label_sources_v4",
                        "v_acceptance_source_versions"}
        names = {r[0] for r in rows}
        for obj in [o for _, o in sql_objects(NEW_MIGRATIONS)]:
            self.assertIn(obj, names)
        for name, kind, reader, writer in rows:
            self.assertFalse(writer, name)
            self.assertEqual(reader, name in reader_views, name)


@unittest.skipUnless(DSN and os.environ.get("ACC_EXPECT_REAL_LOAD") == "1", "real load not present")
class RealLoadTests(unittest.TestCase):
    """Checks on the private cluster after the loader applied the real (non-fixture) files."""

    def setUp(self):
        import psycopg

        self.conn = psycopg.connect(DSN, autocommit=False)
        self.conn.read_only = True
        self.cur = self.conn.cursor()

    def tearDown(self):
        self.conn.rollback()
        self.conn.close()

    def one(self, sql, params=None):
        self.cur.execute(sql, params)
        return self.cur.fetchone()

    def test_integrated_rows_and_no_mrc_double_count(self):
        self.assertEqual(self.one("SELECT count(*) FROM dss_reference.v_observation_analysis")[0], 14112)
        by_kind = dict(self.cur.execute("""SELECT source_kind, count(*) FROM dss_reference.v_observation_analysis
                                           GROUP BY 1""").fetchall())
        self.assertEqual(by_kind, {"EC_UNIFIED": 13769, "MRC_SUPPLEMENT": 343})
        self.assertEqual(self.one("""SELECT count(*) FROM dss_reference.v_observation_analysis
                                     WHERE data_type='OBSERVED_MRC'""")[0], 1378)
        self.assertEqual(self.one("SELECT count(*) FROM dss_reference.v_observation_analysis_mrc_duplicates")[0], 0)
        self.assertEqual(self.one("""SELECT count(*) FROM (SELECT canonical_station, observation_date
                                     FROM dss_reference.v_observation_analysis WHERE data_type='OBSERVED_MRC'
                                     GROUP BY 1, 2 HAVING count(*) > 1) d""")[0], 0)
        self.assertEqual(self.one("""SELECT count(*) FROM dss_reference.v_observation_analysis
                                     WHERE NOT value_is_verified_source AND source_value IS NOT NULL""")[0], 0)

    def test_event_links_and_labels(self):
        self.assertEqual(self.one("""SELECT count(*), count(observation_id), count(DISTINCT observation_id)
                                     FROM dss_reference.event_appearance WHERE ec_unified_source_row IS NOT NULL"""),
                         (6462, 6462, 6462))
        self.assertEqual(self.one("""SELECT count(*) FROM dss_reference.tide_peak_event
                                     WHERE 'AM_PM_DOUBLE_COUNTED' = ANY (flags)""")[0], 309)
        self.assertEqual(self.one("""SELECT count(*) FROM (
                                       SELECT a.event_id FROM dss_reference.event_appearance a
                                       JOIN dss_reference.tide_peak_event e USING (dataset_version_id, event_id)
                                       JOIN dss_reference.station_observation o USING (observation_id)
                                       WHERE 'AM_PM_DOUBLE_COUNTED' = ANY (e.flags)
                                       GROUP BY a.dataset_version_id, a.event_id
                                       HAVING count(DISTINCT o.aggregation_type) = 2) x""")[0], 309)
        self.assertEqual(self.one("""SELECT count(*) FROM dss_reference.v_daily_peak_label
                                     WHERE status='COMPLETE'""")[0], 2683)
        self.assertEqual(self.one("""SELECT count(*) FROM dss_reference.v_daily_peak_label
                                     WHERE NOT value_consistent_with_events""")[0], 0)

    def test_v4_locations_and_route_structure(self):
        self.assertEqual(self.one("""SELECT count(*) FILTER (WHERE review_state='APPROVED'),
                                            count(*) FILTER (WHERE anchor_eligibility='STRICT'),
                                            count(*) FROM dss_reference.v_station_location_current_v4"""),
                         (13, 0, 103))
        self.cur.execute("""SELECT location_id FROM dss_reference.v_station_location_current_v4
                            WHERE research_use='DAILY_ANCHOR_RESEARCH' ORDER BY 1""")
        self.assertEqual({r[0] for r in self.cur.fetchall()}, DAILY_RESEARCH_V5)
        row = self.one("""SELECT river_system_code, resolved_route_code, connectivity_status, route_review_status,
                                 anchor_eligibility, braid_route_codes
                          FROM dss_reference.v_station_river_structure
                          WHERE location_id='LV3_CAU_TRUONG_CHINH_TRI__CAT'""")
        self.assertEqual(row, ("TIEN", "CUA_DAI;CUA_TIEU", "ON_BRAID_APPROVED", "OWNER_ROUTE_CONDITION",
                               "RESEARCH_IF_APPROVED", ["CUA_DAI", "CUA_TIEU"]))
        self.assertEqual(self.one("""SELECT count(DISTINCT network_version_id) FROM (
                                       SELECT network_version_id FROM dss_reference.river_route
                                       UNION ALL SELECT network_version_id FROM dss_reference.station_route_membership
                                       UNION ALL SELECT network_version_id FROM dss_reference.station_river_link) n""")[0],
                         1)


if __name__ == "__main__":
    unittest.main()
