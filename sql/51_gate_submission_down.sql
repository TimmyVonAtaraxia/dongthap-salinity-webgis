-- Rollback of migration 51. Refuses to drop while any submission is stored: export or restore from backup first.
BEGIN;
SET LOCAL lock_timeout = '10s';
DO $$
DECLARE stored bigint := 0;
BEGIN
    IF current_database() <> 'dongthap_gis' THEN
        RAISE EXCEPTION 'Migration 51 is only for dongthap_gis; connected to %', current_database();
    END IF;
    IF to_regclass('dss_reference.gate_submission') IS NOT NULL THEN
        EXECUTE 'SELECT count(*) FROM dss_reference.gate_submission' INTO stored;
    END IF;
    IF stored > 0 THEN
        RAISE EXCEPTION 'Refusing rollback: % submissions are stored', stored;
    END IF;
END $$;
DROP VIEW IF EXISTS dss_reference.v_gate_submission_status;
DROP TABLE IF EXISTS dss_reference.gate_submission_file;
DROP TABLE IF EXISTS dss_reference.gate_submission_event;
DROP TABLE IF EXISTS dss_reference.gate_submission;
DROP FUNCTION IF EXISTS dss_reference.gate_submission_guard();
COMMIT;
