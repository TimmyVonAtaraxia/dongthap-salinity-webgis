-- Salinity & spatial warehouse tables in dss_reference with PostgreSQL RLS + export audit helper.
-- Preserves all least-privilege grants (webgis_reader read-only; webgis_writer append via SECURITY DEFINER).

CREATE TABLE IF NOT EXISTS dss_reference.salinity_daily_obs (
    obs_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    station_id varchar(80) NOT NULL,
    obs_date date NOT NULL,
    statistic varchar(40) NOT NULL,
    parameter varchar(32) NOT NULL DEFAULT 'salinity',
    value_native double precision,
    value_ec_ms_m double precision,
    unit_native varchar(80) NOT NULL DEFAULT 'g/L',
    observation_time_local varchar(16),
    source_dataset varchar(120) NOT NULL,
    value_note text,
    is_supplement boolean NOT NULL DEFAULT false,
    is_live boolean NOT NULL DEFAULT false,
    rights_class varchar(16) NOT NULL CHECK (rights_class IN ('PUBLIC', 'INTERNAL'))
);
CREATE INDEX IF NOT EXISTS salinity_daily_obs_lookup_idx
    ON dss_reference.salinity_daily_obs (station_id, statistic, obs_date DESC);
CREATE INDEX IF NOT EXISTS salinity_daily_obs_rights_idx
    ON dss_reference.salinity_daily_obs (rights_class, station_id, obs_date DESC);

ALTER TABLE dss_reference.salinity_daily_obs ENABLE ROW LEVEL SECURITY;
ALTER TABLE dss_reference.salinity_daily_obs FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS salinity_obs_scope_select ON dss_reference.salinity_daily_obs;
CREATE POLICY salinity_obs_scope_select ON dss_reference.salinity_daily_obs
    FOR SELECT TO webgis_reader
    USING (
        rights_class = 'PUBLIC'
        OR current_setting('webgis.access_scope', true) = 'INTERNAL'
    );

-- Returns only dates where INTERNAL rows exist for guest withholding counts; exposes zero numeric readings.
CREATE OR REPLACE FUNCTION dss_reference.salinity_withheld_dates(
    p_station_id text,
    p_stats text[],
    p_field text
) RETURNS TABLE(obs_date date)
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = pg_catalog, dss_reference, pg_temp
AS $$
BEGIN
    IF p_field NOT IN ('value_native', 'value_ec_ms_m') THEN
        RAISE EXCEPTION 'Invalid salinity field: %', p_field;
    END IF;
    RETURN QUERY
    SELECT DISTINCT s.obs_date
    FROM dss_reference.salinity_daily_obs s
    WHERE s.station_id = p_station_id
      AND s.statistic = ANY(p_stats)
      AND (NOT s.is_supplement OR s.parameter = 'salinity')
      AND s.rights_class = 'INTERNAL'
      AND (
          (p_field = 'value_native' AND s.value_native IS NOT NULL)
          OR (p_field = 'value_ec_ms_m' AND s.value_ec_ms_m IS NOT NULL)
      );
END;
$$;
REVOKE ALL ON FUNCTION dss_reference.salinity_withheld_dates(text, text[], text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION dss_reference.salinity_withheld_dates(text, text[], text) TO webgis_reader;

CREATE TABLE IF NOT EXISTS dss_reference.salinity_daily_forecast (
    forecast_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    station_id varchar(80) NOT NULL,
    target_date date NOT NULL,
    target_type varchar(16) NOT NULL CHECK (target_type IN ('h07', 'peak2')),
    lead_days smallint NOT NULL CHECK (lead_days BETWEEN 1 AND 7),
    model_tag varchar(48) NOT NULL,
    priority smallint NOT NULL,
    pred_g_l double precision NOT NULL CHECK (pred_g_l >= 0 AND pred_g_l < 'Infinity'::double precision),
    UNIQUE (station_id, target_date, target_type, model_tag)
);
CREATE INDEX IF NOT EXISTS salinity_daily_forecast_lookup_idx
    ON dss_reference.salinity_daily_forecast (station_id, target_type, target_date DESC, priority ASC, lead_days ASC);

CREATE TABLE IF NOT EXISTS dss_reference.tide_daily_fes (
    point_code varchar(32) NOT NULL,
    tide_date date NOT NULL,
    tide_max_cm double precision NOT NULL,
    tide_min_cm double precision NOT NULL,
    tide_range_cm double precision NOT NULL,
    PRIMARY KEY (point_code, tide_date)
);

REVOKE ALL ON TABLE dss_reference.salinity_daily_obs FROM PUBLIC, webgis_writer;
REVOKE ALL ON TABLE dss_reference.salinity_daily_forecast FROM PUBLIC, webgis_writer;
REVOKE ALL ON TABLE dss_reference.tide_daily_fes FROM PUBLIC, webgis_writer;
GRANT SELECT ON TABLE
    dss_reference.salinity_daily_obs,
    dss_reference.salinity_daily_forecast,
    dss_reference.tide_daily_fes
    TO webgis_reader;

-- Expand audit_log actions while keeping direct table privileges revoked from application roles.
ALTER TABLE webgis_security.audit_log DROP CONSTRAINT IF EXISTS audit_log_action_check;
ALTER TABLE webgis_security.audit_log
    ADD CONSTRAINT audit_log_action_check
    CHECK (action IN ('INSERT', 'EXPORT_CSV', 'EXPORT_XLSX', 'READ_INTERNAL'));

CREATE OR REPLACE FUNCTION webgis_security.record_data_access(
    p_action text,
    p_table_name text,
    p_record_id text
) RETURNS void
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, webgis_security, pg_temp
AS $$
BEGIN
    IF p_action NOT IN ('EXPORT_CSV', 'EXPORT_XLSX', 'READ_INTERNAL') THEN
        RAISE EXCEPTION 'Unsupported audit action: %', p_action;
    END IF;
    INSERT INTO webgis_security.audit_log(database_actor, application_actor, table_name, action, record_id)
    VALUES (
        session_user,
        coalesce(nullif(current_setting('webgis.actor', true), ''), 'ANONYMOUS'),
        left(coalesce(nullif(btrim(p_table_name), ''), 'unknown'), 120),
        p_action,
        left(coalesce(nullif(btrim(p_record_id), ''), 'unknown'), 160)
    );
END;
$$;
REVOKE ALL ON FUNCTION webgis_security.record_data_access(text, text, text) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION webgis_security.record_data_access(text, text, text) TO webgis_writer;
