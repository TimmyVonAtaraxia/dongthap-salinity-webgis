-- Down migration 44 (acceptance database only).
DO $$ BEGIN
    IF current_database() <> 'dongthap_gis_acc' THEN
        RAISE EXCEPTION 'Down migration 44 is only for dongthap_gis_acc; connected to %', current_database();
    END IF;
END $$;

REVOKE ALL ON dss_reference.v_station_location_current, dss_reference.v_station_physical FROM webgis_reader;
DROP VIEW IF EXISTS dss_reference.v_mrc_reconciliation;
DROP VIEW IF EXISTS dss_reference.v_station_coverage;
DROP VIEW IF EXISTS dss_reference.v_daily_anchor_coverage;
DROP VIEW IF EXISTS dss_reference.v_daily_anchor_research;
DROP VIEW IF EXISTS dss_reference.v_daily_anchor_strict;
DROP VIEW IF EXISTS dss_reference.v_daily_anchor;
DROP VIEW IF EXISTS dss_reference.v_observation_typed;
DROP VIEW IF EXISTS dss_reference.v_observation_eligibility;
DROP TABLE IF EXISTS dss_reference.gate_river_link;
DROP TABLE IF EXISTS dss_reference.gate_code_crosswalk;
DROP TABLE IF EXISTS dss_reference.station_river_link;
DROP TABLE IF EXISTS dss_reference.river_segment;
DROP TABLE IF EXISTS dss_reference.river_network_version;
