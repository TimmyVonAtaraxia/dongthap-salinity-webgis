-- Migration 42 (acceptance database only): sources, dataset versions, physical stations,
-- source-code aliases, merge proposals and versioned station locations.
-- Run inside one transaction (apply_dss_migration.py does this; with psql use --single-transaction).
-- Existing tables are not altered. The writer role receives no new privilege.
DO $$ BEGIN
    IF current_database() <> 'dongthap_gis_acc' THEN
        RAISE EXCEPTION 'Migration 42 is only for dongthap_gis_acc; connected to %', current_database();
    END IF;
    IF to_regnamespace('dss_reference') IS NULL THEN
        RAISE EXCEPTION 'Schema dss_reference is missing; restore the dongthap_gis dump first';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'postgis') THEN
        RAISE EXCEPTION 'PostGIS extension is missing';
    END IF;
END $$;

-- One row per upstream source family used by the acceptance load (not public.data_source,
-- which belongs to the serving schema).
CREATE TABLE dss_reference.observation_source (
    source_id text PRIMARY KEY CHECK (source_id ~ '^[a-z0-9_]+$'),
    source_name text NOT NULL CHECK (btrim(source_name) <> ''),
    data_type text NOT NULL CHECK (data_type IN ('OBSERVED_MRC', 'REPORTED_BULLETIN', 'REPORTED_PERIOD_MAX')),
    reference text,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- Dataset versions identified by SHA-256. Deliberately separate from public.source_dataset,
-- whose trigger refreshes the serving API cache.
CREATE TABLE dss_reference.dataset_version (
    dataset_version_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    dataset_code text NOT NULL UNIQUE CHECK (dataset_code ~ '^[A-Za-z0-9_]+$'),
    source_kind text NOT NULL CHECK (btrim(source_kind) <> ''),
    path text NOT NULL CHECK (btrim(path) <> ''),
    sha256 char(64) NOT NULL UNIQUE CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    row_count integer NOT NULL CHECK (row_count >= 0),
    manifest_path text,
    manifest_sha256 char(64) CHECK (manifest_sha256 IS NULL OR manifest_sha256 ~ '^[0-9a-f]{64}$'),
    manifest jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(manifest) = 'object'),
    frozen boolean NOT NULL DEFAULT false,
    note text,
    loaded_at timestamptz NOT NULL DEFAULT now()
);

-- A frozen dataset version cannot be edited, unfrozen or deleted.
CREATE FUNCTION dss_reference.acc_block_frozen_dataset_version() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.frozen THEN
        RAISE EXCEPTION 'dataset_version % (%) is frozen and immutable', OLD.dataset_version_id, OLD.dataset_code;
    END IF;
    IF TG_OP = 'DELETE' THEN
        RETURN OLD;
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER acc_dataset_version_frozen
    BEFORE UPDATE OR DELETE ON dss_reference.dataset_version
    FOR EACH ROW EXECUTE FUNCTION dss_reference.acc_block_frozen_dataset_version();

-- Physical station as currently identified (canonical name of station_master_v2 or of the
-- unified EC builder). Coordinates live in station_location, not here.
CREATE TABLE dss_reference.station (
    station_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    canonical_station text NOT NULL UNIQUE CHECK (canonical_station ~ '^[A-Za-z0-9_]+$'),
    display_name text,
    station_role text,
    station_kind text NOT NULL DEFAULT 'UNKNOWN' CHECK (station_kind IN
        ('RIVER', 'ESTUARY', 'GATE_RIVER_SIDE', 'GATE_INTERIOR', 'CANAL', 'OFFSHORE_GRID', 'TIDE_GAUGE', 'UNKNOWN')),
    identity_basis text NOT NULL DEFAULT 'STATION_MASTER_V2_CANONICAL',
    note text,
    created_at timestamptz NOT NULL DEFAULT now()
);

-- Source station code -> station the rows are filed under. review_status records whether the
-- link is proven; nothing is merged across stations by this table.
CREATE TABLE dss_reference.station_alias (
    alias_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    source_station_code text NOT NULL UNIQUE CHECK (btrim(source_station_code) <> ''),
    station_id bigint NOT NULL REFERENCES dss_reference.station(station_id),
    source_ids text[] NOT NULL DEFAULT '{}',
    original_name text,
    match_method text NOT NULL CHECK (match_method IN ('STATION_MASTER_V2', 'UNIFIED_BUILDER_RULE', 'OWNER_REVIEW')),
    review_status text NOT NULL DEFAULT 'UNVERIFIED' CHECK (review_status IN ('VERIFIED', 'UNVERIFIED', 'REJECTED')),
    evidence text,
    reviewed_by text,
    reviewed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX station_alias_station_idx ON dss_reference.station_alias(station_id);

-- Proposed "same physical point" pairs between two stations. Only VERIFIED pairs are merged
-- (see v_station_physical); UNVERIFIED and REJECTED pairs are never merged.
CREATE TABLE dss_reference.station_merge_proposal (
    proposal_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    station_id bigint NOT NULL REFERENCES dss_reference.station(station_id),
    same_as_station_id bigint NOT NULL REFERENCES dss_reference.station(station_id),
    review_status text NOT NULL DEFAULT 'UNVERIFIED' CHECK (review_status IN ('VERIFIED', 'UNVERIFIED', 'REJECTED')),
    evidence text NOT NULL CHECK (btrim(evidence) <> ''),
    reviewed_by text,
    reviewed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    CHECK (station_id <> same_as_station_id),
    UNIQUE (station_id, same_as_station_id)
);

-- Versioned coordinates. A location applies only to observations inside its scope
-- (source ids, source station codes, aggregation types; an empty array means "any").
CREATE TABLE dss_reference.station_location (
    location_id text NOT NULL CHECK (location_id ~ '^[A-Za-z0-9_.:-]+$'),
    version integer NOT NULL CHECK (version >= 1),
    station_id bigint NOT NULL REFERENCES dss_reference.station(station_id),
    scope_source_ids text[] NOT NULL DEFAULT '{}',
    scope_station_ids text[] NOT NULL DEFAULT '{}',
    scope_aggregations text[] NOT NULL DEFAULT '{}',
    geom geometry(Point, 4326),
    location_kind text NOT NULL CHECK (btrim(location_kind) <> ''),
    coordinate_quality text NOT NULL CHECK (coordinate_quality IN
        ('VERIFIED', 'APPROXIMATE', 'PENDING', 'REJECTED', 'UNKNOWN')),
    uncertainty_m numeric CHECK (uncertainty_m IS NULL OR uncertainty_m >= 0),
    uncertainty_basis text,
    review_state text NOT NULL CHECK (review_state IN ('APPROVED', 'PENDING', 'PROPOSED', 'REJECTED')),
    link_status text NOT NULL CHECK (link_status IN
        ('VERIFIED', 'PROVISIONAL', 'UNVERIFIED', 'REJECTED', 'NOT_APPLICABLE')),
    link_evidence text,
    anchor_eligibility text NOT NULL CHECK (anchor_eligibility IN ('STRICT', 'RESEARCH_IF_APPROVED', 'NONE')),
    evidence text,
    reason text,
    constraints text,
    supersedes text[] NOT NULL DEFAULT '{}',
    dataset_version_id bigint REFERENCES dss_reference.dataset_version(dataset_version_id),
    content_sha256 char(64) NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
    loaded_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (location_id, version),
    UNIQUE (location_id, content_sha256),
    UNIQUE (location_id, version, station_id),
    CHECK (geom IS NULL OR (NOT ST_IsEmpty(geom) AND ST_X(geom) BETWEEN -180 AND 180
                            AND ST_Y(geom) BETWEEN -90 AND 90)),
    CHECK (geom IS NOT NULL OR coordinate_quality IN ('PENDING', 'REJECTED', 'UNKNOWN')),
    CHECK (anchor_eligibility = 'NONE' OR geom IS NOT NULL),
    CHECK (anchor_eligibility = 'NONE' OR coordinate_quality IN ('VERIFIED', 'APPROXIMATE')),
    CHECK (anchor_eligibility <> 'STRICT' OR coordinate_quality = 'VERIFIED')
);
CREATE INDEX station_location_station_idx ON dss_reference.station_location(station_id);
CREATE INDEX station_location_geom_gix ON dss_reference.station_location USING gist (geom);

-- Latest version of each location, minus locations superseded by another current location.
CREATE VIEW dss_reference.v_station_location_current AS
WITH latest AS (
    SELECT DISTINCT ON (location_id) *
    FROM dss_reference.station_location
    ORDER BY location_id, version DESC
)
SELECT l.*
FROM latest l
WHERE NOT EXISTS (
    SELECT 1 FROM latest s
    WHERE s.location_id <> l.location_id AND l.location_id = ANY (s.supersedes)
);

-- Physical grouping that applies VERIFIED merge proposals only.
CREATE VIEW dss_reference.v_station_physical AS
WITH RECURSIVE edges AS (
    SELECT station_id AS a, same_as_station_id AS b
    FROM dss_reference.station_merge_proposal WHERE review_status = 'VERIFIED'
    UNION
    SELECT same_as_station_id, station_id
    FROM dss_reference.station_merge_proposal WHERE review_status = 'VERIFIED'
), reach(station_id, other) AS (
    SELECT station_id, station_id FROM dss_reference.station
    UNION
    SELECT r.station_id, e.b FROM reach r JOIN edges e ON e.a = r.other
)
SELECT s.station_id, s.canonical_station, min(r.other) AS physical_group_id,
       count(*) AS n_group_members
FROM dss_reference.station s
JOIN reach r USING (station_id)
GROUP BY s.station_id, s.canonical_station;

COMMENT ON TABLE dss_reference.station IS 'Acceptance DB: station as currently identified; coordinates in station_location.';
COMMENT ON TABLE dss_reference.station_alias IS 'Acceptance DB: source station code -> station; review_status UNVERIFIED unless the owner reviewed it.';
COMMENT ON TABLE dss_reference.station_merge_proposal IS 'Acceptance DB: same-point proposals; only VERIFIED rows merge in v_station_physical.';
COMMENT ON TABLE dss_reference.station_location IS 'Acceptance DB: versioned, scoped coordinates (station_location_v3 contract).';
COMMENT ON TABLE dss_reference.dataset_version IS 'Acceptance DB: file versions by SHA-256; not public.source_dataset.';

-- Owner-only tables: remove any default or inherited privilege from application roles.
REVOKE ALL ON dss_reference.observation_source, dss_reference.dataset_version, dss_reference.station,
    dss_reference.station_alias, dss_reference.station_merge_proposal, dss_reference.station_location,
    dss_reference.v_station_location_current, dss_reference.v_station_physical
    FROM PUBLIC, webgis_reader, webgis_writer;
DO $$
DECLARE seq text;
BEGIN
    FOR seq IN SELECT pg_get_serial_sequence('dss_reference.' || t, c) FROM (VALUES
        ('dataset_version', 'dataset_version_id'), ('station', 'station_id'), ('station_alias', 'alias_id'),
        ('station_merge_proposal', 'proposal_id')) AS v(t, c)
    LOOP
        EXECUTE format('REVOKE ALL ON SEQUENCE %s FROM PUBLIC, webgis_reader, webgis_writer', seq);
    END LOOP;
END $$;
