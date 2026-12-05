-- Read-only schema audit for the owner to run on the main database. Reads catalog metadata and row estimates only;
-- no table contents, no personal data, nothing is changed. Run with a role that may connect, for example:
--   psql -h localhost -d dongthap_gis -U <role> -f scripts/db/audit_schema_readonly.sql -o schema_audit.txt
BEGIN;
SET TRANSACTION READ ONLY;
SELECT current_database() AS database, current_user AS role, version() AS server;
SELECT n.nspname AS schema, c.relname AS object,
       CASE c.relkind WHEN 'r' THEN 'table' WHEN 'v' THEN 'view' WHEN 'm' THEN 'matview' ELSE c.relkind::text END AS kind,
       c.reltuples::bigint AS estimated_rows
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r', 'v', 'm') AND n.nspname NOT IN ('pg_catalog', 'information_schema')
ORDER BY 1, 2;
SELECT table_schema, table_name, column_name, data_type, is_nullable
FROM information_schema.columns
WHERE table_schema IN ('public', 'dss_reference', 'webgis_security', 'webgis_research')
ORDER BY table_schema, table_name, ordinal_position;
SELECT conrelid::regclass AS relation, conname, pg_get_constraintdef(oid) AS definition
FROM pg_constraint
WHERE connamespace::regnamespace::text IN ('public', 'dss_reference', 'webgis_research')
ORDER BY 1, 2;
SELECT to_regclass('public.irrigation_gate') IS NOT NULL AS has_irrigation_gate,
       to_regclass('dss_reference.field_measurement') IS NOT NULL AS has_field_measurement,
       to_regclass('dss_reference.station_observation') IS NOT NULL AS has_station_observation,
       to_regclass('dss_reference.gate_submission') IS NOT NULL AS has_gate_submission;
ROLLBACK;
