-- Migration 46 (acceptance database only): INSERT guard for frozen observation versions and the
-- logical analysis view over the two integrated datasets.
-- Before 46 the triggers of 43 blocked UPDATE, DELETE and TRUNCATE only. From 46 on, a row can no
-- longer be added to a frozen dataset version either (ON CONFLICT DO NOTHING does not bypass it,
-- because BEFORE INSERT row triggers run first). New data needs a new dataset version; the loader
-- treats an already loaded frozen version as a no-op.
DO $$ BEGIN
    IF current_database() <> 'dongthap_gis_acc' THEN
        RAISE EXCEPTION 'Migration 46 is only for dongthap_gis_acc; connected to %', current_database();
    END IF;
    IF to_regprocedure('dss_reference.acc_guard_frozen_rows()') IS NULL THEN
        RAISE EXCEPTION 'Apply 45_tide_peak_events_acc.sql first';
    END IF;
END $$;

CREATE TRIGGER acc_station_observation_frozen_insert
    BEFORE INSERT ON dss_reference.station_observation
    FOR EACH ROW EXECUTE FUNCTION dss_reference.acc_guard_frozen_rows();

COMMENT ON TABLE dss_reference.station_observation IS
    'Acceptance DB: one row per source row; (dataset_version_id, source_file, source_row) is the idempotency key. '
    'Rows of frozen dataset versions are immutable and no row can be added to a frozen version (migration 46). '
    'Research data, not read by the serving API.';

-- Logical analysis view: every row of the integrated datasets (EC_UNIFIED and the My Thuan
-- MRC supplement) exactly once. The original value is shown as a verified source value only
-- when it was read from the cited source row; a value recovered by inverse conversion is shown in
-- a separate column and is never labelled as a source value.
CREATE VIEW dss_reference.v_observation_analysis AS
SELECT o.observation_id, dv.dataset_code, dv.source_kind, s.canonical_station, o.station_id, o.source_id,
       src.data_type, o.source_station_code, o.observation_date, o.observation_time, o.time_precision,
       o.aggregation_type, o.ec_ms_m, o.is_converted, o.original_parameter, o.original_unit,
       o.original_value_status,
       (o.original_value_status = 'SOURCE_ROW') AS value_is_verified_source,
       CASE WHEN o.original_value_status = 'SOURCE_ROW' THEN o.original_value END AS source_value,
       CASE WHEN o.original_value_status = 'RECOVERED_INVERSE_CONVERSION' THEN o.original_value END
           AS recovered_value_not_source,
       o.conversion_rule, o.conversion_factor, o.available_at, o.available_at_status, o.source_quality_flag,
       o.source_file, o.source_row
FROM dss_reference.station_observation o
JOIN dss_reference.dataset_version dv USING (dataset_version_id)
JOIN dss_reference.station s USING (station_id)
JOIN dss_reference.observation_source src USING (source_id)
WHERE dv.source_kind IN ('EC_UNIFIED', 'MRC_SUPPLEMENT');

-- MRC samples that appear more than once in the analysis view (same station, date and value to
-- 0.001 mS/m). Expected to be empty; a row here means an MRC sample is double counted.
CREATE VIEW dss_reference.v_observation_analysis_mrc_duplicates AS
SELECT canonical_station, observation_date, round(ec_ms_m::numeric, 3) AS ec_ms_m_rounded, count(*) AS n_rows,
       array_agg(observation_id ORDER BY observation_id) AS observation_ids,
       array_agg(DISTINCT dataset_code ORDER BY dataset_code) AS dataset_codes
FROM dss_reference.v_observation_analysis
WHERE data_type = 'OBSERVED_MRC'
GROUP BY canonical_station, observation_date, round(ec_ms_m::numeric, 3)
HAVING count(*) > 1;

REVOKE ALL ON dss_reference.v_observation_analysis, dss_reference.v_observation_analysis_mrc_duplicates
    FROM PUBLIC, webgis_reader, webgis_writer;
GRANT SELECT ON dss_reference.v_observation_analysis TO webgis_reader;
