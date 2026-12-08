-- 53: Schema prospective: ban sao trong PostgreSQL cua so phat hanh du bao trien vong, diem cham,
--     moc neo hash, EC live va su kien chay (V2 chinh thuc, V4/V5 shadow).
-- Chay qua: python scripts/db/apply_dss_migration.py --file sql/53_prospective_store.sql --version 53_prospective_store --apply
-- Ban goc van la cac tep CSV/JSONL (chuoi hash + commit Git hang tuan). Bang o day la ban sao do
-- scripts/db/sync_prospective.py nap vao; khong tu sua, khong xoa, khong dung de phat hanh.
-- Rollback: sql/53_prospective_store_down.sql (tu choi neu da co du lieu, tru khi dat prospective.force_drop_data=on).

DO $$
BEGIN
    IF current_database() <> 'dongthap_gis' THEN
        RAISE EXCEPTION 'Migration 53 chi chay tren dongthap_gis. Dang o: %', current_database();
    END IF;
    IF to_regnamespace('prospective') IS NOT NULL THEN
        RAISE EXCEPTION 'Schema prospective da ton tai; khong chay lai migration 53.';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'webgis_reader') THEN
        RAISE EXCEPTION 'Thieu role webgis_reader (sql/31_database_security.sql).';
    END IF;
END $$;

CREATE SCHEMA prospective;
COMMENT ON SCHEMA prospective IS
    'Ban sao chi-them cua so phat hanh du bao trien vong va nhan EC live. Ban goc: data/prospective/*.csv va log V4/V5.';

-- ---------------------------------------------------------------------------
-- 0. Moi lan dong bo
-- ---------------------------------------------------------------------------
CREATE TABLE prospective.sync_run (
    sync_run_id uuid PRIMARY KEY,
    started_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz,
    status varchar(12) NOT NULL DEFAULT 'RUNNING' CHECK (status IN ('RUNNING', 'OK', 'FAILED')),
    git_commit varchar(40),
    host text,
    files jsonb NOT NULL DEFAULT '[]'::jsonb,
    inserted jsonb NOT NULL DEFAULT '{}'::jsonb,
    message text,
    CHECK ((status = 'RUNNING') = (finished_at IS NULL))
);

-- ---------------------------------------------------------------------------
-- 1. So phat hanh (moi dong CSV giu nguyen chuoi trong raw_row de tinh lai row_sha256)
-- ---------------------------------------------------------------------------
CREATE TABLE prospective.issue (
    track varchar(16) NOT NULL CHECK (track IN ('V2', 'V4_SHADOW', 'V5_SHADOW')),
    line_no integer NOT NULL CHECK (line_no >= 1),
    issue_id text NOT NULL,
    protocol_id text NOT NULL,
    issued_at_utc timestamptz NOT NULL,
    issue_date date NOT NULL,
    station varchar(32) NOT NULL,
    h smallint NOT NULL CHECK (h BETWEEN 0 AND 60),
    target_date date NOT NULL,
    status varchar(32) NOT NULL,
    model text,
    ec_ms_m double precision,
    persistence_ec_ms_m double precision,
    ec_age_days double precision,
    model_sha256 varchar(64),
    prev_row_sha256 varchar(64) NOT NULL,
    row_sha256 char(64) NOT NULL CHECK (row_sha256 ~ '^[0-9a-f]{64}$'),
    raw_row jsonb NOT NULL,
    source_file text NOT NULL,
    sync_run_id uuid NOT NULL REFERENCES prospective.sync_run (sync_run_id),
    loaded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (track, row_sha256),
    UNIQUE (track, line_no),
    UNIQUE (track, issue_id)
);
CREATE INDEX issue_station_date_idx ON prospective.issue (track, station, issue_date);

-- ---------------------------------------------------------------------------
-- 2. Diem cham: moi lan noi dung dong thay doi them mot su kien (PENDING -> COMPLETE ...)
-- ---------------------------------------------------------------------------
CREATE TABLE prospective.score_event (
    score_event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    track varchar(16) NOT NULL CHECK (track IN ('V2', 'V4_SHADOW', 'V5_SHADOW')),
    score_file varchar(16) NOT NULL CHECK (score_file IN ('scores', 'partial_scores')),
    issue_id text NOT NULL,
    label_status varchar(24),
    observed_ec_ms_m double precision,
    abs_error double precision,
    persistence_abs_error double precision,
    eligible boolean,
    row_sha256 char(64) NOT NULL,
    raw_row jsonb NOT NULL,
    sync_run_id uuid NOT NULL REFERENCES prospective.sync_run (sync_run_id),
    loaded_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX score_event_issue_idx ON prospective.score_event (track, score_file, issue_id, score_event_id DESC);

-- ---------------------------------------------------------------------------
-- 3. Moc neo hash cua so phat hanh
-- ---------------------------------------------------------------------------
CREATE TABLE prospective.log_anchor (
    track varchar(16) NOT NULL CHECK (track IN ('V2', 'V4_SHADOW', 'V5_SHADOW')),
    line_no integer NOT NULL CHECK (line_no >= 1),
    anchor_sha256 char(64) NOT NULL,
    anchored_at_utc timestamptz,
    raw_row jsonb NOT NULL,
    sync_run_id uuid NOT NULL REFERENCES prospective.sync_run (sync_run_id),
    loaded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (track, anchor_sha256),
    UNIQUE (track, line_no)
);

-- ---------------------------------------------------------------------------
-- 4. EC live da tach tu ban tin (tep tho van o data/live/<nguon>/<thoi diem>/)
-- ---------------------------------------------------------------------------
CREATE TABLE prospective.live_ec (
    station varchar(32) NOT NULL,
    observation_date date NOT NULL,
    observation_time_local text,
    aggregation varchar(32) NOT NULL,
    ec_ms_m double precision,
    source_id varchar(32) NOT NULL,
    source_file text,
    source_row text,
    retrieved_at_utc timestamptz NOT NULL,
    first_seen_utc timestamptz,
    revised boolean,
    row_sha256 char(64) NOT NULL,
    raw_row jsonb NOT NULL,
    sync_run_id uuid NOT NULL REFERENCES prospective.sync_run (sync_run_id),
    loaded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (station, observation_date, aggregation, source_id, retrieved_at_utc)
);

-- ---------------------------------------------------------------------------
-- 5. Su kien chay (events.jsonl V2, shadow_events.csv V5)
-- ---------------------------------------------------------------------------
CREATE TABLE prospective.run_event (
    track varchar(16) NOT NULL CHECK (track IN ('V2', 'V4_SHADOW', 'V5_SHADOW')),
    source_file text NOT NULL,
    line_no integer NOT NULL CHECK (line_no >= 1),
    event_sha256 char(64) NOT NULL,
    at_utc timestamptz,
    event varchar(64),
    run_id text,
    payload jsonb NOT NULL,
    sync_run_id uuid NOT NULL REFERENCES prospective.sync_run (sync_run_id),
    loaded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (track, source_file, line_no)
);

-- ---------------------------------------------------------------------------
-- 6. Chi them: chan sua/xoa du lieu da nap; sync_run chi duoc cap nhat dong dang RUNNING
-- ---------------------------------------------------------------------------
CREATE FUNCTION prospective.block_change()
RETURNS trigger LANGUAGE plpgsql
SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'prospective.% chi cho phep INSERT (ban sao chi-them).', TG_TABLE_NAME;
END;
$$;

CREATE FUNCTION prospective.guard_sync_run()
RETURNS trigger LANGUAGE plpgsql
SET search_path = pg_catalog AS $$
BEGIN
    IF TG_OP = 'UPDATE' AND OLD.status = 'RUNNING' AND NEW.sync_run_id = OLD.sync_run_id
       AND NEW.started_at = OLD.started_at THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'prospective.sync_run: chi duoc dong mot lan chay dang RUNNING.';
END;
$$;

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['issue', 'score_event', 'log_anchor', 'live_ec', 'run_event'] LOOP
        EXECUTE format('CREATE TRIGGER %I_append_only BEFORE UPDATE OR DELETE ON prospective.%I '
                       'FOR EACH ROW EXECUTE FUNCTION prospective.block_change()', t, t);
        EXECUTE format('CREATE TRIGGER %I_no_truncate BEFORE TRUNCATE ON prospective.%I '
                       'FOR EACH STATEMENT EXECUTE FUNCTION prospective.block_change()', t, t);
    END LOOP;
END $$;
CREATE TRIGGER sync_run_guard BEFORE UPDATE OR DELETE ON prospective.sync_run
FOR EACH ROW EXECUTE FUNCTION prospective.guard_sync_run();
CREATE TRIGGER sync_run_no_truncate BEFORE TRUNCATE ON prospective.sync_run
FOR EACH STATEMENT EXECUTE FUNCTION prospective.block_change();

-- ---------------------------------------------------------------------------
-- 7. View doc
-- ---------------------------------------------------------------------------
CREATE VIEW prospective.v_score_latest AS
SELECT DISTINCT ON (track, score_file, issue_id) *
FROM prospective.score_event
ORDER BY track, score_file, issue_id, score_event_id DESC;

CREATE VIEW prospective.v_freshness AS
SELECT t.track,
       (SELECT count(*) FROM prospective.issue i WHERE i.track = t.track) AS issue_rows,
       (SELECT max(issued_at_utc) FROM prospective.issue i WHERE i.track = t.track) AS last_issued_at_utc,
       (SELECT max(loaded_at) FROM prospective.issue i WHERE i.track = t.track) AS last_loaded_at,
       (SELECT max(retrieved_at_utc) FROM prospective.live_ec) AS last_live_retrieved_at_utc,
       (SELECT s.status FROM prospective.sync_run s ORDER BY s.started_at DESC LIMIT 1) AS last_sync_status,
       (SELECT s.finished_at FROM prospective.sync_run s WHERE s.status = 'OK'
         ORDER BY s.started_at DESC LIMIT 1) AS last_sync_ok_at
FROM (VALUES ('V2'), ('V4_SHADOW'), ('V5_SHADOW')) AS t(track);

-- ---------------------------------------------------------------------------
-- 8. Quyen
-- ---------------------------------------------------------------------------
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'prospective_writer') THEN
        CREATE ROLE prospective_writer NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
    END IF;
END $$;
COMMENT ON ROLE prospective_writer IS 'Nhom quyen ghi cho dong bo so trien vong; chi INSERT trong schema prospective.';

REVOKE ALL ON SCHEMA prospective FROM PUBLIC;
GRANT USAGE ON SCHEMA prospective TO webgis_reader, prospective_writer;
GRANT SELECT ON ALL TABLES IN SCHEMA prospective TO webgis_reader, prospective_writer;
GRANT INSERT ON prospective.issue, prospective.score_event, prospective.log_anchor,
                prospective.live_ec, prospective.run_event TO prospective_writer;
GRANT INSERT, UPDATE ON prospective.sync_run TO prospective_writer;
