-- Migration 49 (acceptance database only): daily anchor views keyed by research_use and the
-- resolved route, and the corrected daily peak label with the sources of its events.
--
-- Gap closed (WP C): v_daily_anchor_research (44) keys anchors on the declared axis route code
-- of station_river_link and still returns MRC 'sample' rows whose v4 location says
-- MONTHLY_SAMPLE_ONLY. From 49 on:
--   * a location can anchor a daily layer only when research_use = 'DAILY_ANCHOR_RESEARCH'
--     (RESEARCH policy), or when it meets the STRICT rule (VERIFIED coordinate, STRICT eligibility,
--     VERIFIED link, approved) and research_use does not name another use (NULL or DAILY_ANCHOR_RESEARCH);
--   * only daily observation types (at_07h, tidal_peak_am, tidal_peak_pm, daily_max_2peaks) are anchors;
--   * the observation must be inside the location scope (source id, aggregation, station);
--   * the route key is resolved_route_code (station_river_association), never the declared axis.
-- Views 42-48 are left unchanged. The writer role receives no privilege on these views.
DO $$ BEGIN
    IF current_database() <> 'dongthap_gis_acc' THEN
        RAISE EXCEPTION 'Migration 49 is only for dongthap_gis_acc; connected to %', current_database();
    END IF;
    IF to_regclass('dss_reference.v_station_river_structure') IS NULL THEN
        RAISE EXCEPTION 'Apply 48_river_structure_acc.sql first';
    END IF;
END $$;

-- Current v4 locations with the daily-use decision for each policy and the resolved route.
CREATE VIEW dss_reference.v_daily_anchor_location_v4 AS
WITH loc AS (
    SELECT l.location_id, l.version AS location_version, l.station_id, l.canonical_station,
           l.scope_source_ids, l.scope_station_ids, l.scope_aggregations, l.lat, l.lon, l.location_kind,
           l.coordinate_quality, l.uncertainty_m, l.uncertainty_basis, l.review_state, l.link_status,
           sl.link_evidence, l.anchor_eligibility, sl.evidence, sl.reason, sl.constraints, l.supersedes,
           l.research_use, l.route_condition, l.display_allowed, l.dataset_version_id,
           dv.dataset_code AS location_dataset_code, dv.sha256 AS location_dataset_sha256
    FROM dss_reference.v_station_location_current_v4 l
    JOIN dss_reference.station_location sl ON sl.location_id = l.location_id AND sl.version = l.version
    LEFT JOIN dss_reference.dataset_version dv ON dv.dataset_version_id = l.dataset_version_id
), assoc AS (
    SELECT DISTINCT ON (a.location_id, a.location_version)
           a.location_id, a.location_version, a.network_version_id, a.resolved_route_code,
           a.connectivity_status, a.hydrological_link_status, a.route_review_status
    FROM dss_reference.station_river_association a
    ORDER BY a.location_id, a.location_version, a.network_version_id DESC
), flagged AS (
    SELECT loc.*, assoc.network_version_id,
           coalesce(assoc.resolved_route_code, 'NONE') AS resolved_route_code,
           assoc.connectivity_status, assoc.hydrological_link_status, assoc.route_review_status,
           (loc.lat IS NOT NULL AND loc.review_state = 'APPROVED' AND loc.coordinate_quality = 'VERIFIED'
            AND loc.anchor_eligibility = 'STRICT' AND loc.link_status = 'VERIFIED'
            AND (loc.research_use IS NULL OR loc.research_use = 'DAILY_ANCHOR_RESEARCH')) AS daily_strict_ok,
           (loc.lat IS NOT NULL AND loc.review_state = 'APPROVED'
            AND loc.coordinate_quality IN ('VERIFIED', 'APPROXIMATE')
            AND loc.anchor_eligibility IN ('STRICT', 'RESEARCH_IF_APPROVED')
            AND loc.link_status IN ('VERIFIED', 'PROVISIONAL')
            AND loc.research_use = 'DAILY_ANCHOR_RESEARCH') AS daily_research_use_ok
    FROM loc
    LEFT JOIN assoc ON assoc.location_id = loc.location_id AND assoc.location_version = loc.location_version
)
SELECT f.*, (f.daily_strict_ok OR f.daily_research_use_ok) AS daily_research_ok,
       CASE
           WHEN f.lat IS NULL THEN 'LOCATION_WITHOUT_COORDINATE'
           WHEN f.coordinate_quality = 'REJECTED' THEN 'COORDINATE_REJECTED'
           WHEN f.review_state <> 'APPROVED' THEN 'LOCATION_NOT_APPROVED'
           WHEN f.anchor_eligibility = 'NONE' THEN 'ANCHOR_ELIGIBILITY_NONE'
           WHEN f.daily_strict_ok THEN NULL
           WHEN f.research_use IS DISTINCT FROM 'DAILY_ANCHOR_RESEARCH'
               THEN 'RESEARCH_USE_' || coalesce(f.research_use, 'NOT_STATED')
           WHEN NOT f.daily_research_use_ok THEN 'NOT_ELIGIBLE'
       END AS daily_exclusion_reason
FROM flagged f;

-- Daily anchors per policy, observation date, observation type and resolved route. Value rule for
-- daily_max_2peaks is LEGACY_MAX_AM_PM (max of every AM and PM value of the day, both phases
-- required), the rule of the CSV daily layer. The corrected rule is in v_daily_peak_label_sources_v4.
CREATE VIEW dss_reference.v_daily_anchor_v4 AS
WITH obs AS (
    SELECT o.observation_id, o.station_id, s.canonical_station, o.observation_date, o.aggregation_type,
           o.ec_ms_m, o.is_converted, o.source_id, o.source_station_code, dv.dataset_code
    FROM dss_reference.station_observation o
    JOIN dss_reference.dataset_version dv USING (dataset_version_id)
    JOIN dss_reference.station s USING (station_id)
    WHERE o.aggregation_type IN ('at_07h', 'tidal_peak_am', 'tidal_peak_pm')
), matched AS (
    SELECT p.policy, o.*, l.location_id, l.location_version, l.resolved_route_code, l.research_use, l.lat, l.lon,
           l.coordinate_quality, l.link_status, l.anchor_eligibility
    FROM obs o
    JOIN dss_reference.v_daily_anchor_location_v4 l
      ON l.station_id = o.station_id
     AND (cardinality(l.scope_source_ids) = 0 OR o.source_id = ANY (l.scope_source_ids))
     AND (cardinality(l.scope_aggregations) = 0 OR o.aggregation_type = ANY (l.scope_aggregations))
     AND (cardinality(l.scope_station_ids) = 0 OR o.canonical_station = ANY (l.scope_station_ids)
          OR o.source_station_code = ANY (l.scope_station_ids))
    CROSS JOIN LATERAL (VALUES ('STRICT'::text, l.daily_strict_ok), ('RESEARCH'::text, l.daily_research_ok)) p(policy, ok)
    WHERE p.ok AND l.resolved_route_code <> 'NONE'
), single AS (
    SELECT policy, station_id, canonical_station, location_id, location_version, resolved_route_code, research_use,
           lat, lon, coordinate_quality, link_status, anchor_eligibility, observation_date,
           aggregation_type AS value_type, max(ec_ms_m) AS value_ec_ms_m, count(*) AS n_values,
           count(DISTINCT round(ec_ms_m::numeric, 3)) > 1 AS multi_value, bool_or(is_converted) AS any_converted,
           array_agg(DISTINCT source_id ORDER BY source_id) AS source_ids,
           array_agg(DISTINCT dataset_code ORDER BY dataset_code) AS dataset_codes,
           array_agg(observation_id ORDER BY observation_id) AS observation_ids
    FROM matched
    GROUP BY policy, station_id, canonical_station, location_id, location_version, resolved_route_code, research_use,
             lat, lon, coordinate_quality, link_status, anchor_eligibility, observation_date, aggregation_type
), peaks AS (
    SELECT am.policy, am.station_id, am.canonical_station, am.location_id, am.location_version,
           am.resolved_route_code, am.research_use, am.lat, am.lon, am.coordinate_quality, am.link_status,
           am.anchor_eligibility, am.observation_date, 'daily_max_2peaks'::text AS value_type,
           greatest(am.value_ec_ms_m, pm.value_ec_ms_m) AS value_ec_ms_m, am.n_values + pm.n_values AS n_values,
           am.multi_value OR pm.multi_value AS multi_value, am.any_converted OR pm.any_converted AS any_converted,
           ARRAY(SELECT DISTINCT unnest(am.source_ids || pm.source_ids) ORDER BY 1) AS source_ids,
           ARRAY(SELECT DISTINCT unnest(am.dataset_codes || pm.dataset_codes) ORDER BY 1) AS dataset_codes,
           am.observation_ids || pm.observation_ids AS observation_ids
    FROM single am
    JOIN single pm ON pm.policy = am.policy AND pm.station_id = am.station_id AND pm.location_id = am.location_id
                  AND pm.location_version = am.location_version AND pm.observation_date = am.observation_date
                  AND pm.value_type = 'tidal_peak_pm'
    WHERE am.value_type = 'tidal_peak_am'
)
SELECT u.policy, u.observation_date, u.value_type, r.route_code AS resolved_route_code, u.research_use,
       u.canonical_station, u.station_id, u.location_id, u.location_version, u.coordinate_quality, u.link_status,
       u.anchor_eligibility, u.lat, u.lon, u.value_ec_ms_m, u.multi_value, u.n_values, u.any_converted,
       u.source_ids, u.dataset_codes, u.observation_ids, 'LEGACY_MAX_AM_PM'::text AS label_rule
FROM (SELECT * FROM single UNION ALL SELECT * FROM peaks) u
CROSS JOIN LATERAL unnest(string_to_array(u.resolved_route_code, ';')) AS r(route_code);

-- Corrected daily label (first-published values of the day's events) with the sources of the events.
CREATE VIEW dss_reference.v_daily_peak_label_sources_v4 AS
SELECT v.dataset_code, dv.dataset_version_id, dv.sha256 AS dataset_sha256, v.canonical_station, v.station_id,
       v.label_date, v.season, v.status, v.value_ec_ms_m, v.value_basis, v.n_events, v.event_ids, v.peak_times,
       v.flags, v.value_consistent_with_events, src.source_ids, src.n_appearances, 'CORRECTED'::text AS label_rule
FROM dss_reference.v_daily_peak_label v
JOIN dss_reference.dataset_version dv ON dv.dataset_code = v.dataset_code
LEFT JOIN LATERAL (
    SELECT array_agg(DISTINCT e.source_id ORDER BY e.source_id) AS source_ids,
           sum(e.n_appearances)::integer AS n_appearances
    FROM dss_reference.daily_peak_label_event le
    JOIN dss_reference.tide_peak_event e USING (dataset_version_id, event_id)
    WHERE le.dataset_version_id = dv.dataset_version_id AND le.station_id = v.station_id
      AND le.label_date = v.label_date
) src ON true;

-- Identity of the data versions a reader-role client reports with its results (no content rows).
CREATE VIEW dss_reference.v_acceptance_source_versions AS
SELECT 'DATASET'::text AS version_kind, dataset_code AS code, dataset_version_id AS version_id, source_kind,
       sha256::text AS sha256, row_count, frozen
FROM dss_reference.dataset_version
UNION ALL
SELECT 'NETWORK'::text, network_code, network_version_id, 'RIVER_NETWORK'::text, sha256::text, n_segments, NULL::boolean
FROM dss_reference.river_network_version;

COMMENT ON VIEW dss_reference.v_daily_anchor_location_v4 IS
    'Acceptance DB (49): v4 locations with daily_strict_ok / daily_research_ok (research_use DAILY_ANCHOR_RESEARCH '
    'or the STRICT rule) and resolved_route_code from station_river_association.';
COMMENT ON VIEW dss_reference.v_daily_anchor_v4 IS
    'Acceptance DB (49): daily anchors keyed by resolved_route_code; daily types only; LEGACY_MAX_AM_PM value rule.';
COMMENT ON VIEW dss_reference.v_daily_peak_label_sources_v4 IS
    'Acceptance DB (49): v_daily_peak_label with the source ids of the label events (CORRECTED rule).';
COMMENT ON VIEW dss_reference.v_acceptance_source_versions IS
    'Acceptance DB (49): code, id, SHA-256 and frozen flag of dataset and network versions (identity only).';

REVOKE ALL ON dss_reference.v_daily_anchor_location_v4, dss_reference.v_daily_anchor_v4,
    dss_reference.v_daily_peak_label_sources_v4, dss_reference.v_acceptance_source_versions
    FROM PUBLIC, webgis_reader, webgis_writer;
GRANT SELECT ON dss_reference.v_daily_anchor_location_v4, dss_reference.v_daily_anchor_v4,
    dss_reference.v_daily_peak_label_sources_v4, dss_reference.v_acceptance_source_versions TO webgis_reader;
