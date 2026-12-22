"""The web's data comes from PostgreSQL: publish repository files, pull them into the server's copy."""
import os
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from backend.repositories import salinity_warehouse, web_files


class FakeDb:
    def __init__(self):
        self.rows = {}

    def execute(self, sql, params=()):
        if sql.startswith('SELECT path, sha256, size_bytes'):
            result = [dict(path=k, sha256=v[0], size_bytes=v[1]) for k, v in self.rows.items()]
        elif sql.startswith('SELECT count(*)'):
            result = [dict(files=len(self.rows), digest=str(sorted((k, v[0]) for k, v in self.rows.items())))]
        elif sql.startswith('SELECT path, sha256'):
            result = [(k, v[0]) for k, v in self.rows.items()]
        elif sql.startswith('SELECT content'):
            result = [dict(content=self.rows[params[0]][2])]
        elif sql.startswith('DELETE'):
            del self.rows[params[0]]
            result = []
        else:
            self.rows[params[0]] = (params[1], params[2], params[3])
            result = []
        cursor = mock.Mock()
        cursor.fetchall.return_value = result
        cursor.fetchone.return_value = result[0] if result else None
        return cursor

    @contextmanager
    def connect(self):
        yield self


class WebFilesTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo, self.copy = Path(folder.name, 'repo'), Path(folder.name, 'copy')
        self.write('data/models/registry.json', '{}')
        self.write('data/live/ec_live_2026_27.csv', 'a\n')
        self.db = FakeDb()

    def write(self, name, text):
        path = self.repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    def pull(self):
        return web_files.pull(self.copy, self.db.connect)

    def test_copy_follows_the_database_not_the_repository(self):
        web_files.publish(self.db, self.repo)
        self.pull()
        self.write('data/live/ec_live_2026_27.csv', 'b\n')
        self.assertEqual(0, self.pull()['changed'])
        self.assertEqual('a\n', (self.copy / 'data/live/ec_live_2026_27.csv').read_text())
        self.assertEqual(1, web_files.publish(self.db, self.repo)['changed'])
        self.assertEqual(1, self.pull()['changed'])
        self.assertEqual('b\n', (self.copy / 'data/live/ec_live_2026_27.csv').read_text())

    def test_unpublished_files_leave_the_database_and_the_copy(self):
        web_files.publish(self.db, self.repo)
        self.pull()
        (self.repo / 'data/models/registry.json').unlink()
        self.assertEqual(1, web_files.publish(self.db, self.repo)['removed'])
        self.pull()
        self.assertFalse((self.copy / 'data/models/registry.json').exists())

    def test_empty_table_bad_checksum_and_unsafe_path_are_errors(self):
        with self.assertRaises(RuntimeError):
            self.pull()
        self.db.rows['../outside'] = ('0' * 64, 1, b'x')
        with self.assertRaises(RuntimeError):
            self.pull()
        self.db.rows = {'data/x': ('0' * 64, 1, b'x')}
        with self.assertRaises(RuntimeError):
            self.pull()

    def test_files_are_copied_again_only_when_the_table_changed(self):
        web_files.publish(self.db, self.repo)
        real, stored = web_files.pull, web_files.fingerprint
        with mock.patch.object(web_files, '_served', None), mock.patch.object(web_files, '_checked', 0.0), \
             mock.patch.object(web_files, 'fingerprint', side_effect=lambda: stored(self.db.connect)) as check, \
             mock.patch.object(web_files, 'pull', side_effect=lambda: real(self.copy, self.db.connect)) as copy:
            web_files.ensure_current(0)
            web_files.ensure_current(0)
            self.assertEqual((2, 1), (check.call_count, copy.call_count))
            self.write('data/live/ec_live_2026_27.csv', 'b\n')
            web_files.publish(self.db, self.repo)
            web_files.ensure_current(0)
            self.assertEqual('b\n', (self.copy / 'data/live/ec_live_2026_27.csv').read_text())
            (self.repo / 'data/models/registry.json').unlink()
            web_files.publish(self.db, self.repo)
            web_files.ensure_current(0)
            self.assertFalse((self.copy / 'data/models/registry.json').exists())
            check.side_effect = OSError('database down')
            with self.assertRaises(OSError):
                web_files.ensure_current(0)

    def test_warehouse_failure_is_not_replaced_by_files(self):
        from backend.services import station_page
        with mock.patch.dict(os.environ, {'WEBGIS_RESEARCH_MODE': 'postgres'}), \
             mock.patch.dict(os.environ):
            os.environ.pop('WEBGIS_EC_LIVE_FILE', None)
            os.environ.pop('WEBGIS_STATION_RESEARCH_DIR', None)
            with mock.patch.object(salinity_warehouse, 'fes_daily_map',
                                   side_effect=salinity_warehouse.SalinityWarehouseUnavailable('x')):
                with self.assertRaises(salinity_warehouse.SalinityWarehouseUnavailable):
                    station_page._fes_daily_map('CUA_TIEU')


class PublishAfterCollectionTests(unittest.TestCase):
    def test_script_and_test_runs_do_not_touch_the_database(self):
        from backend.services import live_bulletins
        with mock.patch.dict(os.environ), mock.patch.object(live_bulletins.subprocess, 'run') as run:
            os.environ.pop('WEBGIS_DATA_ROOT', None)
            live_bulletins.publish_to_web()
        run.assert_not_called()

    def test_web_server_loads_from_the_repository_then_refreshes_its_copy(self):
        from backend.services import live_bulletins
        env = {'WEBGIS_DATA_ROOT': 'copy', 'WEBGIS_RESEARCH_MODE': 'postgres'}
        with mock.patch.dict(os.environ, env), \
             mock.patch.object(live_bulletins.subprocess, 'run', return_value=mock.Mock(returncode=0)) as run, \
             mock.patch.object(web_files, 'ensure_current') as refresh:
            live_bulletins.publish_to_web()
        child = run.call_args.kwargs['env']
        self.assertNotIn('WEBGIS_DATA_ROOT', child)   # the loader must read the new files, not the old copy
        self.assertNotIn('WEBGIS_RESEARCH_MODE', child)
        self.assertEqual('--apply', run.call_args.args[0][-1])
        refresh.assert_called_once_with(0)

    def test_failed_load_is_reported(self):
        from backend.services import live_bulletins
        from backend.services.workspace import WorkspaceError
        with mock.patch.dict(os.environ, {'WEBGIS_DATA_ROOT': 'copy'}), \
             mock.patch.object(live_bulletins.subprocess, 'run', return_value=mock.Mock(returncode=1)):
            with self.assertRaises(WorkspaceError):
                live_bulletins.publish_to_web()


if __name__ == '__main__':
    unittest.main()
