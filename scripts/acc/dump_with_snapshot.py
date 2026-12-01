"""Runbook step 3 in one process: export a snapshot of dongthap_gis, count rows in it, pg_dump with it.

One READ ONLY REPEATABLE READ transaction exports its snapshot, records start time, snapshot, WAL LSN and
the row count of every table inside that snapshot, and stays open while pg_dump --snapshot runs, so the
dump and the counts describe the same state. Nothing is written to dongthap_gis. Credentials come from
the owner's pgpass (libpq); no password is read or printed here.

    python scripts/acc/dump_with_snapshot.py --out-dir D:\\Backup\\acc_20261201 --stamp 20261201_1904
"""
import argparse
import csv
import hashlib
import json
import subprocess
import sys
from pathlib import Path

PG = Path(r"C:\Program Files\PostgreSQL\17\bin")
COUNT_SQL = """
SELECT n.nspname AS schema_name, c.relname AS table_name,
       (xpath('/row/n/text()', query_to_xml(format('SELECT count(*) AS n FROM %I.%I', n.nspname, c.relname),
                                            false, true, '')))[1]::text::bigint AS n_rows
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'p')
  AND n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast', 'tiger', 'tiger_data', 'topology')
ORDER BY 1, 2"""


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def main():
    import psycopg
    parser = argparse.ArgumentParser()
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--stamp", required=True)
    args = parser.parse_args()
    out = Path(args.out_dir)
    dump = out / f"dongthap_gis_{args.stamp}.dump"
    if dump.exists():
        raise SystemExit(f"{dump} exists; refusing to overwrite")
    conninfo = "host=127.0.0.1 port=5432 user=postgres dbname=dongthap_gis application_name=acc_snapshot_dump"
    with psycopg.connect(conninfo, autocommit=False) as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        snapshot = conn.execute("SELECT pg_export_snapshot()").fetchone()[0]
        meta = dict(zip(("dump_started_at", "snapshot_tx_started_at", "snapshot", "wal_lsn", "role", "host", "port",
                         "database"), conn.execute(
            "SELECT clock_timestamp()::text, now()::text, pg_current_snapshot()::text, pg_current_wal_lsn()::text, "
            "current_user, inet_server_addr()::text, inet_server_port(), current_database()").fetchone()))
        cur = conn.execute(COUNT_SQL)
        counts = cur.fetchall()
        with (out / f"dongthap_gis_rowcounts_{args.stamp}.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(["schema_name", "table_name", "n_rows"])
            writer.writerows(counts)
        done = subprocess.run([str(PG / "pg_dump.exe"), "-w", "-h", "127.0.0.1", "-p", "5432", "-U", "postgres",
                               "-d", "dongthap_gis", "-Fc", f"--snapshot={snapshot}", "-f", str(dump)],
                              capture_output=True, text=True)
        meta["pg_dump_exit"] = done.returncode
        meta["pg_dump_stderr"] = done.stderr[-2000:]
        meta["dump_finished_at"] = conn.execute("SELECT clock_timestamp()::text").fetchone()[0]
        conn.rollback()
    if done.returncode != 0:
        (out / f"dongthap_gis_snapshot_meta_{args.stamp}.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        raise SystemExit(f"pg_dump failed: {done.stderr[-500:]}")
    meta.update(dump=str(dump), dump_bytes=dump.stat().st_size, dump_sha256=sha256(dump), tables=len(counts),
                total_rows=sum(r[2] for r in counts))
    toc = subprocess.run([str(PG / "pg_restore.exe"), "-l", str(dump)], capture_output=True, text=True)
    (out / f"dongthap_gis_{args.stamp}.dump.toc.txt").write_text(toc.stdout, encoding="utf-8")
    meta["toc_entries"] = sum(1 for line in toc.stdout.splitlines() if line and not line.startswith(";"))
    (out / f"dongthap_gis_snapshot_meta_{args.stamp}.json").write_text(json.dumps(meta, indent=2) + "\n",
                                                                         encoding="utf-8")
    print(json.dumps({k: v for k, v in meta.items() if k != "pg_dump_stderr"}, indent=1))


if __name__ == "__main__":
    sys.exit(main())
