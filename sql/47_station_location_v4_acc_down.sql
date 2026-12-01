-- Down migration 47 (acceptance database only). Run 48_down first. Drops the v4 columns and
-- their values; reload the v4 file after re-applying 47.
DO $$ BEGIN
    IF current_database() <> 'dongthap_gis_acc' THEN
        RAISE EXCEPTION 'Down migration 47 is only for dongthap_gis_acc; connected to %', current_database();
    END IF;
    IF to_regclass('dss_reference.station_river_association') IS NOT NULL THEN
        RAISE EXCEPTION 'Run 48_river_structure_acc_down.sql before 47_station_location_v4_acc_down.sql';
    END IF;
END $$;

REVOKE ALL ON dss_reference.v_station_location_current_v4 FROM webgis_reader;
DROP VIEW IF EXISTS dss_reference.v_station_location_current_v4;
ALTER TABLE dss_reference.station_location
    DROP CONSTRAINT IF EXISTS station_location_daily_research_use_check,
    DROP COLUMN IF EXISTS derived_from,
    DROP COLUMN IF EXISTS owner_decision,
    DROP COLUMN IF EXISTS display_allowed,
    DROP COLUMN IF EXISTS route_condition,
    DROP COLUMN IF EXISTS research_use;
