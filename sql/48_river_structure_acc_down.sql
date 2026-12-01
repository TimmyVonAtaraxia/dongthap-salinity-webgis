-- Down migration 48 (acceptance database only).
DO $$ BEGIN
    IF current_database() <> 'dongthap_gis_acc' THEN
        RAISE EXCEPTION 'Down migration 48 is only for dongthap_gis_acc; connected to %', current_database();
    END IF;
END $$;

REVOKE ALL ON dss_reference.v_station_river_structure FROM webgis_reader;
DROP VIEW IF EXISTS dss_reference.v_station_river_structure;
DROP TABLE IF EXISTS dss_reference.station_river_association;
DROP TABLE IF EXISTS dss_reference.station_route_membership;
DROP TABLE IF EXISTS dss_reference.river_route_segment;
DROP TABLE IF EXISTS dss_reference.river_route;
DROP TABLE IF EXISTS dss_reference.river_branch_segment;
DROP TABLE IF EXISTS dss_reference.river_branch;
DROP TABLE IF EXISTS dss_reference.river_system;
COMMENT ON COLUMN dss_reference.station_river_link.route_code IS NULL;
