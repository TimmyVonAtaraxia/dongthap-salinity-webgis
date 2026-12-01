-- Migration 43 (acceptance database only): one row per source row of a dataset version.
-- Original parameter/value/unit and the conversion are kept beside ec_ms_m.
-- Rows of a frozen dataset version cannot be updated, deleted or truncated.
DO $$ BEGIN
    IF current_database() <> 'dongthap_gis_acc' THEN
        RAISE EXCEPTION 'Migration 43 is only for dongthap_gis_acc; connected to %', current_database();
    END IF;
    IF to_regclass('dss_reference.dataset_version') IS NULL OR to_regclass('dss_reference.station') IS NULL THEN
        RAISE EXCEPTION 'Apply 42_station_master_acc.sql first';
    END IF;
END $$;

CREATE TABLE dss_reference.station_observation (
    observation_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dataset_version_id bigint NOT NULL REFERENCES dss_reference.dataset_version(dataset_version_id),
    source_file text NOT NULL CHECK (btrim(source_file) <> ''),
    source_row integer NOT NULL CHECK (source_row >= 2),
    source_id text NOT NULL REFERENCES dss_reference.observation_source(source_id),
    source_station_code text NOT NULL CHECK (btrim(source_station_code) <> ''),
    station_id bigint NOT NULL REFERENCES dss_reference.station(station_id),
    unified_station text NOT NULL CHECK (btrim(unified_station) <> ''),
    original_parameter text NOT NULL CHECK (original_parameter IN ('conductivity', 'salinity')),
    original_value numeric CHECK (original_value IS NULL OR (original_value >= 0 AND original_value <> 'NaN'::numeric)),
    original_value_status text NOT NULL CHECK (original_value_status IN ('SOURCE_ROW', 'RECOVERED_INVERSE_CONVERSION')),
    original_unit text NOT NULL CHECK (original_unit IN ('mS/m', 'g/L', '‰', 'PSU', 'PSS', 'ppt')),
    ec_ms_m double precision NOT NULL CHECK (ec_ms_m >= 0 AND ec_ms_m < 'Infinity'::double precision),
    conversion_rule text NOT NULL CHECK (btrim(conversion_rule) <> ''),
    conversion_factor numeric CHECK (conversion_factor IS NULL OR conversion_factor > 0),
    is_converted boolean NOT NULL,
    aggregation_type text NOT NULL CHECK (aggregation_type IN
        ('sample', 'at_07h', 'tidal_peak_am', 'tidal_peak_pm', 'max_to_morning', 'period_max')),
    aggregation_window_start date,
    aggregation_window_end date,
    observation_time timestamptz,
    observation_date date NOT NULL,
    time_precision text NOT NULL CHECK (time_precision IN ('local_clock_utc7', 'date_only')),
    available_at timestamptz,
    available_at_status text NOT NULL CHECK (available_at_status IN ('known', 'timezone_unknown', 'unknown')),
    available_at_raw text,
    source_quality_flag text,
    loaded_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (dataset_version_id, source_file, source_row),
    CHECK ((is_converted AND original_parameter = 'salinity' AND conversion_factor IS NOT NULL)
        OR (NOT is_converted AND original_parameter = 'conductivity' AND conversion_factor IS NULL)),
    CHECK (original_value_status = 'SOURCE_ROW' OR is_converted),
    CHECK ((time_precision = 'date_only') = (observation_time IS NULL)),
    CHECK (observation_time IS NULL
        OR (observation_time AT TIME ZONE 'Asia/Ho_Chi_Minh')::date = observation_date),
    CHECK ((available_at_status = 'unknown') = (available_at IS NULL)),
    CHECK (aggregation_window_start IS NULL OR aggregation_window_end IS NULL
        OR aggregation_window_start <= aggregation_window_end)
);
CREATE INDEX station_observation_station_date_idx
    ON dss_reference.station_observation(station_id, observation_date, aggregation_type);
CREATE INDEX station_observation_date_type_idx
    ON dss_reference.station_observation(observation_date, aggregation_type);
CREATE INDEX station_observation_source_idx
    ON dss_reference.station_observation(source_id, source_station_code);

CREATE FUNCTION dss_reference.acc_block_frozen_observation() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM dss_reference.dataset_version
               WHERE dataset_version_id = OLD.dataset_version_id AND frozen) THEN
        RAISE EXCEPTION 'station_observation % belongs to a frozen dataset_version and is immutable',
            OLD.observation_id;
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END $$;

CREATE FUNCTION dss_reference.acc_block_observation_truncate() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM dss_reference.dataset_version WHERE frozen) THEN
        RAISE EXCEPTION 'TRUNCATE of station_observation is blocked while frozen dataset versions exist';
    END IF;
    RETURN NULL;
END $$;

CREATE TRIGGER acc_station_observation_frozen
    BEFORE UPDATE OR DELETE ON dss_reference.station_observation
    FOR EACH ROW EXECUTE FUNCTION dss_reference.acc_block_frozen_observation();
CREATE TRIGGER acc_station_observation_no_truncate
    BEFORE TRUNCATE ON dss_reference.station_observation
    FOR EACH STATEMENT EXECUTE FUNCTION dss_reference.acc_block_observation_truncate();

COMMENT ON TABLE dss_reference.station_observation IS
    'Acceptance DB: one row per source row; (dataset_version_id, source_file, source_row) is the idempotency key. '
    'Rows of frozen dataset versions are immutable. Research data, not read by the serving API.';
COMMENT ON COLUMN dss_reference.station_observation.original_value_status IS
    'SOURCE_ROW: value read from the cited source row. RECOVERED_INVERSE_CONVERSION: source row unavailable, value = ec_ms_m * conversion_factor.';

REVOKE ALL ON dss_reference.station_observation FROM PUBLIC, webgis_reader, webgis_writer;
DO $$ BEGIN
    EXECUTE format('REVOKE ALL ON SEQUENCE %s FROM PUBLIC, webgis_reader, webgis_writer',
                   pg_get_serial_sequence('dss_reference.station_observation', 'observation_id'));
END $$;
