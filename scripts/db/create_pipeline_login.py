"""Create the LOGIN role a scheduled pipeline uses, as a member of the writer group its migration created.

Plan only unless --apply. Connects as the administrator from PGUSER (setup only). The generated password is
written to the env file (default .env, ACL-protected) as <PREFIX>_DB_PASSWORD and is never printed.

    python -I scripts/db/create_pipeline_login.py --role meteo_etl_loader
    python -I scripts/db/create_pipeline_login.py --role prospective_loader --apply
"""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import secrets
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding='utf-8')

from run_webgis import load_local_env  # noqa: E402

PIPELINES = {
    'meteo_etl_loader': {'group': 'meteo_etl_writer', 'prefix': 'METEO_ETL', 'schema': 'meteo_etl'},
    'prospective_loader': {'group': 'prospective_writer', 'prefix': 'PROSPECTIVE', 'schema': 'prospective'},
}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--role', required=True, choices=sorted(PIPELINES))
    parser.add_argument('--env-file', type=Path, default=ROOT / '.env',
                        help='File that receives <PREFIX>_DB_USER/_DB_PASSWORD (use a scratch file for rehearsals).')
    parser.add_argument('--drop', action='store_true',
                        help='Rollback: revoke CONNECT and drop the role (run before the schema down migration).')
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args(argv)
    spec = PIPELINES[args.role]
    load_local_env()
    target = f"{os.getenv('PGHOST', '127.0.0.1')}:{os.getenv('PGPORT', '5432')}/{os.getenv('PGDATABASE', 'dongthap_gis')}"
    if args.drop:
        return drop_role(args, target)
    print(f"Plan on {target}: CREATE ROLE {args.role} LOGIN INHERIT (no superuser/createdb/createrole/"
          f"replication/bypassrls, CONNECTION LIMIT 2); GRANT {spec['group']}; GRANT CONNECT; "
          f"write {spec['prefix']}_DB_USER/{spec['prefix']}_DB_PASSWORD to {args.env_file}.")
    if not args.apply:
        print('No changes. Use --apply to create.')
        return 0

    import psycopg
    from psycopg import sql
    from tools.security_setup import protect, update_env

    if args.env_file.is_symlink():
        raise ValueError('Refusing a symlinked env file.')
    key_user, key_password = spec['prefix'] + '_DB_USER', spec['prefix'] + '_DB_PASSWORD'
    connection = dict(host=os.getenv('PGHOST', '127.0.0.1'), port=os.getenv('PGPORT', '5432'),
                      dbname=os.getenv('PGDATABASE', 'dongthap_gis'), user=os.getenv('PGUSER', 'postgres'),
                      connect_timeout=5, application_name='pipeline_login_setup')
    with psycopg.connect(**connection) as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtext('pipeline_login_setup'))")
        if conn.execute('SELECT 1 FROM pg_roles WHERE rolname=%s', (spec['group'],)).fetchone() is None:
            raise ValueError(f"Group {spec['group']} is missing: apply the {spec['schema']} migration first.")
        exists = conn.execute('SELECT 1 FROM pg_roles WHERE rolname=%s', (args.role,)).fetchone()
        password = None
        if exists:
            print(f'{args.role} already exists; keeping its password and checking privileges only.')
        else:
            password = secrets.token_urlsafe(36)
            conn.execute(sql.SQL('CREATE ROLE {} LOGIN INHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION '
                                 'NOBYPASSRLS CONNECTION LIMIT 2 PASSWORD {}')
                         .format(sql.Identifier(args.role), sql.Literal(password)))
        elevated = conn.execute('''SELECT rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls
            OR EXISTS(SELECT 1 FROM pg_class WHERE relowner=r.oid)
            OR EXISTS(SELECT 1 FROM pg_namespace WHERE nspowner=r.oid)
            FROM pg_roles r WHERE rolname=%s''', (args.role,)).fetchone()[0]
        if elevated:
            raise ValueError(f'{args.role} has administrative privileges or owns objects; refusing.')
        conn.execute(sql.SQL('GRANT {} TO {}').format(sql.Identifier(spec['group']), sql.Identifier(args.role)))
        conn.execute(sql.SQL('GRANT CONNECT ON DATABASE {} TO {}')
                     .format(sql.Identifier(connection['dbname']), sql.Identifier(args.role)))
        role = sql.Identifier(args.role)
        for setting, value in [('statement_timeout', '120000'), ('lock_timeout', '10000'),
                               ('idle_in_transaction_session_timeout', '60000')]:
            conn.execute(sql.SQL('ALTER ROLE {} SET {} = {}')
                         .format(role, sql.Identifier(setting), sql.Literal(value)))
        conn.execute(sql.SQL('ALTER ROLE {} SET search_path = pg_catalog, {}')
                     .format(role, sql.Identifier(spec['schema'])))
    values = {key_user: args.role}
    if password is not None:
        values[key_password] = password
    update_env(args.env_file, values)
    protect(args.env_file)
    print(f'Done. {key_user} written to {args.env_file}' + (f'; {key_password} stored (not shown).' if password else '.'))
    return 0


def drop_role(args, target) -> int:
    print(f'Plan on {target}: REVOKE CONNECT, DROP ROLE {args.role}. The env file is not edited.')
    if not args.apply:
        print('No changes. Use --drop --apply to remove.')
        return 0
    import psycopg
    from psycopg import sql
    dbname = os.getenv('PGDATABASE', 'dongthap_gis')
    with psycopg.connect(host=os.getenv('PGHOST', '127.0.0.1'), port=os.getenv('PGPORT', '5432'), dbname=dbname,
                         user=os.getenv('PGUSER', 'postgres'), connect_timeout=5,
                         application_name='pipeline_login_setup') as conn:
        if conn.execute('SELECT 1 FROM pg_roles WHERE rolname=%s', (args.role,)).fetchone() is None:
            print(f'{args.role} does not exist; nothing to do.')
            return 0
        role = sql.Identifier(args.role)
        conn.execute(sql.SQL('REVOKE CONNECT ON DATABASE {} FROM {}').format(sql.Identifier(dbname), role))
        conn.execute(sql.SQL('DROP ROLE {}').format(role))
    print(f'Dropped {args.role}.')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
