-- Down migration 46 (acceptance database only). Run 48_down and 47_down first.
DO $$ BEGIN
    IF current_database() <> 'dongthap_gis_acc' THEN
        RAISE EXCEPTION 'Down migration 46 is only for dongthap_gis_acc; connected to %', current_database();
    END IF;
    IF to_regclass('dss_reference.v_station_location_current_v4') IS NOT NULL THEN
        RAISE EXCEPTION 'Run 47_station_location_v4_acc_down.sql before 46_frozen_insert_guard_acc_down.sql';
    END IF;
END $$;

REVOKE ALL ON dss_reference.v_observation_analysis FROM webgis_reader;
DROP VIEW IF EXISTS dss_reference.v_observation_analysis_mrc_duplicates;
DROP VIEW IF EXISTS dss_reference.v_observation_analysis;
DROP TRIGGER IF EXISTS acc_station_observation_frozen_insert ON dss_reference.station_observation;
COMMENT ON TABLE dss_reference.station_observation IS
    'Acceptance DB: one row per source row; (dataset_version_id, source_file, source_row) is the idempotency key. '
    'Rows of frozen dataset versions are immutable. Research data, not read by the serving API.';
