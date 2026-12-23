-- Read-only precheck for the owner before any admin step on dongthap_gis / dongthap_gis_acc.
-- It only reads catalogs and statistics inside one READ ONLY transaction and ends with ROLLBACK.
-- Run it once per database, with the role that will run the step:
--   psql -X -w -d dongthap_gis     -f scripts\db\acc_precheck_readonly.sql   (before pg_dump)
--   psql -X -w -d dongthap_gis_acc -f scripts\db\acc_precheck_readonly.sql   (before migrations / loader)
-- -w: never prompt; the password comes from the configured pgpass file. Use -W instead to be prompted.
\set ON_ERROR_STOP on
\pset pager off
BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY;

\echo '== 1. Where am I connected (host, port, database, role)'
SELECT now() AS checked_at, current_database() AS database, current_user, session_user,
       coalesce(inet_server_addr()::text, 'local socket') AS server_host, inet_server_port() AS server_port,
       current_database() = 'dongthap_gis_acc' AS is_acceptance_db,
       pg_is_in_recovery() AS server_is_standby, current_setting('server_version') AS server_version;

\echo '== 2. CONNECT privilege on both databases, effective (includes PUBLIC and inherited membership)'
SELECT d.datname, r.rolname, r.rolcanlogin, r.rolsuper,
       has_database_privilege(r.oid, d.oid, 'CONNECT') AS can_connect,
       has_database_privilege(r.oid, d.oid, 'CREATE') AS can_create_schema,
       has_database_privilege(r.oid, d.oid, 'TEMPORARY') AS can_temp,
       d.datacl::text AS database_acl
FROM pg_database d
CROSS JOIN pg_roles r
WHERE d.datname IN ('dongthap_gis', 'dongthap_gis_acc')
  AND (r.rolname IN ('webgis_reader', 'webgis_writer') OR r.rolname = current_user OR r.rolcanlogin)
  AND r.rolname NOT LIKE 'pg\_%'
ORDER BY d.datname, r.rolname;

\echo '== 3. Role membership: which login roles inherit webgis_reader / webgis_writer'
SELECT r.rolname AS login_role, g.rolname AS group_role,
       pg_has_role(r.oid, g.oid, 'MEMBER') AS is_member,
       pg_has_role(r.oid, g.oid, 'USAGE') AS inherits_privileges
FROM pg_roles r
CROSS JOIN pg_roles g
WHERE r.rolcanlogin AND g.rolname IN ('webgis_reader', 'webgis_writer')
ORDER BY 1, 2;

\echo '== 4. Table privileges of the application roles and the current role (this database)'
SELECT n.nspname AS schema_name, c.relname AS object_name, c.relkind, ro.rolname,
       has_table_privilege(ro.oid, c.oid, 'SELECT') AS sel,
       has_table_privilege(ro.oid, c.oid, 'INSERT') AS ins,
       has_table_privilege(ro.oid, c.oid, 'UPDATE') AS upd,
       has_table_privilege(ro.oid, c.oid, 'DELETE') AS del,
       has_table_privilege(ro.oid, c.oid, 'TRUNCATE') AS trunc
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
CROSS JOIN pg_roles ro
WHERE c.relkind IN ('r', 'p', 'v', 'm')
  AND n.nspname NOT IN ('pg_catalog', 'information_schema', 'pg_toast', 'tiger', 'tiger_data', 'topology')
  AND (ro.rolname IN ('webgis_reader', 'webgis_writer') OR ro.rolname = current_user)
ORDER BY 1, 2, 4;

\echo '== 5. Schema privileges (USAGE / CREATE)'
SELECT n.nspname, ro.rolname,
       has_schema_privilege(ro.oid, n.oid, 'USAGE') AS usage,
       has_schema_privilege(ro.oid, n.oid, 'CREATE') AS can_create
FROM pg_namespace n
CROSS JOIN pg_roles ro
WHERE n.nspname IN ('public', 'dss_reference', 'research_evidence', 'webgis_research', 'webgis_security')
  AND (ro.rolname IN ('webgis_reader', 'webgis_writer') OR ro.rolname = current_user)
ORDER BY 1, 2;

\echo '== 6. Size: compare with free disk space of the backup drive and of the data directory drive'
SELECT d.datname, pg_database_size(d.oid) AS size_bytes, pg_size_pretty(pg_database_size(d.oid)) AS size
FROM pg_database d
WHERE d.datname IN ('dongthap_gis', 'dongthap_gis_acc')
ORDER BY 1;

\echo '== 7. Running system: sessions per database and application (scheduler, API) right now'
SELECT datname, application_name, usename, state, count(*) AS sessions,
       max(now() - xact_start) AS longest_open_transaction
FROM pg_stat_activity
WHERE datname IS NOT NULL
GROUP BY 1, 2, 3, 4
ORDER BY 1, 2, 3, 4;

\echo '== 8. Snapshot and WAL position at this moment (record them with the dump start time)'
SELECT now() AS captured_at, pg_current_snapshot() AS current_snapshot,
       CASE WHEN pg_is_in_recovery() THEN NULL ELSE pg_current_wal_lsn() END AS current_wal_lsn;

\echo '== 9. Migration state and acceptance objects present in this database'
SELECT version, sha256, applied_at FROM dss_reference.schema_migrations ORDER BY version;
SELECT t.name, to_regclass('dss_reference.' || t.name) IS NOT NULL AS present
FROM (VALUES ('station'), ('station_observation'), ('v_daily_anchor_strict'), ('tide_peak_event'),
             ('v_observation_analysis'), ('v_station_location_current_v4'), ('station_river_association'),
             ('enrichment_observation_staging')) AS t(name)
ORDER BY 1;

\echo '== 10. Frozen dataset versions (acceptance DB only; NULL elsewhere)'
SELECT CASE WHEN to_regclass('dss_reference.dataset_version') IS NULL THEN NULL
            ELSE (xpath('/row/n/text()', query_to_xml(
                'SELECT count(*) FILTER (WHERE frozen) AS n FROM dss_reference.dataset_version', false, true, '')))[1]::text
       END AS frozen_dataset_versions;

ROLLBACK;
