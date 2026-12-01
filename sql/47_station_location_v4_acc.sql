-- Migration 47 (acceptance database only): columns of station_location_v4 (owner decision 01/12/2026).
-- The five columns are added as nullable, so rows loaded from v3 stay valid (NULL = not stated by
-- the file). v_station_location_current (42) is left as it is; v_station_location_current_v4
-- exposes the new columns.
DO $$ BEGIN
    IF current_database() <> 'dongthap_gis_acc' THEN
        RAISE EXCEPTION 'Migration 47 is only for dongthap_gis_acc; connected to %', current_database();
    END IF;
    IF to_regclass('dss_reference.v_observation_analysis') IS NULL THEN
        RAISE EXCEPTION 'Apply 46_frozen_insert_guard_acc.sql first';
    END IF;
END $$;

ALTER TABLE dss_reference.station_location
    ADD COLUMN research_use text CHECK (research_use IS NULL OR research_use IN
        ('DAILY_ANCHOR_RESEARCH', 'PERIOD_MAX_ONLY', 'DISPLAY_ONLY', 'DISPLAY_ONLY_UNTIL_ROUTE_CONFIRMED',
         'MONTHLY_SAMPLE_ONLY', 'NONE')),
    ADD COLUMN route_condition text,
    ADD COLUMN display_allowed boolean,
    ADD COLUMN owner_decision text,
    ADD COLUMN derived_from text,
    ADD CONSTRAINT station_location_daily_research_use_check CHECK (
        research_use IS DISTINCT FROM 'DAILY_ANCHOR_RESEARCH'
        OR (anchor_eligibility <> 'NONE' AND review_state = 'APPROVED' AND geom IS NOT NULL));

COMMENT ON COLUMN dss_reference.station_location.research_use IS
    'station_location_v4: approved use (DAILY_ANCHOR_RESEARCH, PERIOD_MAX_ONLY, DISPLAY_ONLY, '
    'DISPLAY_ONLY_UNTIL_ROUTE_CONFIRMED, MONTHLY_SAMPLE_ONLY, NONE); NULL for rows loaded from v3.';
COMMENT ON COLUMN dss_reference.station_location.route_condition IS
    'station_location_v4: route used, or pending route condition, as written by the owner decision.';

CREATE VIEW dss_reference.v_station_location_current_v4 AS
SELECT c.location_id, c.version, c.station_id, s.canonical_station, c.scope_source_ids, c.scope_station_ids,
       c.scope_aggregations, c.geom, ST_Y(c.geom) AS lat, ST_X(c.geom) AS lon, c.location_kind,
       c.coordinate_quality, c.uncertainty_m, c.uncertainty_basis, c.review_state, c.link_status,
       c.anchor_eligibility, l.research_use, l.route_condition, l.display_allowed, l.owner_decision,
       l.derived_from, c.supersedes, c.dataset_version_id, c.content_sha256
FROM dss_reference.v_station_location_current c
JOIN dss_reference.station_location l ON l.location_id = c.location_id AND l.version = c.version
JOIN dss_reference.station s ON s.station_id = c.station_id;

REVOKE ALL ON dss_reference.v_station_location_current_v4 FROM PUBLIC, webgis_reader, webgis_writer;
GRANT SELECT ON dss_reference.v_station_location_current_v4 TO webgis_reader;
