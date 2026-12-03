"""Fixture tests for the idempotent staging loader (SQLite fixture only; no PostgreSQL, no real data, no migration)."""
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts/data_acquisition'))
import staging_loader as sl  # noqa: E402

SHA_A, SHA_B = 'a' * 64, 'b' * 64


def rec(value=1.0, **kw):
    base = dict(station_id='ST1', parameter='salinity', unit='g/L', aggregation_type='instant', source_id='SRC1',
                data_type='OBSERVED', source_file='f1.csv', source_row_number=1, source_sha256=SHA_A, value=value,
                observation_date='2026-01-05', time_precision='date_only')
    base.update(kw)
    return sl.Record(**base)


def current_rows(conn):
    return conn.execute('SELECT count(*) FROM enrichment_observation_staging WHERE superseded_at IS NULL').fetchone()[0]


class LoaderTests(unittest.TestCase):
    def setUp(self):
        self.conn = sl.connect()

    def test_rerun_is_idempotent(self):
        batch = [rec(1.0, source_row_number=1), rec(2.0, parameter='ec', source_row_number=2)]
        self.assertEqual(sl.load(self.conn, batch)['insert'], 2)
        again = sl.load(self.conn, batch)
        self.assertEqual((again['insert'], again['noop']), (0, 2))
        self.assertEqual(current_rows(self.conn), 2)

    def test_null_depth_and_date_vs_time_are_distinct_and_stable(self):
        a = rec(1.0, depth_m=None)
        b = rec(1.0, depth_m=0.5)
        c = rec(1.0, observation_date=None, observation_time='2026-01-05T07:00:00+07:00', time_precision='instant_with_offset')
        self.assertEqual(len({sl.record_key(x) for x in (a, b, c)}), 3)
        sl.load(self.conn, [a, b, c])
        again = sl.load(self.conn, [a, b, c])
        self.assertEqual(again['insert'], 0)
        self.assertEqual(current_rows(self.conn), 3)

    def test_same_day_no_clock_time_needs_discriminator(self):
        s1 = rec(1.0, event_discriminator='visit-1', source_row_number=1)
        s2 = rec(3.0, event_discriminator='visit-2', source_row_number=2)
        self.assertEqual(sl.load(self.conn, [s1, s2])['insert'], 2)
        # without a discriminator, two different values under the same key are quarantined, not merged/overwritten
        conn2 = sl.connect()
        stats = sl.load(conn2, [rec(1.0, source_row_number=1), rec(3.0, source_row_number=2)])
        self.assertEqual(stats['quarantine'], 1)
        self.assertEqual(current_rows(conn2), 1)

    def test_republished_same_observation_in_other_document(self):
        sl.load(self.conn, [rec(1.0)])
        again = sl.load(self.conn, [rec(1.0, source_file='reprint.pdf', source_row_number=9, source_sha256=SHA_B)])
        self.assertEqual((again['insert'], again['noop']), (0, 1))
        # different source stating the same observation: both kept with provenance, flagged as cross-source duplicate
        sl.load(self.conn, [rec(1.0, source_id='SRC2', source_file='other.csv', source_sha256=SHA_B)])
        self.assertEqual(current_rows(self.conn), 2)
        dups = sl.cross_source_duplicates(self.conn)
        self.assertEqual(len(dups), 1)
        self.assertEqual(dups[0][2], 2)

    def test_correction_supersedes_without_delete(self):
        sl.load(self.conn, [rec(1.0)])
        stats = sl.load(self.conn, [rec(1.5, source_sha256=SHA_B)])
        self.assertEqual(stats['supersede'], 1)
        total = self.conn.execute('SELECT count(*) FROM enrichment_observation_staging').fetchone()[0]
        self.assertEqual(total, 2)
        self.assertEqual(current_rows(self.conn), 1)
        value, version = self.conn.execute(
            'SELECT value, version FROM enrichment_observation_staging WHERE superseded_at IS NULL').fetchone()
        self.assertEqual((value, version), (1.5, 2))

    def test_second_writer_race_is_absorbed_by_conflict_clause(self):
        # both writers passed their "does it exist" check; the unique partial index + ON CONFLICT must absorb the loser
        r = rec(1.0)
        self.conn.execute('BEGIN IMMEDIATE')
        self.assertEqual(sl._insert(self.conn, r), 1)
        self.assertEqual(sl._insert(self.conn, r), 0)  # no IntegrityError, no duplicate
        self.conn.execute('COMMIT')
        self.assertEqual(current_rows(self.conn), 1)

    def test_concurrent_loaders_do_not_duplicate(self):
        with tempfile.TemporaryDirectory() as d:
            path = str(Path(d) / 'fixture.db')
            sl.connect(path).close()
            batch = [rec(float(i), source_row_number=i + 1, event_discriminator=f'e{i}') for i in range(50)]
            barrier, errors = threading.Barrier(2), []

            def worker():
                conn = sl.connect(path)
                try:
                    barrier.wait()
                    sl.load(conn, batch)
                except Exception as e:  # pragma: no cover - failure path is asserted below
                    errors.append(e)
                finally:
                    conn.close()

            threads = [threading.Thread(target=worker) for _ in range(2)]
            [t.start() for t in threads]
            [t.join() for t in threads]
            self.assertEqual(errors, [])
            conn = sl.connect(path)
            self.assertEqual(current_rows(conn), 50)
            conn.close()

    def test_mid_load_failure_rolls_back_and_rerun_succeeds(self):
        batch = [rec(float(i), source_row_number=i + 1, event_discriminator=f'e{i}') for i in range(10)]
        with self.assertRaises(RuntimeError):
            sl.load(self.conn, batch, fail_after=4)
        self.assertEqual(current_rows(self.conn), 0)
        self.assertEqual(sl.load(self.conn, batch)['insert'], 10)

    def test_dry_run_writes_nothing(self):
        sl.load(self.conn, [rec(1.0)])
        before = self.conn.execute('SELECT count(*) FROM enrichment_observation_staging').fetchone()[0]
        plan = sl.plan_load(self.conn, [rec(9.0, parameter='ec')])
        self.assertEqual(plan.counts(), dict(insert=1, noop=0, supersede=0, quarantine=0))
        plan = sl.plan_load(self.conn, [rec(1.0)])
        self.assertEqual(plan.counts(), dict(insert=0, noop=1, supersede=0, quarantine=0))
        plan = sl.plan_load(self.conn, [rec(2.0, source_sha256=SHA_B)])
        self.assertEqual(plan.counts(), dict(insert=0, noop=0, supersede=1, quarantine=0))
        after = self.conn.execute('SELECT count(*) FROM enrichment_observation_staging').fetchone()[0]
        self.assertEqual(before, after)


if __name__ == '__main__':
    unittest.main()
