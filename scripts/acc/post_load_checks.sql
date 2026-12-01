-- Runbook step 10 checks plus the frozen-dataset guard, on dongthap_gis_acc. Read-only except one INSERT
-- attempt inside a transaction that is always rolled back.
\set ON_ERROR_STOP on
SELECT current_database() AS database, current_user AS role, inet_server_port() AS port;
\echo == MRC reconciliation with public (restored copy of the real public schema)
SELECT scope, match_status, count(*) FROM dss_reference.v_mrc_reconciliation GROUP BY 1, 2 ORDER BY 1, 2;
\echo == Integrated observation view
SELECT source_kind, count(*), count(*) FILTER (WHERE data_type = 'OBSERVED_MRC') AS mrc
FROM dss_reference.v_observation_analysis GROUP BY ROLLUP (1) ORDER BY 1;
SELECT count(*) AS mrc_duplicate_groups FROM dss_reference.v_observation_analysis_mrc_duplicates;
\echo == Daily labels
SELECT status, count(*) FROM dss_reference.v_daily_peak_label GROUP BY 1 ORDER BY 1;
\echo == Dataset versions
SELECT dataset_code, row_count, frozen, sha256 FROM dss_reference.dataset_version ORDER BY 1;
\echo == Research anchor locations, association and route decisions
SELECT l.location_id, a.resolved_route_code, a.connectivity_status, a.route_review_status, l.anchor_eligibility
FROM dss_reference.station_river_association a
JOIN dss_reference.v_station_location_current_v4 l ON l.location_id = a.location_id AND l.version = a.location_version
WHERE l.research_use = 'DAILY_ANCHOR_RESEARCH' ORDER BY 1;
SELECT decision_id, route_code, projected_chainage_km, span_low_km, span_high_km, hydraulic_connectivity
FROM dss_reference.station_route_decision ORDER BY 1;
SELECT policy, count(*) AS anchor_rows, count(DISTINCT location_id) AS locations, count(DISTINCT observation_date) AS days
FROM dss_reference.v_daily_anchor_v4 GROUP BY 1 ORDER BY 1;
SELECT count(*) AS strict_locations FROM dss_reference.v_daily_anchor_location_v4 WHERE daily_strict_ok;
\echo == Frozen dataset guard: an INSERT into the frozen EC_UNIFIED_20261129 version must fail
\set ON_ERROR_STOP off
BEGIN;
INSERT INTO dss_reference.station_observation (dataset_version_id, station_id, source_id, source_file, source_row,
       source_station_code, ec_ms_m, aggregation_type, observation_date)
SELECT dv.dataset_version_id, s.station_id, 'mrc_raw', 'acceptance-guard-test', 999999, 'TEST', 1, 'sample', DATE '2000-01-01'
FROM dss_reference.dataset_version dv, dss_reference.station s
WHERE dv.dataset_code = 'EC_UNIFIED_20261129' LIMIT 1;
ROLLBACK;
