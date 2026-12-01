-- Down migration 50 (acceptance database only): back to the 49 semantics.
-- Associations resolved by a route decision return to ON_BRAID / NONE (what 48-49 would have written),
-- then the decision table and the named checks are removed and the 48 checks are restored.
DO $$ BEGIN
    IF current_database() <> 'dongthap_gis_acc' THEN
        RAISE EXCEPTION 'Down migration 50 is only for dongthap_gis_acc; connected to %', current_database();
    END IF;
END $$;

UPDATE dss_reference.station_river_association
SET connectivity_status = 'ON_BRAID', resolved_route_code = 'NONE'
WHERE connectivity_status = 'ON_BRAID_APPROVED';

DROP TABLE IF EXISTS dss_reference.station_route_decision;

ALTER TABLE dss_reference.station_river_association
    DROP CONSTRAINT IF EXISTS station_river_association_connectivity_v50,
    DROP CONSTRAINT IF EXISTS station_river_association_resolved_v50,
    ADD CHECK (connectivity_status IN ('ON_ROUTE_MAIN', 'ON_BRAID', 'OFF_ROUTE', 'NOT_SNAPPED')),
    ADD CHECK ((connectivity_status = 'ON_ROUTE_MAIN') = (resolved_route_code <> 'NONE'));
COMMENT ON TABLE dss_reference.station_river_association IS
    'Acceptance DB: declared_axis_class (source/catalogue) is kept apart from resolved_route_code (network, MAIN only).';
