-- Down migration 43 (acceptance database only). Run 44_down first.
DO $$ BEGIN
    IF current_database() <> 'dongthap_gis_acc' THEN
        RAISE EXCEPTION 'Down migration 43 is only for dongthap_gis_acc; connected to %', current_database();
    END IF;
    IF to_regclass('dss_reference.station_river_link') IS NOT NULL THEN
        RAISE EXCEPTION 'Run 44_river_links_views_acc_down.sql before 43_station_observation_acc_down.sql';
    END IF;
END $$;

DROP TABLE IF EXISTS dss_reference.station_observation;
DROP FUNCTION IF EXISTS dss_reference.acc_block_observation_truncate();
DROP FUNCTION IF EXISTS dss_reference.acc_block_frozen_observation();
