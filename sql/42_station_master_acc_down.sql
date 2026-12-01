-- Down migration 42 (acceptance database only). Run 44_down and 43_down first.
DO $$ BEGIN
    IF current_database() <> 'dongthap_gis_acc' THEN
        RAISE EXCEPTION 'Down migration 42 is only for dongthap_gis_acc; connected to %', current_database();
    END IF;
    IF to_regclass('dss_reference.station_observation') IS NOT NULL THEN
        RAISE EXCEPTION 'Run 43_station_observation_acc_down.sql before 42_station_master_acc_down.sql';
    END IF;
END $$;

DROP VIEW IF EXISTS dss_reference.v_station_physical;
DROP VIEW IF EXISTS dss_reference.v_station_location_current;
DROP TABLE IF EXISTS dss_reference.station_location;
DROP TABLE IF EXISTS dss_reference.station_merge_proposal;
DROP TABLE IF EXISTS dss_reference.station_alias;
DROP TABLE IF EXISTS dss_reference.station;
DROP TABLE IF EXISTS dss_reference.dataset_version;
DROP FUNCTION IF EXISTS dss_reference.acc_block_frozen_dataset_version();
DROP TABLE IF EXISTS dss_reference.observation_source;
