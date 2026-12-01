"""Private throwaway PostgreSQL 17 cluster for acceptance rehearsal (127.0.0.1:55432 only, trust auth).

It never touches the owner's server, port 5432 or the main checkout. It uses the Python that runs it
(no .venv of another checkout) and only files of this worktree.

  up         initdb + start + createdb dongthap_gis_acc + test-only baseline + migrations 42-50
             (scripts/db/apply_dss_migration.py) + login role acc_app_reader (member of webgis_reader)
  load       official loader --apply twice with station_location_v5 and route_decision_20261201
             (needs the owner-copied inputs; stops unless verify_acceptance_inputs.py passes)
  down50     run sql/50_route_decision_acc_down.sql and remove its schema_migrations row
  up50       apply sql/50_route_decision_acc.sql again
  stop | start | destroy | status
"""
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import time

sys.dont_write_bytecode = True
WORKTREE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WORKTREE / "scripts" / "ops"))
import access_guard  # noqa: E402

PG = Path(r"C:\Program Files\PostgreSQL\17\bin")
TMP = Path(os.environ.get("ACC_CLUSTER_DIR", r"C:\Users\QUYNH\AppData\Local\Temp\claude\acc_cluster_v50"))
DATA = TMP / "data"
SERVER_LOG = TMP / "server.log"
PORT = 55432
USER = "acc_owner"
APP_ROLE = "acc_app_reader"
DB = "dongthap_gis_acc"
OUT = WORKTREE / "outputs" / "acceptance_real_20261201"
PY = sys.executable
DSN = f"host=127.0.0.1 port={PORT} user={USER} dbname={DB}"
MIGRATIONS = ["42_station_master_acc", "43_station_observation_acc", "44_river_links_views_acc",
              "45_tide_peak_events_acc", "46_frozen_insert_guard_acc", "47_station_location_v4_acc",
              "48_river_structure_acc", "49_daily_anchor_v4_acc", "50_route_decision_acc"]
BASELINE = WORKTREE / "outputs/acceptance/db_acceptance_20261201/cluster/baseline_test_only.sql"
V5 = WORKTREE / "data/metadata/stations/station_location_v5_20261201/station_location_v5.csv"


def port_open(port):
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) == 0


def env(dbname=DB):
    base = {k: v for k, v in os.environ.items() if not k.upper().startswith("PG")}
    base.update(PGHOST="127.0.0.1", PGPORT=str(PORT), PGUSER=USER, PGDATABASE=dbname, PYTHONDONTWRITEBYTECODE="1")
    return base


def run(cmd, dbname=DB, expect_ok=True, log=None):
    proc = subprocess.run([str(c) for c in cmd], cwd=WORKTREE, env=env(dbname), capture_output=True, text=True,
                          encoding="utf-8", errors="replace", stdin=subprocess.DEVNULL)
    ok = (proc.returncode == 0) == expect_ok
    print(f"[{'OK' if ok else 'FAIL'}] {' '.join(str(c) for c in cmd[:4])} rc={proc.returncode}", flush=True)
    if log:
        Path(log).parent.mkdir(parents=True, exist_ok=True)
        Path(log).write_text(f"$ {' '.join(str(c) for c in cmd)}\nrc={proc.returncode}\n--- stdout\n{proc.stdout}"
                             f"\n--- stderr\n{proc.stderr}", encoding="utf-8")
    if not ok:
        raise RuntimeError(proc.stdout[-3000:] + proc.stderr[-3000:])
    return proc


def pg_start():
    proc = subprocess.run([str(PG / "pg_ctl.exe"), "-D", str(DATA), "-l", str(SERVER_LOG), "-w", "-o",
                           f"-p {PORT} -c listen_addresses=127.0.0.1", "start"], env=env(),
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if proc.returncode != 0 or not port_open(PORT):
        raise RuntimeError("pg_ctl start failed")


def pg_stop():
    subprocess.run([str(PG / "pg_ctl.exe"), "-D", str(DATA), "-m", "fast", "-w", "stop"], env=env(),
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def migrate(name):
    run([PY, "-I", "-B", WORKTREE / "scripts/db/apply_dss_migration.py", "--file", f"sql/{name}.sql", "--version",
         name, "--apply"])


def up():
    if port_open(PORT):
        raise SystemExit(f"Port {PORT} already in use; not starting.")
    if DATA.exists():
        raise SystemExit(f"{DATA} exists; run destroy first.")
    access_guard.check_paths([TMP, BASELINE])
    TMP.mkdir(parents=True, exist_ok=True)
    run([PG / "initdb.exe", "-D", DATA, "-U", USER, "-A", "trust", "--encoding=UTF8", "--locale=C"])
    pg_start()
    run([PG / "createdb.exe", DB], dbname="postgres")
    run([PG / "psql.exe", "-X", "-v", "ON_ERROR_STOP=1", "-1", "-f", BASELINE])
    for name in MIGRATIONS:
        migrate(name)
    run([PG / "psql.exe", "-X", "-v", "ON_ERROR_STOP=1", "-c",
         f"CREATE ROLE {APP_ROLE} LOGIN IN ROLE webgis_reader"])
    applied = run([PG / "psql.exe", "-X", "-At", "-c",
                   "SELECT version || ' ' || sha256 FROM dss_reference.schema_migrations ORDER BY version"]).stdout
    print(applied)


def load():
    verify = run([PY, "-I", WORKTREE / "scripts/ops/verify_acceptance_inputs.py"], expect_ok=True,
                 log=OUT / "verify_inputs.log")
    print(verify.stdout[-800:])
    for attempt in (1, 2):
        run([PY, "-I", "-B", WORKTREE / "scripts/db/load_acceptance.py", "--target", DB, "--dsn", DSN,
             "--location-file", V5, "--apply", "--report", OUT / f"load_report_apply{attempt}.json"],
            log=OUT / f"load_apply{attempt}.log")


def main(command):
    if command == "up":
        up()
    elif command == "load":
        load()
    elif command == "down50":
        run([PG / "psql.exe", "-X", "-v", "ON_ERROR_STOP=1", "-1", "-f", WORKTREE / "sql/50_route_decision_acc_down.sql",
             "-c", "DELETE FROM dss_reference.schema_migrations WHERE version = '50_route_decision_acc'"])
    elif command == "up50":
        migrate("50_route_decision_acc")
    elif command == "stop":
        pg_stop()
        print("port_open:", port_open(PORT))
    elif command == "start":
        pg_start()
        print("port_open:", port_open(PORT))
    elif command == "destroy":
        if DATA.exists():
            pg_stop()
            time.sleep(1)
            shutil.rmtree(DATA, ignore_errors=True)
        print(json.dumps(dict(data_dir_exists=DATA.exists(), port_open=port_open(PORT),
                              finished=datetime.now().isoformat(timespec="seconds"))))
    elif command == "status":
        print(json.dumps(dict(data_dir_exists=DATA.exists(), port_open=port_open(PORT))))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "")
