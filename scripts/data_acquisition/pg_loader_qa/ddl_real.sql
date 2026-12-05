-- Research STAGING tables for the real-data pilot/full load. Created ONLY in the isolated QA schema {schema}.
-- These are NOT business tables and NOT the final design: they mirror dss_reference.enrichment_observation_staging (sql/41) plus the
-- candidate-layer columns, with two deliberate deviations recorded in the mapping report: data_type allows DERIVED_FROM_OBSERVED, and
-- identity columns (observation_key/record_key/version) exist as proposed for a future migration.
CREATE TABLE {schema}.observation_research_staging (
    staging_id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    station_id            text        NOT NULL CHECK (btrim(station_id) <> ''),
    observation_time      timestamptz,
    observation_date      date,
    time_precision        text        NOT NULL CHECK (time_precision IN ('instant_with_offset','date_only','period_dates_only','month_only','source_unspecified')),
    parameter             text        NOT NULL CHECK (btrim(parameter) <> ''),
    value                 numeric     CHECK (value IS NULL OR value <> 'NaN'::numeric),
    unit                  text        NOT NULL CHECK (btrim(unit) <> ''),
    depth_m               numeric,
    aggregation_type      text        NOT NULL CHECK (btrim(aggregation_type) <> ''),
    source_id             text        NOT NULL CHECK (btrim(source_id) <> ''),
    event_discriminator   text,
    quality_flag          text        NOT NULL DEFAULT 'UNVERIFIED',
    data_type             text        NOT NULL CHECK (data_type IN ('OBSERVED','REPORTED_BULLETIN','DERIVED_FROM_OBSERVED')),
    source_file           text        NOT NULL CHECK (btrim(source_file) <> ''),
    source_row_number     bigint      NOT NULL CHECK (source_row_number > 0),
    source_sha256         char(64)    NOT NULL CHECK (source_sha256 ~ '^[0-9a-f]{64}$'),
    published_at          timestamptz,
    observation_key       text        NOT NULL,
    record_key            text        NOT NULL,
    version               integer     NOT NULL CHECK (version >= 1),
    prev_version          integer,
    superseded_at         timestamptz,
    loaded_at             timestamptz NOT NULL DEFAULT clock_timestamp(),
    -- candidate-layer columns
    observation_id        text        NOT NULL,
    canonical_entity_id   text,
    series_link_basis     text,
    observation_class     text        NOT NULL CHECK (observation_class IN ('A','B','C','D','E','F')),
    parameter_family      text        NOT NULL CHECK (parameter_family IN ('EC_MEASURED','SALINITY_MEASURED','SALINITY_REPORTED')),
    value_ec_ms_m_in_ec_unified numeric,
    unit_derived          boolean     NOT NULL,
    row_status            text        NOT NULL CHECK (row_status IN ('NORMALIZED_SOURCE','DERIVED_FROM_RAW')),
    measured_side         text,
    sampling_position     text,
    depth_label           text,
    period_start          date,
    period_end            date,
    source_lat            numeric,
    source_lon            numeric,
    coord_link_note       text,
    representative_coordinate_applied boolean NOT NULL,
    source_chainage_km    numeric,
    support_km            numeric,
    support_km_basis      text,
    branch                text,
    branch_link_status    text,
    branch_conflict_note  text,
    coordinate_tier       text        NOT NULL CHECK (coordinate_tier IN ('STRICT','RESEARCH','RESEARCH_CANDIDATE','SOURCE_CHAINAGE','SURVEY_GPS','UNPLACED')),
    rights_status         text        NOT NULL,
    provenance            text        NOT NULL,
    time_zone_status      text,
    CHECK ((observation_time IS NOT NULL) <> (observation_date IS NOT NULL)),
    CHECK ((version = 1) = (prev_version IS NULL)),
    CHECK (prev_version IS NULL OR prev_version = version - 1),
    CONSTRAINT uq_rs_record_version UNIQUE (record_key, version),
    CONSTRAINT fk_rs_prev_version FOREIGN KEY (record_key, prev_version) REFERENCES {schema}.observation_research_staging (record_key, version)
);
CREATE UNIQUE INDEX uq_rs_current_record ON {schema}.observation_research_staging (record_key) WHERE superseded_at IS NULL;
CREATE INDEX ix_rs_observation_key ON {schema}.observation_research_staging (observation_key);
CREATE UNIQUE INDEX uq_rs_current_observation_id ON {schema}.observation_research_staging (observation_id) WHERE superseded_at IS NULL;
CREATE INDEX ix_rs_entity_date ON {schema}.observation_research_staging (canonical_entity_id, observation_date);

-- QA layer for rows with unresolved identity conflicts: kept, never used as labels/anchors/interpolation input.
CREATE TABLE {schema}.observation_conflict_qa (
    conflict_row_id     bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    observation_id      text NOT NULL UNIQUE,
    source_dataset      text NOT NULL,
    source_station_id   text NOT NULL,
    observation_date    text,
    observation_time_local text,
    statistic           text,
    parameter           text,
    value_native        numeric,
    unit_native         text,
    source_record_id    text NOT NULL,
    conflict_group      integer NOT NULL,
    classification      text NOT NULL,
    evidence            text NOT NULL,
    handling            text NOT NULL,
    loaded_at           timestamptz NOT NULL DEFAULT clock_timestamp()
);
