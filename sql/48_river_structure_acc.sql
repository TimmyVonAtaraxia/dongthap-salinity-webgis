-- Migration 48 (acceptance database only): river system, branch, route and route membership on
-- the versioned network of 44, plus station-to-river association.
-- Two things are kept apart:
--   declared_axis_class  what a source or catalogue declares (station_master_v2.axis_class);
--   resolved_route_code  the interpolation route resolved from the network (MAIN membership only).
-- station_river_link.route_code of 44 keeps its meaning (declared axis class); it is not changed.
-- Route membership is geometric (routes_v1 + topology review); it is not proof of hydraulic
-- connectivity, and hydrological_link_status stays NOT_REVIEWED until an owner review sets it.
DO $$ BEGIN
    IF current_database() <> 'dongthap_gis_acc' THEN
        RAISE EXCEPTION 'Migration 48 is only for dongthap_gis_acc; connected to %', current_database();
    END IF;
    IF to_regclass('dss_reference.v_station_location_current_v4') IS NULL THEN
        RAISE EXCEPTION 'Apply 47_station_location_v4_acc.sql first';
    END IF;
END $$;

CREATE TABLE dss_reference.river_system (
    river_system_code text PRIMARY KEY CHECK (river_system_code ~ '^[A-Z0-9_]+$'),
    name text NOT NULL CHECK (btrim(name) <> ''),
    evidence text NOT NULL CHECK (btrim(evidence) <> ''),
    created_at timestamptz NOT NULL DEFAULT now()
);

-- A channel of a river system on one network version (for example the trunk shared by two
-- routes, the lower part of one route, or a braid around an island).
CREATE TABLE dss_reference.river_branch (
    branch_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    network_version_id bigint NOT NULL REFERENCES dss_reference.river_network_version(network_version_id),
    branch_code text NOT NULL CHECK (branch_code ~ '^[A-Z0-9_]+$'),
    river_system_code text REFERENCES dss_reference.river_system(river_system_code),
    branch_kind text NOT NULL CHECK (branch_kind IN ('MAIN_CHANNEL', 'DISTRIBUTARY', 'BRAID', 'UNKNOWN')),
    name text,
    from_node bigint,
    to_node bigint,
    status text NOT NULL DEFAULT 'PROVISIONAL' CHECK (status IN ('PROVISIONAL', 'VERIFIED', 'REJECTED')),
    evidence text NOT NULL CHECK (btrim(evidence) <> ''),
    reviewed_by text,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (network_version_id, branch_code),
    UNIQUE (branch_id, network_version_id),
    CHECK (status <> 'VERIFIED' OR reviewed_by IS NOT NULL)
);

CREATE TABLE dss_reference.river_branch_segment (
    branch_id bigint NOT NULL,
    network_version_id bigint NOT NULL,
    segment_id bigint NOT NULL,
    PRIMARY KEY (branch_id, segment_id),
    FOREIGN KEY (branch_id, network_version_id) REFERENCES dss_reference.river_branch(branch_id, network_version_id),
    FOREIGN KEY (segment_id, network_version_id) REFERENCES dss_reference.river_segment(segment_id, network_version_id)
);
CREATE INDEX river_branch_segment_segment_idx ON dss_reference.river_branch_segment(segment_id);

-- Interpolation route of the route artifact (routes_v1) on the same network version.
CREATE TABLE dss_reference.river_route (
    route_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    network_version_id bigint NOT NULL REFERENCES dss_reference.river_network_version(network_version_id),
    route_code text NOT NULL CHECK (route_code ~ '^[A-Z0-9_]+$' AND route_code <> 'NONE'),
    river_system_code text NOT NULL REFERENCES dss_reference.river_system(river_system_code),
    label text,
    outlet_node bigint NOT NULL,
    terminus_node bigint NOT NULL,
    length_km double precision NOT NULL CHECK (length_km > 0),
    definition text NOT NULL CHECK (btrim(definition) <> ''),
    artifact_path text NOT NULL CHECK (btrim(artifact_path) <> ''),
    artifact_sha256 char(64) NOT NULL CHECK (artifact_sha256 ~ '^[0-9a-f]{64}$'),
    manifest_sha256 char(64) NOT NULL CHECK (manifest_sha256 ~ '^[0-9a-f]{64}$'),
    status text NOT NULL DEFAULT 'PROVISIONAL' CHECK (status IN ('PROVISIONAL', 'VERIFIED', 'REJECTED')),
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (network_version_id, route_code),
    UNIQUE (route_id, network_version_id)
);

-- Segment membership of a route: MAIN (on the route path, numbered from the outlet) or BRAID
-- (parallel channel between two route nodes). A segment may belong to several routes.
CREATE TABLE dss_reference.river_route_segment (
    route_id bigint NOT NULL,
    network_version_id bigint NOT NULL,
    segment_id bigint NOT NULL,
    membership text NOT NULL CHECK (membership IN ('MAIN', 'BRAID')),
    seq_from_outlet integer CHECK (seq_from_outlet IS NULL OR seq_from_outlet >= 1),
    branch_id bigint,
    PRIMARY KEY (route_id, segment_id),
    FOREIGN KEY (route_id, network_version_id) REFERENCES dss_reference.river_route(route_id, network_version_id),
    FOREIGN KEY (segment_id, network_version_id) REFERENCES dss_reference.river_segment(segment_id, network_version_id),
    FOREIGN KEY (branch_id, network_version_id) REFERENCES dss_reference.river_branch(branch_id, network_version_id),
    CHECK ((membership = 'MAIN') = (seq_from_outlet IS NOT NULL)),
    UNIQUE (route_id, seq_from_outlet)
);

-- Route membership of a station location (one row per route, or one OFF_ROUTE row).
CREATE TABLE dss_reference.station_route_membership (
    membership_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    location_id text NOT NULL,
    location_version integer NOT NULL,
    station_id bigint NOT NULL,
    network_version_id bigint NOT NULL,
    route_id bigint,
    route_code text NOT NULL CHECK (route_code ~ '^[A-Z0-9_]+$'),
    membership text NOT NULL CHECK (membership IN ('MAIN', 'BRAID', 'OFF_ROUTE')),
    segment_id bigint NOT NULL,
    snap_km double precision NOT NULL CHECK (snap_km >= 0),
    within_snap boolean NOT NULL,
    chainage_km double precision CHECK (chainage_km IS NULL OR chainage_km >= 0),
    review_status text NOT NULL CHECK (review_status IN ('OWNER_ROUTE_CONDITION', 'PENDING_OWNER', 'NOT_REVIEWED')),
    evidence text NOT NULL CHECK (btrim(evidence) <> ''),
    evidence_sha256 char(64) NOT NULL CHECK (evidence_sha256 ~ '^[0-9a-f]{64}$'),
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (location_id, location_version, station_id)
        REFERENCES dss_reference.station_location(location_id, version, station_id),
    FOREIGN KEY (route_id, network_version_id) REFERENCES dss_reference.river_route(route_id, network_version_id),
    FOREIGN KEY (segment_id, network_version_id) REFERENCES dss_reference.river_segment(segment_id, network_version_id),
    UNIQUE (location_id, location_version, network_version_id, route_code),
    CHECK ((membership = 'OFF_ROUTE') = (route_id IS NULL)),
    CHECK ((membership = 'OFF_ROUTE') = (route_code = 'NONE')),
    CHECK (membership = 'OFF_ROUTE' OR chainage_km IS NOT NULL)
);
CREATE INDEX station_route_membership_station_idx ON dss_reference.station_route_membership(station_id);

-- Station location to river: system, declared axis, resolved route, connectivity and the status
-- of the hydrological link. VERIFIED needs a named reviewer.
CREATE TABLE dss_reference.station_river_association (
    association_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    location_id text NOT NULL,
    location_version integer NOT NULL,
    station_id bigint NOT NULL,
    network_version_id bigint NOT NULL REFERENCES dss_reference.river_network_version(network_version_id),
    river_system_code text REFERENCES dss_reference.river_system(river_system_code),
    declared_axis_class text,
    declared_axis_source text,
    resolved_route_code text NOT NULL CHECK (resolved_route_code ~ '^(NONE|[A-Z0-9_]+(;[A-Z0-9_]+)*)$'),
    connectivity_status text NOT NULL CHECK (connectivity_status IN
        ('ON_ROUTE_MAIN', 'ON_BRAID', 'OFF_ROUTE', 'NOT_SNAPPED')),
    hydrological_link_status text NOT NULL DEFAULT 'NOT_REVIEWED' CHECK (hydrological_link_status IN
        ('VERIFIED', 'PROVISIONAL', 'NOT_REVIEWED', 'REJECTED')),
    route_review_status text NOT NULL CHECK (route_review_status IN
        ('OWNER_ROUTE_CONDITION', 'PENDING_OWNER', 'NOT_REVIEWED')),
    evidence text NOT NULL CHECK (btrim(evidence) <> ''),
    reviewed_by text,
    reviewed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (location_id, location_version, station_id)
        REFERENCES dss_reference.station_location(location_id, version, station_id),
    UNIQUE (location_id, location_version, network_version_id),
    CHECK ((connectivity_status = 'ON_ROUTE_MAIN') = (resolved_route_code <> 'NONE')),
    CHECK (hydrological_link_status <> 'VERIFIED' OR reviewed_by IS NOT NULL)
);
CREATE INDEX station_river_association_station_idx ON dss_reference.station_river_association(station_id);

CREATE VIEW dss_reference.v_station_river_structure AS
SELECT l.location_id, l.version AS location_version, l.canonical_station, l.station_id, l.coordinate_quality,
       l.review_state, l.anchor_eligibility, l.research_use, l.route_condition, l.display_allowed,
       a.network_version_id, a.river_system_code, a.declared_axis_class, a.declared_axis_source,
       coalesce(a.resolved_route_code, 'NONE') AS resolved_route_code,
       coalesce(a.connectivity_status, CASE WHEN l.geom IS NULL THEN 'NO_COORDINATE' ELSE 'NOT_ASSESSED' END)
           AS connectivity_status,
       a.hydrological_link_status, a.route_review_status,
       m.main_route_codes, m.braid_route_codes, m.chainage_km_by_route, m.snap_km, m.within_snap, m.grit_global_id
FROM dss_reference.v_station_location_current_v4 l
LEFT JOIN dss_reference.station_river_association a
  ON a.location_id = l.location_id AND a.location_version = l.version
LEFT JOIN LATERAL (
    SELECT array_agg(sm.route_code ORDER BY sm.route_code) FILTER (WHERE sm.membership = 'MAIN') AS main_route_codes,
           array_agg(sm.route_code ORDER BY sm.route_code) FILTER (WHERE sm.membership = 'BRAID') AS braid_route_codes,
           jsonb_object_agg(sm.route_code, sm.chainage_km) FILTER (WHERE sm.membership <> 'OFF_ROUTE')
               AS chainage_km_by_route,
           min(sm.snap_km) AS snap_km, bool_and(sm.within_snap) AS within_snap, min(sg.global_id) AS grit_global_id
    FROM dss_reference.station_route_membership sm
    JOIN dss_reference.river_segment sg ON sg.segment_id = sm.segment_id
    WHERE sm.location_id = l.location_id AND sm.location_version = l.version
      AND sm.network_version_id = a.network_version_id
) m ON true;

COMMENT ON TABLE dss_reference.station_river_association IS
    'Acceptance DB: declared_axis_class (source/catalogue) is kept apart from resolved_route_code (network, MAIN only).';
COMMENT ON COLUMN dss_reference.station_river_link.route_code IS
    'Declared axis class from station_master_v2 (UNASSIGNED if absent); the resolved route is in station_river_association.';

REVOKE ALL ON dss_reference.river_system, dss_reference.river_branch, dss_reference.river_branch_segment,
    dss_reference.river_route, dss_reference.river_route_segment, dss_reference.station_route_membership,
    dss_reference.station_river_association, dss_reference.v_station_river_structure
    FROM PUBLIC, webgis_reader, webgis_writer;
DO $$
DECLARE seq text;
BEGIN
    FOR seq IN SELECT pg_get_serial_sequence('dss_reference.' || t, c) FROM (VALUES
        ('river_branch', 'branch_id'), ('river_route', 'route_id'), ('station_route_membership', 'membership_id'),
        ('station_river_association', 'association_id')) AS v(t, c)
    LOOP
        EXECUTE format('REVOKE ALL ON SEQUENCE %s FROM PUBLIC, webgis_reader, webgis_writer', seq);
    END LOOP;
END $$;
GRANT SELECT ON dss_reference.v_station_river_structure TO webgis_reader;
