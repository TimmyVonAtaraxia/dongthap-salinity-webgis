-- Migration 51 (PREPARED, NOT APPLIED to the main database): citizen submissions about irrigation structures.
-- Files stay outside the database; their metadata, status and history live here. Official structure records
-- (public.irrigation_gate) are never created or changed by a submission. Safe to run twice.
-- Apply only after owner approval and a pg_dump backup. Rollback: 51_gate_submission_down.sql.
BEGIN;
SET LOCAL lock_timeout = '10s';
DO $$ BEGIN
    IF current_database() <> 'dongthap_gis' THEN
        RAISE EXCEPTION 'Migration 51 is only for dongthap_gis; connected to %', current_database();
    END IF;
    IF to_regnamespace('dss_reference') IS NULL OR to_regrole('webgis_writer') IS NULL THEN
        RAISE EXCEPTION 'Apply the DSS storage and database security migrations first';
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS dss_reference.gate_submission (
    submission_id uuid PRIMARY KEY,
    tracking_code_sha256 text NOT NULL CHECK (tracking_code_sha256 ~ '^[0-9a-f]{64}$'),
    kind text NOT NULL CHECK (kind IN ('NEW', 'SUPPLEMENT')),
    -- research catalogue id; no foreign key because most candidates are not in public.irrigation_gate
    target_gate_code text,
    gate_name text NOT NULL CHECK (char_length(btrim(gate_name)) BETWEEN 2 AND 160),
    locality text NOT NULL CHECK (char_length(btrim(locality)) BETWEEN 2 AND 160),
    geom geometry(Point, 4326),
    description text NOT NULL CHECK (char_length(description) BETWEEN 10 AND 3000),
    contact text CHECK (char_length(contact) <= 160),
    created_at timestamptz NOT NULL,
    CHECK (kind = 'NEW' OR target_gate_code IS NOT NULL)
);

CREATE TABLE IF NOT EXISTS dss_reference.gate_submission_event (
    event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    submission_id uuid NOT NULL REFERENCES dss_reference.gate_submission(submission_id),
    sequence_no integer NOT NULL CHECK (sequence_no >= 1),
    at timestamptz NOT NULL,
    actor_kind text NOT NULL CHECK (actor_kind IN ('SUBMITTER', 'REVIEWER', 'SYSTEM')),
    actor_username text,
    action text NOT NULL CHECK (action IN ('SUBMITTED', 'SUPPLEMENTED', 'FILE_ADDED', 'APPROVE', 'REJECT',
        'REQUEST_INFO', 'CONTACT_REMOVED', 'RETENTION_PURGE')),
    note text NOT NULL DEFAULT '',
    UNIQUE (submission_id, sequence_no),
    CHECK ((actor_kind = 'REVIEWER') = (actor_username IS NOT NULL))
);

CREATE TABLE IF NOT EXISTS dss_reference.gate_submission_file (
    submission_id uuid NOT NULL REFERENCES dss_reference.gate_submission(submission_id),
    storage_key text NOT NULL CHECK (storage_key ~ '^[0-9a-f]{32}\.(jpg|pdf)$'),
    original_name text NOT NULL,
    media_type text NOT NULL CHECK (media_type IN ('image/jpeg', 'application/pdf')),
    byte_count integer NOT NULL CHECK (byte_count > 0 AND byte_count <= 8388608),
    sha256 text NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    scan_status text NOT NULL CHECK (scan_status IN ('CLEAN', 'NOT_SCANNED')),
    uploaded_at timestamptz NOT NULL,
    deleted_at timestamptz,
    PRIMARY KEY (submission_id, storage_key)
);

CREATE OR REPLACE VIEW dss_reference.v_gate_submission_status AS
SELECT s.submission_id, s.kind, s.target_gate_code, s.gate_name, s.locality, s.created_at,
       CASE d.action WHEN 'APPROVE' THEN 'APPROVED' WHEN 'REJECT' THEN 'REJECTED'
            WHEN 'REQUEST_INFO' THEN 'NEEDS_INFO' ELSE 'PENDING' END AS status,
       d.at AS status_at
FROM dss_reference.gate_submission s
LEFT JOIN LATERAL (
    SELECT action, at FROM dss_reference.gate_submission_event e
    WHERE e.submission_id = s.submission_id
      AND e.action IN ('SUBMITTED', 'SUPPLEMENTED', 'FILE_ADDED', 'APPROVE', 'REJECT', 'REQUEST_INFO')
    ORDER BY e.sequence_no DESC LIMIT 1
) d ON true;

-- History is append only; a submission may only lose its contact details, a file may only be marked deleted.
CREATE OR REPLACE FUNCTION dss_reference.gate_submission_guard() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, pg_temp AS $$
BEGIN
    -- nested: a field of one table must never be evaluated for another table's row
    IF TG_OP = 'UPDATE' THEN
        IF TG_TABLE_NAME = 'gate_submission' THEN
            IF (to_jsonb(NEW) -> 'contact') = 'null'::jsonb
               AND (to_jsonb(NEW) - 'contact') = (to_jsonb(OLD) - 'contact') THEN
                RETURN NEW;
            END IF;
        ELSIF TG_TABLE_NAME = 'gate_submission_file' THEN
            IF (to_jsonb(OLD) -> 'deleted_at') = 'null'::jsonb
               AND (to_jsonb(NEW) - 'deleted_at') = (to_jsonb(OLD) - 'deleted_at') THEN
                RETURN NEW;
            END IF;
        END IF;
    END IF;
    RAISE EXCEPTION '% on % is not allowed', TG_OP, TG_TABLE_NAME USING ERRCODE = '23514';
END $$;

DROP TRIGGER IF EXISTS gate_submission_immutable ON dss_reference.gate_submission;
CREATE TRIGGER gate_submission_immutable BEFORE UPDATE OR DELETE ON dss_reference.gate_submission
    FOR EACH ROW EXECUTE FUNCTION dss_reference.gate_submission_guard();
DROP TRIGGER IF EXISTS gate_submission_event_immutable ON dss_reference.gate_submission_event;
CREATE TRIGGER gate_submission_event_immutable BEFORE UPDATE OR DELETE ON dss_reference.gate_submission_event
    FOR EACH ROW EXECUTE FUNCTION dss_reference.gate_submission_guard();
DROP TRIGGER IF EXISTS gate_submission_file_immutable ON dss_reference.gate_submission_file;
CREATE TRIGGER gate_submission_file_immutable BEFORE UPDATE OR DELETE ON dss_reference.gate_submission_file
    FOR EACH ROW EXECUTE FUNCTION dss_reference.gate_submission_guard();

-- Personal data: nothing for PUBLIC or the read-only web role.
REVOKE ALL ON dss_reference.gate_submission, dss_reference.gate_submission_event,
    dss_reference.gate_submission_file, dss_reference.v_gate_submission_status FROM PUBLIC;
GRANT SELECT, INSERT ON dss_reference.gate_submission, dss_reference.gate_submission_event,
    dss_reference.gate_submission_file TO webgis_writer;
GRANT SELECT ON dss_reference.v_gate_submission_status TO webgis_writer;
GRANT UPDATE (contact) ON dss_reference.gate_submission TO webgis_writer;
GRANT UPDATE (deleted_at) ON dss_reference.gate_submission_file TO webgis_writer;
DO $$ BEGIN
    IF to_regrole('webgis_reader') IS NOT NULL THEN
        REVOKE ALL ON dss_reference.gate_submission, dss_reference.gate_submission_event,
            dss_reference.gate_submission_file, dss_reference.v_gate_submission_status FROM webgis_reader;
    END IF;
END $$;
COMMIT;
