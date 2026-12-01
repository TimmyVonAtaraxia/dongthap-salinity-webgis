-- Down migration 45 (acceptance database only). Run 48_down, 47_down and 46_down first.
DO $$ BEGIN
    IF current_database() <> 'dongthap_gis_acc' THEN
        RAISE EXCEPTION 'Down migration 45 is only for dongthap_gis_acc; connected to %', current_database();
    END IF;
    IF to_regclass('dss_reference.v_observation_analysis') IS NOT NULL THEN
        RAISE EXCEPTION 'Run 46_frozen_insert_guard_acc_down.sql before 45_tide_peak_events_acc_down.sql';
    END IF;
END $$;

REVOKE ALL ON dss_reference.v_daily_peak_label FROM webgis_reader;
DROP VIEW IF EXISTS dss_reference.v_daily_peak_label;
DROP TABLE IF EXISTS dss_reference.daily_peak_label_event;
DROP TABLE IF EXISTS dss_reference.daily_peak_label;
DROP TABLE IF EXISTS dss_reference.event_revision;
DROP TABLE IF EXISTS dss_reference.event_appearance;
DROP TABLE IF EXISTS dss_reference.tide_peak_event;
DROP FUNCTION IF EXISTS dss_reference.acc_check_appearance_link();
DROP FUNCTION IF EXISTS dss_reference.acc_block_truncate_if_frozen();
DROP FUNCTION IF EXISTS dss_reference.acc_guard_frozen_rows();
