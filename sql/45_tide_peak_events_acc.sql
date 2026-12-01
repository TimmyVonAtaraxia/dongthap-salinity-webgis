-- Migration 45 (acceptance database only): tide peak events of the Tien Giang bulletins.
-- One row per timed peak event, one row per bulletin cell that references it (appearance), the
-- revision history of its value and the corrected daily label. Raw cells, clock text, labels and
-- original records are stored as read and never rewritten. Rows of a frozen dataset version can
-- not be inserted, updated, deleted or truncated. The writer role receives no new privilege.
-- Run inside one transaction (apply_dss_migration.py does this; with psql use --single-transaction).
DO $$ BEGIN
    IF current_database() <> 'dongthap_gis_acc' THEN
        RAISE EXCEPTION 'Migration 45 is only for dongthap_gis_acc; connected to %', current_database();
    END IF;
    IF to_regclass('dss_reference.station_observation') IS NULL
       OR to_regclass('dss_reference.v_daily_anchor_strict') IS NULL THEN
        RAISE EXCEPTION 'Apply 42-44 first';
    END IF;
END $$;

-- Generic guard for rows that carry dataset_version_id: once the version is frozen, no row may
-- be added to it, changed or removed. Migration 46 attaches it to station_observation as well.
CREATE FUNCTION dss_reference.acc_guard_frozen_rows() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') AND EXISTS (
        SELECT 1 FROM dss_reference.dataset_version WHERE dataset_version_id = OLD.dataset_version_id AND frozen) THEN
        RAISE EXCEPTION '%.%: rows of frozen dataset_version % are immutable',
            TG_TABLE_SCHEMA, TG_TABLE_NAME, OLD.dataset_version_id;
    END IF;
    IF TG_OP IN ('INSERT', 'UPDATE') AND EXISTS (
        SELECT 1 FROM dss_reference.dataset_version WHERE dataset_version_id = NEW.dataset_version_id AND frozen) THEN
        RAISE EXCEPTION '%.%: dataset_version % is frozen; load new data as a new dataset version',
            TG_TABLE_SCHEMA, TG_TABLE_NAME, NEW.dataset_version_id;
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION dss_reference.acc_block_truncate_if_frozen() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM dss_reference.dataset_version WHERE frozen) THEN
        RAISE EXCEPTION 'TRUNCATE of %.% is blocked while frozen dataset versions exist', TG_TABLE_SCHEMA, TG_TABLE_NAME;
    END IF;
    RETURN NULL;
END $$;

-- A timed peak event. The Sáng/Chiều label of the bulletin is provenance, not identity.
CREATE TABLE dss_reference.tide_peak_event (
    dataset_version_id bigint NOT NULL REFERENCES dss_reference.dataset_version(dataset_version_id),
    event_id text NOT NULL CHECK (btrim(event_id) <> ''),
    station_id bigint NOT NULL REFERENCES dss_reference.station(station_id),
    source_station_label text NOT NULL CHECK (btrim(source_station_label) <> ''),
    source_id text NOT NULL REFERENCES dss_reference.observation_source(source_id),
    peak_time timestamptz,
    peak_time_local_text text,
    nominal_time timestamptz,
    nominal_time_local_text text,
    time_zone text NOT NULL CHECK (time_zone = 'Asia/Ho_Chi_Minh'),
    time_method text NOT NULL CHECK (btrim(time_method) <> ''),
    time_dev_h numeric CHECK (time_dev_h IS NULL OR time_dev_h >= 0),
    time_status text NOT NULL CHECK (time_status IN ('INFERRED_HIGH', 'INFERRED_LOW', 'UNRESOLVED')),
    calendar_date date,
    nominal_date date,
    value_first_published_g_l numeric NOT NULL CHECK (value_first_published_g_l >= 0),
    ec_first_published_ms_m double precision NOT NULL
        CHECK (ec_first_published_ms_m >= 0 AND ec_first_published_ms_m < 'Infinity'::double precision),
    first_seen_article text NOT NULL CHECK (btrim(first_seen_article) <> ''),
    first_seen_created_local timestamp NOT NULL,
    first_seen_created_raw text NOT NULL,
    value_latest_g_l numeric NOT NULL CHECK (value_latest_g_l >= 0),
    ec_latest_ms_m double precision NOT NULL CHECK (ec_latest_ms_m >= 0 AND ec_latest_ms_m < 'Infinity'::double precision),
    latest_article text NOT NULL CHECK (btrim(latest_article) <> ''),
    n_appearances integer NOT NULL CHECK (n_appearances >= 1),
    n_revisions integer NOT NULL CHECK (n_revisions >= 1),
    n_label_variants integer NOT NULL CHECK (n_label_variants >= 1),
    flags text[] NOT NULL DEFAULT '{}',
    loaded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (dataset_version_id, event_id),
    CHECK ((time_status = 'UNRESOLVED') = (peak_time IS NULL)),
    CHECK ((peak_time IS NULL) = (calendar_date IS NULL)),
    CHECK (peak_time IS NULL OR (peak_time AT TIME ZONE 'Asia/Ho_Chi_Minh')::date = calendar_date),
    CHECK ((nominal_time IS NULL) = (nominal_date IS NULL)),
    CHECK (flags <@ ARRAY['LABEL_SWITCHED', 'AM_PM_DOUBLE_COUNTED', 'REVISED', 'PARSER_HEADER_SHIFT',
                          'TIME_DEV_GT_6H', 'NO_TIME', 'MALFORMED_CLOCK_TEXT', 'BOUNDARY_07H']::text[]),
    CHECK ((n_revisions > 1) = ('REVISED' = ANY (flags)))
);
CREATE INDEX tide_peak_event_station_date_idx ON dss_reference.tide_peak_event(station_id, calendar_date);

-- One row per bulletin cell that references an event. Republication (same value and clock) and
-- correction (same aligned column, value changed) stay distinguishable through appearance_kind.
-- observation_id links the cell to the station_observation row of the ec_unified row it produced.
CREATE TABLE dss_reference.event_appearance (
    dataset_version_id bigint NOT NULL,
    event_id text NOT NULL,
    article_id text NOT NULL CHECK (btrim(article_id) <> ''),
    bulletin_column integer NOT NULL CHECK (bulletin_column >= 0),
    dup_row integer NOT NULL CHECK (dup_row >= 0),
    source_station_label text NOT NULL CHECK (btrim(source_station_label) <> ''),
    raw_cell text NOT NULL,
    value_g_l numeric CHECK (value_g_l IS NULL OR value_g_l >= 0),
    clock_min numeric CHECK (clock_min IS NULL OR clock_min >= 0),
    created_local timestamp NOT NULL,
    created_local_raw text NOT NULL,
    report_date date NOT NULL,
    label_phase_reparsed text NOT NULL,
    label_date_reparsed date,
    parser_aggregation text,
    parser_label_mismatch boolean NOT NULL,
    observed_salinity_line integer CHECK (observed_salinity_line IS NULL OR observed_salinity_line >= 2),
    ec_unified_source_row integer CHECK (ec_unified_source_row IS NULL OR ec_unified_source_row >= 2),
    ec_unified_aggregation text,
    ec_unified_observation_date date,
    observation_id bigint REFERENCES dss_reference.station_observation(observation_id),
    link_kind text NOT NULL CHECK (btrim(link_kind) <> ''),
    appearance_kind text NOT NULL CHECK (appearance_kind IN
        ('FIRST', 'REPUBLISH', 'REPUBLISH_COLUMN_SHIFT', 'CORRECTION', 'BLANK_CELL')),
    loaded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (dataset_version_id, event_id, article_id, bulletin_column, dup_row),
    FOREIGN KEY (dataset_version_id, event_id) REFERENCES dss_reference.tide_peak_event(dataset_version_id, event_id),
    UNIQUE (dataset_version_id, observation_id),
    CHECK ((appearance_kind = 'BLANK_CELL') = (value_g_l IS NULL)),
    CHECK ((ec_unified_source_row IS NULL) = (observation_id IS NULL)),
    CHECK ((ec_unified_source_row IS NULL) = (ec_unified_aggregation IS NULL)),
    CHECK ((ec_unified_source_row IS NULL) = (ec_unified_observation_date IS NULL))
);
CREATE INDEX event_appearance_observation_idx ON dss_reference.event_appearance(observation_id);

-- The linked observation must be the ec_unified row the cell produced: same source, station,
-- source row, aggregation and date.
CREATE FUNCTION dss_reference.acc_check_appearance_link() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.observation_id IS NOT NULL AND NOT EXISTS (
        SELECT 1
        FROM dss_reference.station_observation o
        JOIN dss_reference.tide_peak_event e
          ON e.dataset_version_id = NEW.dataset_version_id AND e.event_id = NEW.event_id
        WHERE o.observation_id = NEW.observation_id
          AND o.source_id = e.source_id
          AND o.station_id = e.station_id
          AND o.source_row = NEW.ec_unified_source_row
          AND o.aggregation_type = NEW.ec_unified_aggregation
          AND o.observation_date = NEW.ec_unified_observation_date) THEN
        RAISE EXCEPTION 'event_appearance %/% article %: observation % is not the ec_unified row %',
            NEW.dataset_version_id, NEW.event_id, NEW.article_id, NEW.observation_id, NEW.ec_unified_source_row;
    END IF;
    RETURN NEW;
END $$;

-- Value history of an event. Revision 1 is the first published value; revision n corrects n-1.
CREATE TABLE dss_reference.event_revision (
    dataset_version_id bigint NOT NULL,
    event_id text NOT NULL,
    revision_no integer NOT NULL CHECK (revision_no >= 1),
    article_id text NOT NULL CHECK (btrim(article_id) <> ''),
    created_local timestamp NOT NULL,
    created_local_raw text NOT NULL,
    value_g_l numeric NOT NULL CHECK (value_g_l >= 0),
    ec_ms_m double precision NOT NULL CHECK (ec_ms_m >= 0 AND ec_ms_m < 'Infinity'::double precision),
    raw_cell text NOT NULL,
    correction_of_article text,
    correction_of_revision_no integer,
    reason text NOT NULL CHECK (reason IN ('FIRST_PUBLISHED', 'SOURCE_REVISION', 'REVISED_AFTER_WINDOW')),
    loaded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (dataset_version_id, event_id, revision_no),
    FOREIGN KEY (dataset_version_id, event_id) REFERENCES dss_reference.tide_peak_event(dataset_version_id, event_id),
    FOREIGN KEY (dataset_version_id, event_id, correction_of_revision_no)
        REFERENCES dss_reference.event_revision(dataset_version_id, event_id, revision_no),
    CHECK ((revision_no = 1) = (reason = 'FIRST_PUBLISHED')),
    CHECK ((revision_no = 1) = (correction_of_revision_no IS NULL)),
    CHECK (correction_of_revision_no IS NULL OR correction_of_revision_no = revision_no - 1),
    CHECK ((correction_of_revision_no IS NULL) = (correction_of_article IS NULL))
);

-- Corrected daily label per station and Asia/Ho_Chi_Minh calendar day, as built by
-- build_peak_events.py. The label value is the max of the first-published event values; the
-- latest values are kept separately and are not the label.
CREATE TABLE dss_reference.daily_peak_label (
    dataset_version_id bigint NOT NULL REFERENCES dss_reference.dataset_version(dataset_version_id),
    station_id bigint NOT NULL REFERENCES dss_reference.station(station_id),
    source_station_label text NOT NULL CHECK (btrim(source_station_label) <> ''),
    label_date date NOT NULL,
    season text NOT NULL CHECK (btrim(season) <> ''),
    status text NOT NULL CHECK (status IN
        ('COMPLETE', 'INCOMPLETE', 'INVALID_PAIR_SPACING', 'UNDETERMINED', 'NOT_EVENT_RESOLVED')),
    n_events integer NOT NULL CHECK (n_events >= 0),
    ec_max_first_published_ms_m double precision
        CHECK (ec_max_first_published_ms_m IS NULL OR ec_max_first_published_ms_m >= 0),
    ec_max_latest_ms_m double precision CHECK (ec_max_latest_ms_m IS NULL OR ec_max_latest_ms_m >= 0),
    event_ids text[] NOT NULL DEFAULT '{}',
    peak_times text[] NOT NULL DEFAULT '{}',
    flags text[] NOT NULL DEFAULT '{}',
    loaded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (dataset_version_id, station_id, label_date),
    CHECK (status <> 'COMPLETE' OR (ec_max_first_published_ms_m IS NOT NULL AND n_events >= 2
                                    AND cardinality(event_ids) = n_events)),
    CHECK (status <> 'NOT_EVENT_RESOLVED' OR (ec_max_first_published_ms_m IS NULL AND cardinality(event_ids) = 0))
);

CREATE TABLE dss_reference.daily_peak_label_event (
    dataset_version_id bigint NOT NULL,
    station_id bigint NOT NULL,
    label_date date NOT NULL,
    event_id text NOT NULL,
    ordinal integer NOT NULL CHECK (ordinal >= 1),
    PRIMARY KEY (dataset_version_id, station_id, label_date, event_id),
    FOREIGN KEY (dataset_version_id, station_id, label_date)
        REFERENCES dss_reference.daily_peak_label(dataset_version_id, station_id, label_date),
    FOREIGN KEY (dataset_version_id, event_id) REFERENCES dss_reference.tide_peak_event(dataset_version_id, event_id)
);
CREATE INDEX daily_peak_label_event_event_idx ON dss_reference.daily_peak_label_event(dataset_version_id, event_id);

DO $$
DECLARE t text;
BEGIN
    FOREACH t IN ARRAY ARRAY['tide_peak_event', 'event_appearance', 'event_revision', 'daily_peak_label',
                             'daily_peak_label_event'] LOOP
        EXECUTE format('CREATE TRIGGER acc_%s_frozen BEFORE INSERT OR UPDATE OR DELETE ON dss_reference.%I '
                       'FOR EACH ROW EXECUTE FUNCTION dss_reference.acc_guard_frozen_rows()', t, t);
        EXECUTE format('CREATE TRIGGER acc_%s_no_truncate BEFORE TRUNCATE ON dss_reference.%I '
                       'FOR EACH STATEMENT EXECUTE FUNCTION dss_reference.acc_block_truncate_if_frozen()', t, t);
    END LOOP;
END $$;
CREATE TRIGGER acc_event_appearance_link
    BEFORE INSERT OR UPDATE ON dss_reference.event_appearance
    FOR EACH ROW EXECUTE FUNCTION dss_reference.acc_check_appearance_link();

-- Daily label for readers: a value only for COMPLETE days; the check column compares the stored
-- value with the max first-published value of the linked events.
CREATE VIEW dss_reference.v_daily_peak_label AS
SELECT dv.dataset_code, s.canonical_station, l.station_id, l.label_date, l.season, l.status,
       CASE WHEN l.status = 'COMPLETE' THEN l.ec_max_first_published_ms_m END AS value_ec_ms_m,
       'FIRST_PUBLISHED_MAX'::text AS value_basis,
       CASE WHEN l.status = 'COMPLETE' THEN l.ec_max_latest_ms_m END AS latest_ec_ms_m_not_label,
       l.n_events, l.event_ids, l.peak_times, l.flags,
       ev.events_max_first_published_ms_m,
       (l.status <> 'COMPLETE'
        OR abs(l.ec_max_first_published_ms_m - ev.events_max_first_published_ms_m) <= 1e-6) AS value_consistent_with_events
FROM dss_reference.daily_peak_label l
JOIN dss_reference.station s USING (station_id)
JOIN dss_reference.dataset_version dv USING (dataset_version_id)
LEFT JOIN LATERAL (
    SELECT max(e.ec_first_published_ms_m) AS events_max_first_published_ms_m
    FROM dss_reference.daily_peak_label_event le
    JOIN dss_reference.tide_peak_event e USING (dataset_version_id, event_id)
    WHERE le.dataset_version_id = l.dataset_version_id AND le.station_id = l.station_id
      AND le.label_date = l.label_date
) ev ON true;

COMMENT ON TABLE dss_reference.tide_peak_event IS
    'Acceptance DB: timed tide peak event (ec_peak_events_20261201); first-published and latest values kept apart.';
COMMENT ON TABLE dss_reference.event_appearance IS
    'Acceptance DB: every bulletin cell referencing an event; FIRST/REPUBLISH/REPUBLISH_COLUMN_SHIFT/CORRECTION/BLANK_CELL.';
COMMENT ON TABLE dss_reference.event_revision IS
    'Acceptance DB: value history of an event; revision n corrects revision n-1.';
COMMENT ON TABLE dss_reference.daily_peak_label IS
    'Acceptance DB: corrected daily label; value = max first-published event value, only meaningful when COMPLETE.';

REVOKE ALL ON dss_reference.tide_peak_event, dss_reference.event_appearance, dss_reference.event_revision,
    dss_reference.daily_peak_label, dss_reference.daily_peak_label_event, dss_reference.v_daily_peak_label
    FROM PUBLIC, webgis_reader, webgis_writer;
GRANT SELECT ON dss_reference.v_daily_peak_label TO webgis_reader;
