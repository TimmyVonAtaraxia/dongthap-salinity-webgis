-- QA-only DDL for the idempotent staging loader. Applied ONLY inside the throw-away schema {schema}
-- (qa_observation_loader_YYYYMMDD...), never in public / dss_reference / any business schema. All objects schema-qualified.
-- Grain: one row = one SOURCE's statement (record_key) of one physical observation (observation_key), one correction version.
--   observation_key  physical observation: station, time-or-date, parameter, depth, aggregation, event discriminator (no source)
--   record_key       observation_key + source_id: publication identity; republishing the same statement keeps the same key
--   version          correction history under one record_key; exactly one current row (superseded_at IS NULL)
CREATE TABLE {schema}.observation_staging (
    staging_id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    station_id           text        NOT NULL CHECK (btrim(station_id) <> ''),
    observation_time     timestamptz,
    observation_date     date,
    time_precision       text        NOT NULL CHECK (time_precision IN ('instant_with_offset','date_only','period_dates_only','month_only','source_unspecified')),
    parameter            text        NOT NULL CHECK (btrim(parameter) <> ''),
    value                numeric     CHECK (value IS NULL OR value <> 'NaN'::numeric),
    unit                 text        NOT NULL CHECK (btrim(unit) <> ''),
    depth_m              numeric,
    aggregation_type     text        NOT NULL CHECK (btrim(aggregation_type) <> ''),
    source_id            text        NOT NULL CHECK (btrim(source_id) <> ''),
    event_discriminator  text,
    quality_flag         text        NOT NULL DEFAULT 'UNVERIFIED',
    data_type            text        NOT NULL CHECK (data_type IN ('OBSERVED','REPORTED_BULLETIN','REANALYSIS','FORECAST','SIMULATED','REMOTE_SENSING_PROXY','INTERPOLATED')),
    source_file          text        NOT NULL CHECK (btrim(source_file) <> ''),
    source_row_number    bigint      NOT NULL CHECK (source_row_number > 0),
    source_sha256        char(64)    NOT NULL CHECK (source_sha256 ~ '^[0-9a-f]{64}$'),
    published_at         timestamptz,
    observation_key      text        NOT NULL,
    record_key           text        NOT NULL,
    version              integer     NOT NULL CHECK (version >= 1),
    prev_version         integer,
    superseded_at        timestamptz,
    loaded_at            timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((observation_time IS NOT NULL) <> (observation_date IS NOT NULL)),
    CHECK ((version = 1) = (prev_version IS NULL)),
    CHECK (prev_version IS NULL OR prev_version = version - 1),
    CONSTRAINT uq_record_version UNIQUE (record_key, version),
    CONSTRAINT fk_prev_version FOREIGN KEY (record_key, prev_version) REFERENCES {schema}.observation_staging (record_key, version)
);
-- at most one CURRENT row per source statement; this is the arbiter of INSERT ... ON CONFLICT (no SELECT-first race)
CREATE UNIQUE INDEX uq_current_record ON {schema}.observation_staging (record_key) WHERE superseded_at IS NULL;
CREATE INDEX ix_observation_key ON {schema}.observation_staging (observation_key);

-- NULL semantics demonstration only (scenario 14): why natural-key UNIQUE is not used as the identity.
CREATE TABLE {schema}.null_unique_demo (
    station_id text NOT NULL, observation_date date NOT NULL, depth_m numeric,
    CONSTRAINT uq_demo_nulls_distinct UNIQUE (station_id, observation_date, depth_m)
);
