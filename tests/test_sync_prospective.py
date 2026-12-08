"""Checks for the CSV -> PostgreSQL prospective sync and the daily API's postgres read path (no database needed)."""
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock

from scripts.db import pipeline_conn, sync_prospective as sync
from scripts.prospective.run_daily_cycle import COLUMNS, LOG, row_hash, verify_log
from scripts.live.collect_live import read_rows
from backend.services import daily_forecast

ROOT = Path(__file__).resolve().parents[1]


class PrefixAndHashTests(unittest.TestCase):
    def test_prefix_returns_only_new_rows(self):
        self.assertEqual(sync.check_prefix(['a', 'b'], ['a', 'b', 'c', 'd']), [2, 3])
        self.assertEqual(sync.check_prefix([], ['a']), [0])
        self.assertEqual(sync.check_prefix(['a'], ['a']), [])

    def test_prefix_refuses_rewritten_or_truncated_file(self):
        with self.assertRaisesRegex(sync.SyncError, 'rewritten'):
            sync.check_prefix(['a', 'x'], ['a', 'b', 'c'], 'log')
        with self.assertRaisesRegex(sync.SyncError, 'truncated'):
            sync.check_prefix(['a', 'b'], ['a'], 'log')

    def test_content_hash_ignores_key_order(self):
        self.assertEqual(sync.content_hash({'a': '1', 'b': '2'}), sync.content_hash({'b': '2', 'a': '1'}))
        self.assertNotEqual(sync.content_hash({'a': '1'}), sync.content_hash({'a': '2'}))

    def test_normalize_utc_matches_postgres_spelling(self):
        self.assertEqual(sync.normalize_utc('2026-11-29T16:40:21.420536Z'), '2026-11-29T16:40:21.420536Z')
        self.assertEqual(sync.normalize_utc('2026-11-29T16:40:21Z'), '2026-11-29T16:40:21.000000Z')


class FileCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        folder = self.tmp / 'data/prospective'
        folder.mkdir(parents=True)
        shutil.copy(LOG, folder / 'daily_issue_log.csv')
        shutil.copy(LOG.parent / 'log_anchors.csv', folder / 'log_anchors.csv')

    def test_real_v2_log_and_anchors_pass(self):
        data = sync.load_track('V2', self.tmp)
        self.assertEqual(len(data['issue'].rows), len(verify_log(LOG)))
        self.assertIn('anchors', data)

    def test_edited_row_stops_sync(self):
        path = self.tmp / 'data/prospective/daily_issue_log.csv'
        text = path.read_text(encoding='utf-8')
        first = text.splitlines()[1]
        edited = first.replace('ISSUED', 'REJECTED_MISSING', 1) if 'ISSUED' in first else first + 'x'
        path.write_text(text.replace(first, edited, 1), encoding='utf-8')
        with self.assertRaises(sync.SyncError):
            sync.load_track('V2', self.tmp)

    def test_missing_log_means_skip(self):
        self.assertIsNone(sync.load_track('V4_SHADOW', self.tmp / 'nowhere'))


class PipelineRoleTests(unittest.TestCase):
    def test_superuser_and_reader_are_refused(self):
        for user in ('postgres', 'webgis_reader'):
            with mock.patch.dict(os.environ, {'PROSPECTIVE_DB_USER': user, 'WEBGIS_DB_USER': 'webgis_reader'}):
                with self.assertRaises(pipeline_conn.PipelineRoleError):
                    pipeline_conn.pipeline_settings('PROSPECTIVE', 'prospective_loader')

    def test_default_is_dedicated_role(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop('METEO_ETL_DB_USER', None)
            self.assertEqual(pipeline_conn.pipeline_settings('METEO_ETL', 'meteo_etl_loader')['user'],
                             'meteo_etl_loader')


class FakeConnection:
    """Answers the two queries of the postgres read path with the CSV rows, as jsonb would return them."""
    def __init__(self, issues, scores):
        self.issues, self.scores = issues, scores

    def execute(self, query):
        rows = self.issues if 'prospective.issue' in query else self.scores
        return mock.Mock(fetchall=lambda: [{'raw_row': dict(r)} for r in rows])


class PostgresReadPathTests(unittest.TestCase):
    def fake_store(self, issues, scores):
        @contextmanager
        def read_connection():
            yield FakeConnection(issues, scores)
        return mock.patch('backend.database.read_connection', read_connection)

    def test_postgres_copy_gives_same_api_answer_as_files(self):
        issues, scores = verify_log(LOG), read_rows(daily_forecast.ISSUE_SCORES)
        with mock.patch.dict(os.environ, {'WEBGIS_PROSPECTIVE_STORE': 'files'}):
            from_files = daily_forecast.prospective_issues()
            summary_files = daily_forecast.prospective_summary()
        with mock.patch.dict(os.environ, {'WEBGIS_PROSPECTIVE_STORE': 'postgres'}), self.fake_store(issues, scores):
            from_db = daily_forecast.prospective_issues()
            summary_db = daily_forecast.prospective_summary()
        self.assertEqual(from_files, from_db)
        self.assertEqual(summary_files, summary_db)

    def test_tampered_database_copy_answers_503(self):
        issues = [dict(r) for r in verify_log(LOG)]
        issues[0]['ec_mS_m'] = '999'
        with mock.patch.dict(os.environ, {'WEBGIS_PROSPECTIVE_STORE': 'postgres'}), self.fake_store(issues, []):
            with self.assertRaises(daily_forecast.HTTPException) as caught:
                daily_forecast.prospective_issues()
        self.assertEqual(caught.exception.status_code, 503)

    def test_unknown_store_is_refused(self):
        with mock.patch.dict(os.environ, {'WEBGIS_PROSPECTIVE_STORE': 'snapshot'}):
            with self.assertRaises(daily_forecast.HTTPException):
                daily_forecast.prospective_issues()


if __name__ == '__main__':
    unittest.main()
