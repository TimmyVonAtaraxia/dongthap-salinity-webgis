-- File-QA-gated research staging. Do not apply before source manifests are reviewed.
DO $$ BEGIN
    IF current_database() <> 'dongthap_gis' THEN
        RAISE EXCEPTION 'Wrong database for enrichment staging: %', current_database();
    END IF;
END $$;

CREATE TABLE IF NOT EXISTS dss_reference.enrichment_observation_staging (
    staging_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    station_id text NOT NULL CHECK (btrim(station_id) <> ''),
    observation_time timestamptz,
    observation_date date,
    time_precision text NOT NULL CHECK (time_precision IN
        ('instant_with_offset','date_only','period_dates_only','month_only','source_unspecified')),
    available_at timestamptz,
    available_at_status text NOT NULL DEFAULT 'unknown'
        CHECK (available_at_status IN ('known','unknown','model_available_before_observation')),
    parameter text NOT NULL CHECK (btrim(parameter) <> ''),
    value numeric,
    unit text NOT NULL CHECK (btrim(unit) <> ''),
    depth_m numeric,
    aggregation_type text NOT NULL CHECK (btrim(aggregation_type) <> ''),
    source_id text NOT NULL CHECK (btrim(source_id) <> ''),
    quality_flag text NOT NULL DEFAULT 'UNVERIFIED',
    data_type text NOT NULL CHECK (data_type IN ('OBSERVED','REPORTED_BULLETIN',
        'REANALYSIS','FORECAST','SIMULATED','REMOTE_SENSING_PROXY','INTERPOLATED')),
    source_file text NOT NULL CHECK (btrim(source_file) <> ''),
    source_row_number bigint NOT NULL CHECK (source_row_number > 0),
    source_sha256 char(64) NOT NULL CHECK (source_sha256 ~ '^[0-9a-f]{64}$'),
    manifest_path text NOT NULL CHECK (btrim(manifest_path) <> ''),
    loaded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((observation_time IS NOT NULL) <> (observation_date IS NOT NULL)),
    CHECK ((available_at_status = 'known') = (available_at IS NOT NULL)),
    CHECK (value IS NULL OR value <> 'NaN'::numeric)
);

CREATE INDEX IF NOT EXISTS enrichment_staging_station_time_idx
    ON dss_reference.enrichment_observation_staging(station_id, observation_time, observation_date);
CREATE INDEX IF NOT EXISTS enrichment_staging_source_idx
    ON dss_reference.enrichment_observation_staging(source_id, source_file);

COMMENT ON TABLE dss_reference.enrichment_observation_staging IS
    'Research import staging only. No automatic promotion into observations, training labels, or served forecasts.';
REVOKE ALL ON dss_reference.enrichment_observation_staging FROM PUBLIC, webgis_reader, webgis_writer;
REVOKE ALL ON SEQUENCE dss_reference.enrichment_observation_staging_staging_id_seq
    FROM PUBLIC, webgis_reader, webgis_writer;
