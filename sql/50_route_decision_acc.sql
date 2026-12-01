-- Migration 50 (acceptance database only): owner route decisions for research members on a parallel
-- branch (route_decision_20261201, owner decision 01/12/2026 section 3).
--
-- Until 49, resolved_route_code came from MAIN route membership only, so a station on a braid channel
-- (Cau Truong Chinh Tri, GRIT 330065466) could never anchor a daily layer. From 50 on:
--   * dss_reference.station_route_decision stores each decision: route, braid span, projected chainage,
--     channel segments, hydraulic connectivity (NOT_CONFIRMED) and the evidence;
--   * station_river_association accepts connectivity_status 'ON_BRAID_APPROVED' with a resolved route,
--     written by the loader only when a decision exists for that location version;
--   * the daily anchor views of 49 are unchanged: they read resolved_route_code and research_use.
-- A route decision is not proof of hydraulic connectivity. Interpolation along the connected path only
-- (through the confluence or the bifurcation) is enforced by the WebGIS (daily_anchors).
DO $$ BEGIN
    IF current_database() <> 'dongthap_gis_acc' THEN
        RAISE EXCEPTION 'Migration 50 is only for dongthap_gis_acc; connected to %', current_database();
    END IF;
    IF to_regclass('dss_reference.v_daily_anchor_v4') IS NULL THEN
        RAISE EXCEPTION 'Apply 49_daily_anchor_v4_acc.sql first';
    END IF;
END $$;

CREATE TABLE dss_reference.station_route_decision (
    decision_id text PRIMARY KEY CHECK (decision_id ~ '^RD_[0-9]{8}_[A-Z0-9_]+$'),
    location_id text NOT NULL,
    location_version integer NOT NULL,
    station_id bigint NOT NULL,
    network_version_id bigint NOT NULL REFERENCES dss_reference.river_network_version(network_version_id),
    route_id bigint NOT NULL REFERENCES dss_reference.river_route(route_id),
    route_code text NOT NULL,
    membership text NOT NULL CHECK (membership = 'BRAID_PARALLEL'),
    braid_from_node bigint NOT NULL,
    braid_to_node bigint NOT NULL,
    span_low_km numeric(10, 3) NOT NULL,
    span_high_km numeric(10, 3) NOT NULL,
    projected_chainage_km numeric(10, 3) NOT NULL,
    projection_method text NOT NULL,
    channel_grit_ids bigint[] NOT NULL CHECK (cardinality(channel_grit_ids) > 0),
    connection_path text NOT NULL,
    interpolation_rule text NOT NULL,
    hydraulic_connectivity text NOT NULL CHECK (hydraulic_connectivity IN ('NOT_CONFIRMED', 'CONFIRMED')),
    status text NOT NULL CHECK (status = 'OWNER_APPROVED_RESEARCH'),
    decided_by text NOT NULL CHECK (btrim(decided_by) <> ''),
    decided_at date NOT NULL,
    evidence text NOT NULL CHECK (btrim(evidence) <> ''),
    evidence_file text NOT NULL,
    evidence_sha256 text NOT NULL CHECK (evidence_sha256 ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (location_id, location_version, station_id)
        REFERENCES dss_reference.station_location(location_id, version, station_id),
    UNIQUE (location_id, location_version, network_version_id, route_code),
    CHECK (span_low_km < projected_chainage_km AND projected_chainage_km < span_high_km)
);
CREATE INDEX station_route_decision_location_idx
    ON dss_reference.station_route_decision(location_id, location_version);

-- Replace the two association checks that name ON_ROUTE_MAIN with named checks that also accept
-- ON_BRAID_APPROVED. The old checks were unnamed, so they are found by their definition.
DO $$
DECLARE con record;
BEGIN
    FOR con IN SELECT conname FROM pg_constraint
               WHERE conrelid = 'dss_reference.station_river_association'::regclass AND contype = 'c'
                 AND pg_get_constraintdef(oid) LIKE '%ON_ROUTE_MAIN%'
    LOOP
        EXECUTE format('ALTER TABLE dss_reference.station_river_association DROP CONSTRAINT %I', con.conname);
    END LOOP;
END $$;
ALTER TABLE dss_reference.station_river_association
    ADD CONSTRAINT station_river_association_connectivity_v50 CHECK (connectivity_status IN
        ('ON_ROUTE_MAIN', 'ON_BRAID_APPROVED', 'ON_BRAID', 'OFF_ROUTE', 'NOT_SNAPPED')),
    ADD CONSTRAINT station_river_association_resolved_v50 CHECK
        ((connectivity_status IN ('ON_ROUTE_MAIN', 'ON_BRAID_APPROVED')) = (resolved_route_code <> 'NONE'));

COMMENT ON TABLE dss_reference.station_route_decision IS
    'Acceptance DB: owner route decision for a research member on a parallel branch; not proof of hydraulic connectivity.';
COMMENT ON TABLE dss_reference.station_river_association IS
    'Acceptance DB: declared_axis_class (source/catalogue) is kept apart from resolved_route_code (network MAIN '
    'membership, or an owner route decision for a parallel branch: ON_BRAID_APPROVED).';

-- No application role reads the table directly; the daily anchor views of 49 carry the resolved route.
REVOKE ALL ON dss_reference.station_route_decision FROM PUBLIC, webgis_reader, webgis_writer;
