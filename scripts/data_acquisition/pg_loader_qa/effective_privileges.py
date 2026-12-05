"""Read-only report of the EFFECTIVE privileges of the QA role in dongthap_gis_acc (membership, PUBLIC, every non-system schema).
Uses only catalog functions (has_*_privilege, aclexplode); never reads passwords, .env or pgpass content; changes nothing.
  python -X utf8 -I scripts/data_acquisition/pg_loader_qa/effective_privileges.py --user webgis_loader_qa
"""
import argparse
import json
from pathlib import Path

import psycopg

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / 'outputs/data_acquisition_20261203/round5/pg_effective_privileges.json'
ap = argparse.ArgumentParser()
ap.add_argument('--user', required=True)
ap.add_argument('--host', default='127.0.0.1')
ap.add_argument('--port', default='5432')
a = ap.parse_args()
conn = psycopg.connect(f'host={a.host} port={a.port} dbname=dongthap_gis_acc user={a.user} application_name=qa_priv_report connect_timeout=5', autocommit=True)
cur = conn.cursor()
rep = {}
q = lambda sql, p=None: (cur.execute(sql, p), cur.fetchall())[1]
rep['identity'] = dict(zip(['current_user', 'database', 'version'], q("select current_user, current_database(), version()")[0]))
rep['role'] = dict(zip(['super', 'createdb', 'createrole', 'replication', 'bypassrls', 'connlimit', 'inherit'],
                       q("select rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls, rolconnlimit, rolinherit from pg_roles where rolname = current_user")[0]))
rep['memberships'] = [r[0] for r in q("select r.rolname from pg_auth_members m join pg_roles r on r.oid = m.roleid where m.member = (select oid from pg_roles where rolname = current_user)")]
rep['member_of_any_role_transitively'] = [r[0] for r in q("select rolname from pg_roles where pg_has_role(current_user, oid, 'USAGE') and rolname <> current_user")]
rep['role_settings'] = [list(r) for r in q("select coalesce(d.datname,'(all)'), s.setconfig from pg_db_role_setting s left join pg_database d on d.oid = s.setdatabase where s.setrole = (select oid from pg_roles where rolname = current_user)")]
rep['database_privileges'] = {p: q("select has_database_privilege(current_user, current_database(), %s)", (p,))[0][0] for p in ('CONNECT', 'CREATE', 'TEMPORARY')}
sch = {}
for (n,) in q("select nspname from pg_namespace where nspname !~ '^pg_' and nspname <> 'information_schema' order by 1"):
    d = {p: q("select has_schema_privilege(current_user, %s, %s)", (n, p))[0][0] for p in ('USAGE', 'CREATE')}
    tabs = q("select c.oid, s.nspname || '.' || c.relname from pg_class c join pg_namespace s on s.oid = c.relnamespace where s.nspname = %s and c.relkind in ('r','p','v','m','f')", (n,))
    eff = {'SELECT': 0, 'INSERT': 0, 'UPDATE': 0, 'DELETE': 0, 'TRUNCATE': 0}
    writable = []
    for t, tname in tabs:
        for p in eff:
            if q("select has_table_privilege(current_user, %s::oid, %s)", (t, p))[0][0]:
                eff[p] += 1
                if p != 'SELECT':
                    writable.append(f'{tname}:{p}')
    d.update(relations=len(tabs), relations_with_privilege=eff, writable_examples=writable[:10],
             schema_acl_has_public=bool(q("select count(*) from pg_namespace s, aclexplode(coalesce(s.nspacl, acldefault('n', s.nspowner))) a where s.nspname = %s and a.grantee = 0", (n,))[0][0]),
             public_table_grants=q("select count(*) from pg_class c join pg_namespace s on s.oid = c.relnamespace, aclexplode(c.relacl) a where s.nspname = %s and a.grantee = 0", (n,))[0][0],
             default_acls=[list(r) for r in q("select defaclobjtype, defaclacl::text from pg_default_acl d join pg_namespace s on s.oid = d.defaclnamespace where s.nspname = %s", (n,))])
    sch[n] = d
rep['schemas'] = sch
rep['functions_executable_outside_catalog'] = q("select count(*) from pg_proc p join pg_namespace s on s.oid = p.pronamespace where s.nspname !~ '^pg_' and s.nspname <> 'information_schema' and has_function_privilege(current_user, p.oid, 'EXECUTE')")[0][0]
OUT.write_text(json.dumps(rep, indent=1, default=str), encoding='utf-8')
print(json.dumps({k: rep[k] for k in ('role', 'memberships', 'member_of_any_role_transitively', 'database_privileges')}, default=str))
for n, d in sch.items():
    print(f"{n:34s} USAGE={d['USAGE']!s:5} CREATE={d['CREATE']!s:5} rels={d['relations']:3d} priv={d['relations_with_privilege']} schemaACL_PUBLIC={d['schema_acl_has_public']} publicTableGrants={d['public_table_grants']}")
