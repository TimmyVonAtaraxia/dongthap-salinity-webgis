"""Acceptance app on 127.0.0.1:8016 reading the strict daily layer from an acceptance database (internal only).

  python scripts/acc/serve_8016.py preflight   database name, host, port, role (reader, not writer), port free
  python scripts/acc/serve_8016.py serve       run_webgis.py --mode snapshot --port 8016 --host 127.0.0.1

ACC_APP_DSN selects the database (default: private cluster 127.0.0.1:55432, role acc_app_reader). For the
owner's dongthap_gis_acc use host=127.0.0.1 port=5432 user=acc_app_reader dbname=dongthap_gis_acc (password
from the owner's pgpass file). The workspace runs in snapshot mode; only the daily layer and /api/v1/acceptance
read PostgreSQL, and a database failure returns 503 with fallback NONE. Uses the Python that runs this script
and only files of this worktree. Port 8000 and the scheduler are not touched.
"""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys

WORKTREE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WORKTREE / "scripts" / "ops"))
import access_guard  # noqa: E402

PORT = 8016
APP_DSN = os.environ.get("ACC_APP_DSN",
                         "host=127.0.0.1 port=55432 user=acc_app_reader dbname=dongthap_gis_acc connect_timeout=5")


def app_env():
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PG", "WEBGIS_", "ACC_", "DSS_"))}
    parts = dict(p.split("=", 1) for p in APP_DSN.split())
    env.update(PGHOST=parts.get("host", "127.0.0.1"), PGPORT=parts.get("port", "5432"),
               PGDATABASE="dongthap_gis_acc", PGUSER=parts.get("user", "acc_app_reader"),
               WEBGIS_RESEARCH_MODE="snapshot", WEBGIS_DAILY_SOURCE="POSTGRES_ACCEPTANCE", WEBGIS_ACC_DSN=APP_DSN,
               WEBGIS_ACC_OBSERVATION_DATASETS="EC_UNIFIED_20261129",
               WEBGIS_ACC_LABEL_DATASETS="EC_PEAK_EVENTS_20261201", PYTHONDONTWRITEBYTECODE="1")
    return env


def port_free(port):
    with socket.socket() as s:
        s.settimeout(0.5)
        return s.connect_ex(("127.0.0.1", port)) != 0


def preflight():
    import psycopg
    access_guard.check_paths([WORKTREE, Path(sys.executable)])
    out = dict(env_file_present=(WORKTREE / ".env").exists(), port_8016_free=port_free(PORT), python=sys.executable)
    with psycopg.connect(APP_DSN) as conn:
        name, role, host, port = conn.execute(
            "SELECT current_database(), current_user, inet_server_addr()::text, inet_server_port()").fetchone()
        member = conn.execute("SELECT has_table_privilege(current_user, 'dss_reference.v_daily_anchor_v4', 'SELECT') "
                              "AND has_table_privilege(current_user, 'dss_reference.v_acceptance_source_versions', "
                              "'SELECT')").fetchone()[0]
        writer = conn.execute("SELECT pg_has_role(current_user, 'webgis_writer', 'MEMBER') "
                              "OR pg_has_role(current_user, 'webgis_reader', 'MEMBER')").fetchone()[0]
        insert = conn.execute("SELECT has_table_privilege(current_user, 'dss_reference.station_observation', "
                              "'INSERT')").fetchone()[0]
    out.update(current_database=name, current_user=role, server_addr=host, server_port=port,
               reads_acceptance_views=member, member_of_application_group=writer, can_insert_observation=insert)
    out["ok"] = (name == "dongthap_gis_acc" and host in ("127.0.0.1/32", "127.0.0.1") and member and not writer
                 and not insert and out["port_8016_free"] and not out["env_file_present"])
    print(json.dumps(out, indent=2))
    return 0 if out["ok"] else 1


def serve():
    if preflight() != 0:
        return 1
    return subprocess.call([sys.executable, "-B", str(WORKTREE / "run_webgis.py"), "--mode", "snapshot",
                            "--host", "127.0.0.1", "--port", str(PORT)], cwd=WORKTREE, env=app_env())


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    sys.exit(preflight() if command == "preflight" else serve() if command == "serve" else print(__doc__) or 2)
