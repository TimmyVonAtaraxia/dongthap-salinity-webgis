-- Migration 44 (acceptance database only): versioned river network, station/gate river links,
-- gate code crosswalk, typed/anchor/coverage/reconciliation views and reader access to views.
-- A geometric snap is stored as PROVISIONAL (or REJECTED when too far); only an owner review
-- may set VERIFIED. Gate codes are never merged by coordinate.
DO $$ BEGIN
    IF current_database() <> 'dongthap_gis_acc' THEN
        RAISE EXCEPTION 'Migration 44 is only for dongthap_gis_acc; connected to %', current_database();
    END IF;
    IF to_regclass('dss_reference.station_observation') IS NULL THEN
        RAISE EXCEPTION 'Apply 43_station_observation_acc.sql first';
    END IF;
    IF to_regclass('public.conductivity_observation') IS NULL OR to_regclass('public.measurement_site') IS NULL THEN
        RAISE EXCEPTION 'Restored public.conductivity_observation / measurement_site are required';
    END IF;
END $$;

CREATE TABLE dss_reference.river_network_version (
    network_version_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    network_code text NOT NULL UNIQUE CHECK (network_code ~ '^[A-Za-z0-9_]+$'),
    source_path text NOT NULL CHECK (btrim(source_path) <> ''),
    sha256 char(64) NOT NULL CHECK (sha256 ~ '^[0-9a-f]{64}$'),
    n_segments integer NOT NULL CHECK (n_segments >= 0),
    note text,
    loaded_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE dss_reference.river_segment (
    segment_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    network_version_id bigint NOT NULL REFERENCES dss_reference.river_network_version(network_version_id),
    grit_fid integer NOT NULL,
    global_id bigint,
    upstream_node_id bigint,
    downstream_node_id bigint,
    name text,
    name_local text,
    width_m double precision,
    length_km double precision CHECK (length_km IS NULL OR length_km >= 0),
    is_mainstem boolean,
    strahler_order integer,
    domain text,
    geom geometry(LineString, 4326) NOT NULL CHECK (NOT ST_IsEmpty(geom)),
    UNIQUE (network_version_id, grit_fid),
    UNIQUE (segment_id, network_version_id)
);
CREATE INDEX river_segment_geom_gix ON dss_reference.river_segment USING gist (geom);

CREATE TABLE dss_reference.station_river_link (
    link_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    location_id text NOT NULL,
    location_version integer NOT NULL,
    station_id bigint NOT NULL,
    network_version_id bigint NOT NULL,
    segment_id bigint NOT NULL,
    route_code text NOT NULL DEFAULT 'UNASSIGNED' CHECK (route_code ~ '^[A-Za-z0-9_]+$'),
    along_fraction double precision CHECK (along_fraction IS NULL OR along_fraction BETWEEN 0 AND 1),
    offset_km double precision CHECK (offset_km IS NULL OR offset_km >= 0),
    km_to_outlet double precision CHECK (km_to_outlet IS NULL OR km_to_outlet >= 0),
    method text NOT NULL CHECK (method IN ('GEOMETRIC_SNAP', 'OWNER_REVIEW')),
    link_status text NOT NULL CHECK (link_status IN ('VERIFIED', 'PROVISIONAL', 'REJECTED')),
    evidence text NOT NULL CHECK (btrim(evidence) <> ''),
    reviewed_by text,
    reviewed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (location_id, location_version, station_id)
        REFERENCES dss_reference.station_location(location_id, version, station_id),
    FOREIGN KEY (segment_id, network_version_id)
        REFERENCES dss_reference.river_segment(segment_id, network_version_id),
    UNIQUE (location_id, location_version, network_version_id, segment_id),
    CHECK (link_status <> 'VERIFIED' OR (method = 'OWNER_REVIEW' AND reviewed_by IS NOT NULL))
);
CREATE INDEX station_river_link_station_idx ON dss_reference.station_river_link(station_id, link_status);

-- Crosswalk between public.irrigation_gate codes (DTG*) and catalogue codes (GATE_TG_*).
-- No foreign key to public.irrigation_gate, so the restored serving table stays untouched.
CREATE TABLE dss_reference.gate_code_crosswalk (
    crosswalk_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    db_gate_code text NOT NULL CHECK (btrim(db_gate_code) <> ''),
    catalogue_gate_code text NOT NULL CHECK (catalogue_gate_code ~ '^GATE_TG_[0-9]+$'),
    match_method text NOT NULL CHECK (match_method IN ('NAME_MATCH', 'SOURCE_DOCUMENT', 'OWNER_REVIEW')),
    review_status text NOT NULL DEFAULT 'UNVERIFIED' CHECK (review_status IN ('VERIFIED', 'UNVERIFIED', 'REJECTED')),
    name_match_km double precision CHECK (name_match_km IS NULL OR name_match_km >= 0),
    evidence text NOT NULL CHECK (btrim(evidence) <> ''),
    reviewed_by text,
    reviewed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (db_gate_code, catalogue_gate_code),
    CHECK (review_status <> 'VERIFIED' OR reviewed_by IS NOT NULL)
);
CREATE UNIQUE INDEX gate_code_crosswalk_one_verified_db
    ON dss_reference.gate_code_crosswalk(db_gate_code) WHERE review_status = 'VERIFIED';
CREATE UNIQUE INDEX gate_code_crosswalk_one_verified_catalogue
    ON dss_reference.gate_code_crosswalk(catalogue_gate_code) WHERE review_status = 'VERIFIED';

CREATE TABLE dss_reference.gate_river_link (
    link_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    gate_source text NOT NULL CHECK (gate_source IN ('DB_IRRIGATION_GATE', 'CATALOGUE')),
    gate_code text NOT NULL CHECK (btrim(gate_code) <> ''),
    gate_name text,
    gate_geom geometry(Point, 4326) NOT NULL,
    network_version_id bigint NOT NULL,
    segment_id bigint NOT NULL,
    along_fraction double precision CHECK (along_fraction IS NULL OR along_fraction BETWEEN 0 AND 1),
    offset_km double precision CHECK (offset_km IS NULL OR offset_km >= 0),
    gate_side text NOT NULL DEFAULT 'unknown' CHECK (gate_side IN ('river', 'interior', 'unknown')),
    method text NOT NULL CHECK (method IN ('GEOMETRIC_SNAP', 'OWNER_REVIEW')),
    link_status text NOT NULL CHECK (link_status IN ('VERIFIED', 'PROVISIONAL', 'REJECTED')),
    evidence text NOT NULL CHECK (btrim(evidence) <> ''),
    reviewed_by text,
    reviewed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    FOREIGN KEY (segment_id, network_version_id)
        REFERENCES dss_reference.river_segment(segment_id, network_version_id),
    UNIQUE (gate_source, gate_code, network_version_id, segment_id),
    CHECK (link_status <> 'VERIFIED' OR (method = 'OWNER_REVIEW' AND reviewed_by IS NOT NULL)),
    CHECK (gate_side = 'unknown' OR method = 'OWNER_REVIEW')
);

-- Every observation joined to the current locations whose scope covers it and to their
-- non-rejected river links, with STRICT / RESEARCH eligibility and the first exclusion reason.
CREATE VIEW dss_reference.v_observation_eligibility AS
WITH joined AS (
    SELECT o.observation_id, o.station_id, o.observation_date, o.aggregation_type, o.ec_ms_m, o.is_converted,
           o.source_id, o.source_station_code,
           l.location_id, l.version AS location_version, l.geom, l.coordinate_quality, l.review_state,
           l.link_status AS location_link_status, l.anchor_eligibility,
           k.link_id, k.link_status AS river_link_status, k.route_code, k.network_version_id, k.segment_id,
           k.offset_km
    FROM dss_reference.station_observation o
    LEFT JOIN dss_reference.v_station_location_current l
      ON l.station_id = o.station_id
     AND (cardinality(l.scope_source_ids) = 0 OR o.source_id = ANY (l.scope_source_ids))
     AND (cardinality(l.scope_station_ids) = 0 OR o.source_station_code = ANY (l.scope_station_ids))
     AND (cardinality(l.scope_aggregations) = 0 OR o.aggregation_type = ANY (l.scope_aggregations))
    LEFT JOIN dss_reference.station_river_link k
      ON k.location_id = l.location_id AND k.location_version = l.version AND k.link_status <> 'REJECTED'
), flagged AS (
    SELECT j.*,
           (j.geom IS NOT NULL AND j.anchor_eligibility <> 'NONE'
            AND j.coordinate_quality IN ('VERIFIED', 'APPROXIMATE') AND j.review_state = 'APPROVED'
            AND j.location_link_status <> 'REJECTED') AS coordinate_ok,
           (j.aggregation_type <> 'period_max' AND j.geom IS NOT NULL AND j.anchor_eligibility = 'STRICT'
            AND j.coordinate_quality = 'VERIFIED' AND j.review_state = 'APPROVED'
            AND j.location_link_status IN ('VERIFIED', 'NOT_APPLICABLE')
            AND j.river_link_status = 'VERIFIED') AS strict_ok,
           (j.aggregation_type <> 'period_max' AND j.geom IS NOT NULL
            AND j.anchor_eligibility IN ('STRICT', 'RESEARCH_IF_APPROVED')
            AND j.coordinate_quality IN ('VERIFIED', 'APPROXIMATE') AND j.review_state = 'APPROVED'
            AND j.location_link_status <> 'REJECTED'
            AND j.river_link_status IN ('VERIFIED', 'PROVISIONAL')) AS research_ok
    FROM joined j
)
SELECT f.*,
       CASE
           WHEN f.aggregation_type = 'period_max' THEN 'NOT_DAILY_TYPE'
           WHEN f.location_id IS NULL THEN 'NO_LOCATION_IN_SCOPE'
           WHEN f.geom IS NULL THEN 'LOCATION_WITHOUT_COORDINATE'
           WHEN f.anchor_eligibility = 'NONE' THEN 'ANCHOR_ELIGIBILITY_NONE'
           WHEN f.review_state <> 'APPROVED' THEN 'LOCATION_NOT_APPROVED'
           WHEN f.location_link_status = 'REJECTED' THEN 'SOURCE_LINK_REJECTED'
           WHEN f.link_id IS NULL THEN 'NO_RIVER_LINK'
           WHEN NOT f.research_ok THEN 'NOT_ELIGIBLE'
           WHEN NOT f.strict_ok THEN 'RESEARCH_ONLY'
       END AS exclusion_reason
FROM flagged f;

-- Station-day values per type over all loaded observations. A group with more than one
-- distinct value (rounded to 0.001 mS/m) is flagged multi_value and gets no value: it is never
-- reduced by MAX. daily_max_2peaks exists only when both tidal peaks exist on the same date.
CREATE VIEW dss_reference.v_observation_typed AS
WITH grouped AS (
    SELECT o.station_id, o.observation_date, o.aggregation_type AS value_type,
           count(*) AS n_values,
           count(DISTINCT round(o.ec_ms_m::numeric, 3)) AS n_distinct_values,
           min(o.ec_ms_m) AS min_ec_ms_m,
           max(o.ec_ms_m) AS max_ec_ms_m,
           bool_or(o.is_converted) AS any_converted,
           array_agg(DISTINCT dv.dataset_code ORDER BY dv.dataset_code) AS dataset_codes,
           array_agg(DISTINCT o.source_id ORDER BY o.source_id) AS source_ids,
           array_agg(o.observation_id ORDER BY o.observation_id) AS observation_ids
    FROM dss_reference.station_observation o
    JOIN dss_reference.dataset_version dv USING (dataset_version_id)
    GROUP BY o.station_id, o.observation_date, o.aggregation_type
), typed AS (
    SELECT g.*, g.n_distinct_values > 1 AS multi_value,
           CASE WHEN g.n_distinct_values = 1 THEN g.min_ec_ms_m END AS value_ec_ms_m
    FROM grouped g
), peaks AS (
    SELECT am.station_id, am.observation_date, 'daily_max_2peaks'::text AS value_type,
           am.n_values + pm.n_values AS n_values,
           am.n_distinct_values + pm.n_distinct_values AS n_distinct_values,
           least(am.min_ec_ms_m, pm.min_ec_ms_m) AS min_ec_ms_m,
           greatest(am.max_ec_ms_m, pm.max_ec_ms_m) AS max_ec_ms_m,
           am.any_converted OR pm.any_converted AS any_converted,
           ARRAY(SELECT DISTINCT unnest(am.dataset_codes || pm.dataset_codes) ORDER BY 1) AS dataset_codes,
           ARRAY(SELECT DISTINCT unnest(am.source_ids || pm.source_ids) ORDER BY 1) AS source_ids,
           am.observation_ids || pm.observation_ids AS observation_ids,
           am.multi_value OR pm.multi_value AS multi_value,
           CASE WHEN NOT am.multi_value AND NOT pm.multi_value
                THEN greatest(am.value_ec_ms_m, pm.value_ec_ms_m) END AS value_ec_ms_m
    FROM typed am
    JOIN typed pm ON pm.station_id = am.station_id AND pm.observation_date = am.observation_date
                 AND pm.value_type = 'tidal_peak_pm'
    WHERE am.value_type = 'tidal_peak_am'
)
SELECT s.canonical_station, t.station_id, t.observation_date, t.value_type, t.value_ec_ms_m, t.multi_value,
       t.n_values, t.n_distinct_values, t.min_ec_ms_m, t.max_ec_ms_m, t.any_converted,
       t.dataset_codes, t.source_ids, t.observation_ids
FROM (SELECT station_id, observation_date, value_type, n_values, n_distinct_values, min_ec_ms_m, max_ec_ms_m,
             any_converted, dataset_codes, source_ids, observation_ids, multi_value, value_ec_ms_m FROM typed
      UNION ALL
      SELECT station_id, observation_date, value_type, n_values, n_distinct_values, min_ec_ms_m, max_ec_ms_m,
             any_converted, dataset_codes, source_ids, observation_ids, multi_value, value_ec_ms_m FROM peaks) t
JOIN dss_reference.station s USING (station_id);

-- Anchor groups for both policies (same grouping rules as v_observation_typed, restricted to
-- eligible observations, one group per station location and river link).
CREATE VIEW dss_reference.v_daily_anchor AS
WITH candidates AS (
    SELECT 'STRICT'::text AS policy, e.* FROM dss_reference.v_observation_eligibility e WHERE e.strict_ok
    UNION ALL
    SELECT 'RESEARCH'::text, e.* FROM dss_reference.v_observation_eligibility e WHERE e.research_ok
), grouped AS (
    SELECT policy, station_id, location_id, location_version, network_version_id, segment_id, route_code,
           river_link_status, offset_km, observation_date, aggregation_type AS value_type,
           count(*) AS n_values,
           count(DISTINCT round(ec_ms_m::numeric, 3)) AS n_distinct_values,
           min(ec_ms_m) AS min_ec_ms_m,
           bool_or(is_converted) AS any_converted,
           array_agg(DISTINCT source_id ORDER BY source_id) AS source_ids,
           array_agg(observation_id ORDER BY observation_id) AS observation_ids
    FROM candidates
    GROUP BY policy, station_id, location_id, location_version, network_version_id, segment_id, route_code,
             river_link_status, offset_km, observation_date, aggregation_type
), typed AS (
    SELECT g.*, g.n_distinct_values > 1 AS multi_value,
           CASE WHEN g.n_distinct_values = 1 THEN g.min_ec_ms_m END AS value_ec_ms_m
    FROM grouped g
), peaks AS (
    SELECT am.policy, am.station_id, am.location_id, am.location_version, am.network_version_id, am.segment_id,
           am.route_code, am.river_link_status, am.offset_km, am.observation_date,
           'daily_max_2peaks'::text AS value_type,
           am.n_values + pm.n_values AS n_values,
           am.n_distinct_values + pm.n_distinct_values AS n_distinct_values,
           least(am.min_ec_ms_m, pm.min_ec_ms_m) AS min_ec_ms_m,
           am.any_converted OR pm.any_converted AS any_converted,
           ARRAY(SELECT DISTINCT unnest(am.source_ids || pm.source_ids) ORDER BY 1) AS source_ids,
           am.observation_ids || pm.observation_ids AS observation_ids,
           am.multi_value OR pm.multi_value AS multi_value,
           CASE WHEN NOT am.multi_value AND NOT pm.multi_value
                THEN greatest(am.value_ec_ms_m, pm.value_ec_ms_m) END AS value_ec_ms_m
    FROM typed am
    JOIN typed pm ON pm.policy = am.policy AND pm.station_id = am.station_id AND pm.location_id = am.location_id
                 AND pm.location_version = am.location_version AND pm.segment_id = am.segment_id
                 AND pm.observation_date = am.observation_date AND pm.value_type = 'tidal_peak_pm'
    WHERE am.value_type = 'tidal_peak_am'
), unioned AS (
    SELECT policy, station_id, location_id, location_version, network_version_id, segment_id, route_code,
           river_link_status, offset_km, observation_date, value_type, n_values, n_distinct_values, any_converted,
           source_ids, observation_ids, multi_value, value_ec_ms_m FROM typed
    UNION ALL
    SELECT policy, station_id, location_id, location_version, network_version_id, segment_id, route_code,
           river_link_status, offset_km, observation_date, value_type, n_values, n_distinct_values, any_converted,
           source_ids, observation_ids, multi_value, value_ec_ms_m FROM peaks
)
SELECT u.policy, u.observation_date, u.value_type, u.route_code, s.canonical_station, u.station_id,
       u.location_id, u.location_version, l.coordinate_quality, l.anchor_eligibility, l.geom,
       ST_Y(l.geom) AS lat, ST_X(l.geom) AS lon, u.network_version_id, u.segment_id, u.river_link_status,
       u.offset_km, u.value_ec_ms_m, u.multi_value, u.n_values, u.n_distinct_values, u.any_converted,
       u.source_ids, u.observation_ids
FROM unioned u
JOIN dss_reference.station s USING (station_id)
JOIN dss_reference.station_location l ON l.location_id = u.location_id AND l.version = u.location_version;

CREATE VIEW dss_reference.v_daily_anchor_strict AS
SELECT observation_date, value_type, route_code, canonical_station, station_id, location_id, location_version,
       coordinate_quality, anchor_eligibility, geom, lat, lon, network_version_id, segment_id, river_link_status,
       offset_km, value_ec_ms_m, n_values, any_converted, source_ids, observation_ids
FROM dss_reference.v_daily_anchor
WHERE policy = 'STRICT' AND NOT multi_value;

CREATE VIEW dss_reference.v_daily_anchor_research AS
SELECT observation_date, value_type, route_code, canonical_station, station_id, location_id, location_version,
       coordinate_quality, anchor_eligibility, geom, lat, lon, network_version_id, segment_id, river_link_status,
       offset_km, value_ec_ms_m, n_values, any_converted, source_ids, observation_ids
FROM dss_reference.v_daily_anchor
WHERE policy = 'RESEARCH' AND NOT multi_value;

CREATE VIEW dss_reference.v_daily_anchor_coverage AS
WITH observed AS (
    SELECT observation_date, value_type,
           count(DISTINCT station_id) AS n_stations_observed,
           count(*) FILTER (WHERE multi_value) AS n_multi_value_groups
    FROM dss_reference.v_observation_typed
    WHERE value_type <> 'period_max'
    GROUP BY observation_date, value_type
), anchors AS (
    SELECT observation_date, value_type,
           count(DISTINCT station_id) FILTER (WHERE policy = 'STRICT' AND NOT multi_value) AS n_strict_stations,
           count(DISTINCT station_id) FILTER (WHERE policy = 'RESEARCH' AND NOT multi_value) AS n_research_stations,
           count(*) FILTER (WHERE multi_value) AS n_anchor_groups_multi_value_excluded,
           string_agg(DISTINCT canonical_station || '@' || route_code, ';'
                      ORDER BY canonical_station || '@' || route_code)
               FILTER (WHERE policy = 'STRICT' AND NOT multi_value) AS strict_anchors,
           string_agg(DISTINCT canonical_station || '@' || route_code, ';'
                      ORDER BY canonical_station || '@' || route_code)
               FILTER (WHERE policy = 'RESEARCH' AND NOT multi_value) AS research_anchors
    FROM dss_reference.v_daily_anchor
    GROUP BY observation_date, value_type
)
SELECT o.observation_date, o.value_type, o.n_stations_observed, o.n_multi_value_groups,
       coalesce(a.n_strict_stations, 0) AS n_strict_stations,
       coalesce(a.n_research_stations, 0) AS n_research_stations,
       coalesce(a.n_anchor_groups_multi_value_excluded, 0) AS n_anchor_groups_multi_value_excluded,
       o.n_stations_observed - coalesce(a.n_research_stations, 0) AS n_observed_without_research_anchor,
       a.strict_anchors, a.research_anchors
FROM observed o
LEFT JOIN anchors a USING (observation_date, value_type);

CREATE VIEW dss_reference.v_station_coverage AS
WITH flags AS (
    SELECT observation_id,
           bool_or(coordinate_ok) AS coordinate_ok,
           bool_or(geom IS NOT NULL) AS any_coordinate,
           bool_or(strict_ok) AS strict_ok,
           bool_or(research_ok) AS research_ok
    FROM dss_reference.v_observation_eligibility
    GROUP BY observation_id
)
SELECT s.station_id, s.canonical_station,
       count(o.observation_id) AS n_observations,
       count(DISTINCT o.observation_date) AS n_days,
       min(o.observation_date) AS first_date,
       max(o.observation_date) AS last_date,
       array_agg(DISTINCT o.source_id ORDER BY o.source_id) FILTER (WHERE o.source_id IS NOT NULL) AS source_ids,
       array_agg(DISTINCT o.aggregation_type ORDER BY o.aggregation_type)
           FILTER (WHERE o.aggregation_type IS NOT NULL) AS aggregation_types,
       count(o.observation_id) FILTER (WHERE o.is_converted) AS n_converted,
       count(o.observation_id) FILTER (WHERE f.coordinate_ok) AS n_with_eligible_coordinate,
       count(o.observation_id) FILTER (WHERE NOT coalesce(f.coordinate_ok, false)) AS n_without_eligible_coordinate,
       count(o.observation_id) FILTER (WHERE NOT coalesce(f.any_coordinate, false)) AS n_without_any_coordinate,
       count(o.observation_id) FILTER (WHERE f.strict_ok) AS n_strict_anchor_ready,
       count(o.observation_id) FILTER (WHERE f.research_ok) AS n_research_anchor_ready
FROM dss_reference.station s
LEFT JOIN dss_reference.station_observation o USING (station_id)
LEFT JOIN flags f USING (observation_id)
GROUP BY s.station_id, s.canonical_station;

-- MRC rows of the acceptance load against public.conductivity_observation, by site code,
-- local date and value (tolerance 0.005 mS/m). Scope UNIFIED_20261129 uses only the unified
-- dataset; scope ALL_ACC_MRC uses every acceptance MRC dataset version.
CREATE VIEW dss_reference.v_mrc_reconciliation AS
WITH db AS (
    SELECT 'MRC_' || m.external_site_code AS site_code, c.ec_observation_id,
           (c.observed_at AT TIME ZONE 'Asia/Ho_Chi_Minh')::date AS obs_date,
           c.conductivity_ms_per_m AS db_value
    FROM public.conductivity_observation c
    JOIN public.measurement_site m USING (site_id)
), acc AS (
    SELECT o.source_station_code AS site_code, o.observation_id, o.observation_date AS obs_date,
           o.ec_ms_m AS acc_value, dv.dataset_code, dv.source_kind, o.source_file, o.source_row
    FROM dss_reference.station_observation o
    JOIN dss_reference.dataset_version dv USING (dataset_version_id)
    JOIN dss_reference.observation_source src USING (source_id)
    WHERE src.data_type = 'OBSERVED_MRC'
), scoped AS (
    SELECT 'UNIFIED_20261129'::text AS scope, a.*, d.ec_observation_id, d.db_value,
           coalesce(a.site_code, d.site_code) AS any_site, coalesce(a.obs_date, d.obs_date) AS any_date
    FROM (SELECT * FROM acc WHERE source_kind = 'EC_UNIFIED') a
    FULL JOIN db d ON d.site_code = a.site_code AND d.obs_date = a.obs_date
    UNION ALL
    SELECT 'ALL_ACC_MRC'::text, a.*, d.ec_observation_id, d.db_value,
           coalesce(a.site_code, d.site_code), coalesce(a.obs_date, d.obs_date)
    FROM acc a
    FULL JOIN db d ON d.site_code = a.site_code AND d.obs_date = a.obs_date
)
SELECT scope, any_site AS site_code, any_date AS obs_date, observation_id, dataset_code, source_file, source_row,
       acc_value, ec_observation_id, db_value,
       CASE WHEN observation_id IS NULL THEN 'DB_ONLY'
            WHEN ec_observation_id IS NULL THEN 'ACC_ONLY'
            WHEN abs(acc_value - db_value) <= 0.005 THEN 'MATCHED'
            ELSE 'VALUE_MISMATCH' END AS match_status
FROM scoped;

COMMENT ON VIEW dss_reference.v_daily_anchor_strict IS
    'Acceptance DB: anchors with VERIFIED coordinate, APPROVED review, STRICT eligibility and VERIFIED river link; multi-value groups excluded.';
COMMENT ON VIEW dss_reference.v_daily_anchor_research IS
    'Acceptance DB: research anchors (APPROXIMATE allowed with RESEARCH_IF_APPROVED + APPROVED review; PROVISIONAL river link allowed).';

-- Remove default or inherited privileges first (views count as tables for default privileges).
REVOKE ALL ON dss_reference.river_network_version, dss_reference.river_segment, dss_reference.station_river_link,
    dss_reference.gate_code_crosswalk, dss_reference.gate_river_link, dss_reference.v_observation_eligibility,
    dss_reference.v_daily_anchor, dss_reference.v_observation_typed, dss_reference.v_daily_anchor_strict,
    dss_reference.v_daily_anchor_research, dss_reference.v_daily_anchor_coverage, dss_reference.v_station_coverage,
    dss_reference.v_mrc_reconciliation FROM PUBLIC, webgis_reader, webgis_writer;
DO $$
DECLARE seq text;
BEGIN
    FOR seq IN SELECT pg_get_serial_sequence('dss_reference.' || t, c) FROM (VALUES
        ('river_network_version', 'network_version_id'), ('river_segment', 'segment_id'),
        ('station_river_link', 'link_id'), ('gate_code_crosswalk', 'crosswalk_id'),
        ('gate_river_link', 'link_id')) AS v(t, c)
    LOOP
        EXECUTE format('REVOKE ALL ON SEQUENCE %s FROM PUBLIC, webgis_reader, webgis_writer', seq);
    END LOOP;
END $$;

GRANT SELECT ON dss_reference.v_observation_typed, dss_reference.v_daily_anchor_strict,
    dss_reference.v_daily_anchor_research, dss_reference.v_daily_anchor_coverage,
    dss_reference.v_station_coverage, dss_reference.v_mrc_reconciliation,
    dss_reference.v_station_location_current, dss_reference.v_station_physical TO webgis_reader;
