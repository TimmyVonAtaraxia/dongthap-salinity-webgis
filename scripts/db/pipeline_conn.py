"""Connections for scheduled pipelines that write to dongthap_gis.

Each pipeline logs in with its own LOGIN role (member of a NOLOGIN writer group created by its migration).
Superuser and the API reader account are refused, so a scheduled job can never run with admin rights.
The password comes from <PREFIX>_DB_PASSWORD or, preferably, libpq's pgpass file (PGPASSFILE).
"""
from __future__ import annotations

import os

import psycopg

from run_webgis import load_local_env


class PipelineRoleError(RuntimeError):
    """The configured database role is not allowed to run a scheduled pipeline."""


def pipeline_settings(prefix: str, default_user: str) -> dict:
    load_local_env()
    user = os.getenv(f'{prefix}_DB_USER', default_user)
    forbidden = {'postgres', os.getenv('WEBGIS_DB_USER', 'webgis_reader'), os.getenv('PGUSER') or 'postgres'}
    if user in forbidden:
        raise PipelineRoleError(f'{prefix}_DB_USER must be a dedicated pipeline role, not {user!r}.')
    return {
        'host': os.getenv('PGHOST', '127.0.0.1'),
        'port': os.getenv('PGPORT', '5432'),
        'dbname': os.getenv('PGDATABASE', 'dongthap_gis'),
        'user': user,
        'password': os.getenv(f'{prefix}_DB_PASSWORD') or None,
    }


def connect_pipeline(prefix: str, default_user: str, application_name: str,
                     statement_timeout_ms: int = 60000) -> psycopg.Connection:
    settings = pipeline_settings(prefix, default_user)
    conn = psycopg.connect(
        **settings,
        connect_timeout=10,
        application_name=application_name,
        options=f'-c statement_timeout={statement_timeout_ms} -c lock_timeout=10000',
    )
    try:
        row = conn.execute('SELECT rolsuper, rolcreaterole, rolbypassrls FROM pg_roles '
                           'WHERE rolname = current_user').fetchone()
        if row is None or any(row):
            raise PipelineRoleError('Pipeline role must not be superuser, CREATEROLE or BYPASSRLS.')
        conn.rollback()  # end the check's implicit transaction; callers choose their own transaction mode
    except Exception:
        conn.close()
        raise
    return conn
