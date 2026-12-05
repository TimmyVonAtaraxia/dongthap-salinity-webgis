-- 51: Schema meteo_etl cho ETL khi tuong hang ngay (Open-Meteo Forecast + ERA5 Archive).
-- Chay qua: python scripts/db/apply_dss_migration.py --file sql/51_meteo_daily_etl.sql --version 51_meteo_daily_etl --apply
-- Chi TAO MOI schema meteo_etl. Khong sua bang public.*, dss_reference.*, webgis_*.
-- Rollback: python scripts/db/rollback_meteo_daily_etl.py --apply (dung sql/51_meteo_daily_etl_down.sql).

DO $$
BEGIN
    IF current_database() <> 'dongthap_gis' THEN
        RAISE EXCEPTION 'Migration 51 chi chay tren dongthap_gis. Dang o: %', current_database();
    END IF;
    IF to_regnamespace('meteo_etl') IS NOT NULL THEN
        RAISE EXCEPTION 'Schema meteo_etl da ton tai; khong chay lai migration 51.';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_extension WHERE extname = 'postgis') THEN
        RAISE EXCEPTION 'Can PostGIS truoc khi chay migration 51.';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'webgis_reader') THEN
        RAISE EXCEPTION 'Thieu role webgis_reader (sql/31_database_security.sql).';
    END IF;
END $$;

CREATE SCHEMA meteo_etl;
COMMENT ON SCHEMA meteo_etl IS
    'ETL khi tuong hang ngay. Tach biet khoi public/dss_reference; khong phai nhan EC, khong phai du bao man.';

-- ---------------------------------------------------------------------------
-- 1. Danh muc diem thu khi tuong
-- ---------------------------------------------------------------------------
CREATE TABLE meteo_etl.meteo_station (
    station_code varchar(64) PRIMARY KEY CHECK (station_code ~ '^[A-Z0-9][A-Z0-9_]{1,63}$'),
    station_name text NOT NULL CHECK (btrim(station_name) <> ''),
    lat double precision NOT NULL CHECK (lat BETWEEN -90 AND 90),
    lon double precision NOT NULL CHECK (lon BETWEEN -180 AND 180),
    geom geometry(Point, 4326) GENERATED ALWAYS AS (ST_SetSRID(ST_MakePoint(lon, lat), 4326)) STORED,
    coordinate_quality varchar(24) NOT NULL
        CHECK (coordinate_quality IN ('VERIFIED', 'APPROXIMATE', 'PENDING', 'REFERENCE_GRID')),
    coordinate_source text NOT NULL CHECK (btrim(coordinate_source) <> ''),
    axis_role varchar(32) NOT NULL
        CHECK (axis_role IN ('UPSTREAM', 'MIDSTREAM', 'ESTUARY', 'OFFSHORE', 'DAILY_MODEL')),
    onshore_axis_deg double precision NOT NULL DEFAULT 115 CHECK (onshore_axis_deg >= 0 AND onshore_axis_deg < 360),
    measurement_site_code varchar(64),
    is_active boolean NOT NULL DEFAULT true,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX meteo_station_geom_idx ON meteo_etl.meteo_station USING gist (geom);
COMMENT ON TABLE meteo_etl.meteo_station IS
    'Diem lay khi tuong dang luoi (Open-Meteo/ERA5) tai toa do tram. Khong phai tram do khi tuong mat dat.';
COMMENT ON COLUMN meteo_etl.meteo_station.onshore_axis_deg IS
    'Huong gio (theo quy uoc khi tuong: huong gio THOI TU) duoc coi la thoi tu bien vao cua song. Mac dinh 115 do (ESE), can chu du an xac nhan.';
COMMENT ON COLUMN meteo_etl.meteo_station.measurement_site_code IS
    'Lien ket mem toi public.measurement_site.site_code (khong FK de khong rang buoc schema dang phuc vu).';

INSERT INTO meteo_etl.meteo_station
    (station_code, station_name, lat, lon, coordinate_quality, coordinate_source, axis_role, measurement_site_code)
VALUES
    ('TAN_CHAU', 'Tân Châu (MRC)', 10.80062008, 105.2480164, 'VERIFIED', 'station_location_v5_20261201', 'UPSTREAM', 'MRC_VN_019803'),
    ('MY_THUAN', 'Mỹ Thuận (MRC)', 10.27532005, 105.9263229, 'VERIFIED', 'station_location_v5_20261201', 'MIDSTREAM', 'MRC_VN_019804'),
    ('MY_THO', 'Mỹ Tho (MRC)', 10.35912163, 106.3529997, 'VERIFIED', 'station_location_v5_20261201', 'MIDSTREAM', 'MRC_VN_019805'),
    ('HOA_BINH', 'Hòa Bình', 10.29712942, 106.5929704, 'VERIFIED', 'station_location_v5_20261201', 'ESTUARY', NULL),
    ('VAM_GIONG', 'Vàm Giồng', 10.300887, 106.548484, 'APPROXIMATE', 'station_location_v5_20261201', 'DAILY_MODEL', NULL),
    ('LONG_HAI', 'Long Hải', 10.280388, 106.654422, 'APPROXIMATE', 'station_location_v5_20261201', 'ESTUARY', NULL),
    ('RACH_MUONG', 'Rạch Mương', 10.254012, 106.663078, 'PENDING', 'station_location_v5_20261201', 'DAILY_MODEL', NULL),
    ('VAM_KENH', 'Vàm Kênh', 10.27429962, 106.7371368, 'VERIFIED', 'station_location_v5_20261201', 'DAILY_MODEL', NULL),
    ('CUA_TIEU_OFFSHORE', 'Biên biển Cửa Tiểu', 10.2635, 106.7504, 'REFERENCE_GRID', 'scripts/live/sources.py openmeteo point', 'OFFSHORE', NULL);

-- ---------------------------------------------------------------------------
-- 2. Nhat ky moi lan chay ETL
-- ---------------------------------------------------------------------------
CREATE TABLE meteo_etl.etl_run (
    run_id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    pipeline_name varchar(64) NOT NULL DEFAULT 'meteo_daily_etl',
    source_code varchar(32) NOT NULL
        CHECK (source_code IN ('OPENMETEO_FORECAST', 'OPENMETEO_ERA5', 'NASA_POWER_DAILY', 'FEATURE_BUILD')),
    run_mode varchar(24) NOT NULL CHECK (run_mode IN ('DAILY_INCREMENTAL', 'BACKFILL', 'REBUILD_FEATURES')),
    requested_start date,
    requested_end date,
    started_at_utc timestamptz NOT NULL DEFAULT now(),
    completed_at_utc timestamptz,
    status varchar(16) NOT NULL DEFAULT 'RUNNING' CHECK (status IN ('RUNNING', 'SUCCESS', 'PARTIAL', 'FAILED')),
    stations_requested smallint NOT NULL DEFAULT 0 CHECK (stations_requested >= 0),
    stations_succeeded smallint NOT NULL DEFAULT 0 CHECK (stations_succeeded >= 0),
    rows_observed_upserted integer NOT NULL DEFAULT 0 CHECK (rows_observed_upserted >= 0),
    rows_forecast_inserted integer NOT NULL DEFAULT 0 CHECK (rows_forecast_inserted >= 0),
    rows_features_written integer NOT NULL DEFAULT 0 CHECK (rows_features_written >= 0),
    rows_quarantined integer NOT NULL DEFAULT 0 CHECK (rows_quarantined >= 0),
    raw_manifest_path text,
    raw_sha256 char(64) CHECK (raw_sha256 IS NULL OR raw_sha256 ~ '^[0-9a-f]{64}$'),
    error_summary jsonb NOT NULL DEFAULT '{}'::jsonb CHECK (jsonb_typeof(error_summary) = 'object'),
    CHECK (stations_succeeded <= stations_requested),
    CHECK (requested_end IS NULL OR requested_start IS NULL OR requested_end >= requested_start),
    CHECK (completed_at_utc IS NULL OR completed_at_utc >= started_at_utc),
    CHECK ((status = 'RUNNING') = (completed_at_utc IS NULL))
);
CREATE INDEX etl_run_started_idx ON meteo_etl.etl_run (started_at_utc DESC);
CREATE INDEX etl_run_source_idx ON meteo_etl.etl_run (source_code, started_at_utc DESC);
COMMENT ON TABLE meteo_etl.etl_run IS 'Moi lan chay extract/transform/load mot nguon; dung truy vet hang du lieu qua run_id.';

-- ---------------------------------------------------------------------------
-- 3. Khi tuong ngay da xay ra (reanalysis ERA5, past_days cua API du bao)
-- ---------------------------------------------------------------------------
CREATE TABLE meteo_etl.daily_observed (
    observed_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    station_code varchar(64) NOT NULL REFERENCES meteo_etl.meteo_station (station_code),
    source_code varchar(32) NOT NULL
        CHECK (source_code IN ('OPENMETEO_ERA5', 'OPENMETEO_FORECAST_PAST', 'NASA_POWER_DAILY')),
    obs_date date NOT NULL CHECK (obs_date >= DATE '1940-01-01'),
    data_kind varchar(24) NOT NULL
        CHECK (data_kind IN ('REANALYSIS', 'PAST_DAYS_ANALYSIS', 'STATION_OBSERVED')),
    precip_sum_mm double precision CHECK (precip_sum_mm BETWEEN 0 AND 1000),
    temp_mean_c double precision CHECK (temp_mean_c BETWEEN -10 AND 55),
    temp_max_c double precision CHECK (temp_max_c BETWEEN -10 AND 60),
    temp_min_c double precision CHECK (temp_min_c BETWEEN -20 AND 55),
    rh_mean_pct double precision CHECK (rh_mean_pct BETWEEN 0 AND 100),
    et0_sum_mm double precision CHECK (et0_sum_mm BETWEEN 0 AND 30),
    shortwave_rad_mj_m2 double precision CHECK (shortwave_rad_mj_m2 BETWEEN 0 AND 45),
    msl_pressure_mean_hpa double precision CHECK (msl_pressure_mean_hpa BETWEEN 870 AND 1090),
    msl_pressure_min_hpa double precision CHECK (msl_pressure_min_hpa BETWEEN 870 AND 1090),
    wind_speed_mean_ms double precision CHECK (wind_speed_mean_ms BETWEEN 0 AND 100),
    wind_speed_max_ms double precision CHECK (wind_speed_max_ms BETWEEN 0 AND 100),
    wind_gust_max_ms double precision CHECK (wind_gust_max_ms BETWEEN 0 AND 120),
    wind_dir_dominant_deg double precision CHECK (wind_dir_dominant_deg >= 0 AND wind_dir_dominant_deg < 360),
    wind_u_mean_ms double precision CHECK (wind_u_mean_ms BETWEEN -100 AND 100),
    wind_v_mean_ms double precision CHECK (wind_v_mean_ms BETWEEN -100 AND 100),
    onshore_wind_mean_ms double precision CHECK (onshore_wind_mean_ms BETWEEN -100 AND 100),
    vpd_mean_kpa double precision CHECK (vpd_mean_kpa BETWEEN 0 AND 15),
    hourly_coverage_count smallint NOT NULL CHECK (hourly_coverage_count BETWEEN 0 AND 24),
    quality_flag varchar(16) NOT NULL CHECK (quality_flag IN ('VALID', 'PARTIAL_HOURS', 'SUSPECT', 'INVALID')),
    available_at_utc timestamptz NOT NULL,
    retrieved_at_utc timestamptz NOT NULL,
    run_id uuid NOT NULL REFERENCES meteo_etl.etl_run (run_id),
    loaded_at_utc timestamptz NOT NULL DEFAULT now(),
    UNIQUE (station_code, source_code, obs_date),
    CHECK (temp_min_c <= temp_mean_c AND temp_mean_c <= temp_max_c),
    CHECK (msl_pressure_min_hpa <= msl_pressure_mean_hpa),
    CHECK (wind_speed_mean_ms <= wind_speed_max_ms),
    CHECK (available_at_utc <= retrieved_at_utc),
    CHECK ((quality_flag = 'VALID') <= (hourly_coverage_count = 24))
);
CREATE INDEX daily_observed_station_date_idx ON meteo_etl.daily_observed (station_code, obs_date DESC);
CREATE INDEX daily_observed_date_source_idx ON meteo_etl.daily_observed (obs_date DESC, source_code);
COMMENT ON TABLE meteo_etl.daily_observed IS
    'Khi tuong ngay theo gio Asia/Ho_Chi_Minh, tong hop tu so lieu gio. Mot dong cho moi tram x nguon x ngay; nap lai thi cap nhat (upsert).';
COMMENT ON COLUMN meteo_etl.daily_observed.available_at_utc IS
    'Thoi diem so lieu ngay nay co the dung lan dau (uoc tinh cho ERA5 = retrieved_at). Dung de chong ro ri du lieu.';

-- ---------------------------------------------------------------------------
-- 4. Anh chup du bao khi tuong theo ngay phat hanh (chi them, khong sua)
-- ---------------------------------------------------------------------------
CREATE TABLE meteo_etl.daily_forecast_snapshot (
    forecast_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    station_code varchar(64) NOT NULL REFERENCES meteo_etl.meteo_station (station_code),
    source_code varchar(32) NOT NULL CHECK (source_code IN ('OPENMETEO_FORECAST')),
    model_name varchar(48) NOT NULL DEFAULT 'best_match' CHECK (btrim(model_name) <> ''),
    issue_date date NOT NULL,
    target_date date NOT NULL,
    lead_days smallint GENERATED ALWAYS AS ((target_date - issue_date)::smallint) STORED,
    precip_sum_mm double precision CHECK (precip_sum_mm BETWEEN 0 AND 1000),
    temp_mean_c double precision CHECK (temp_mean_c BETWEEN -10 AND 55),
    temp_max_c double precision CHECK (temp_max_c BETWEEN -10 AND 60),
    temp_min_c double precision CHECK (temp_min_c BETWEEN -20 AND 55),
    rh_mean_pct double precision CHECK (rh_mean_pct BETWEEN 0 AND 100),
    et0_sum_mm double precision CHECK (et0_sum_mm BETWEEN 0 AND 30),
    shortwave_rad_mj_m2 double precision CHECK (shortwave_rad_mj_m2 BETWEEN 0 AND 45),
    msl_pressure_mean_hpa double precision CHECK (msl_pressure_mean_hpa BETWEEN 870 AND 1090),
    msl_pressure_min_hpa double precision CHECK (msl_pressure_min_hpa BETWEEN 870 AND 1090),
    wind_speed_mean_ms double precision CHECK (wind_speed_mean_ms BETWEEN 0 AND 100),
    wind_speed_max_ms double precision CHECK (wind_speed_max_ms BETWEEN 0 AND 100),
    wind_gust_max_ms double precision CHECK (wind_gust_max_ms BETWEEN 0 AND 120),
    wind_dir_dominant_deg double precision CHECK (wind_dir_dominant_deg >= 0 AND wind_dir_dominant_deg < 360),
    wind_u_mean_ms double precision CHECK (wind_u_mean_ms BETWEEN -100 AND 100),
    wind_v_mean_ms double precision CHECK (wind_v_mean_ms BETWEEN -100 AND 100),
    onshore_wind_mean_ms double precision CHECK (onshore_wind_mean_ms BETWEEN -100 AND 100),
    vpd_mean_kpa double precision CHECK (vpd_mean_kpa BETWEEN 0 AND 15),
    hourly_coverage_count smallint NOT NULL CHECK (hourly_coverage_count BETWEEN 0 AND 24),
    quality_flag varchar(16) NOT NULL CHECK (quality_flag IN ('VALID', 'PARTIAL_HOURS', 'SUSPECT', 'INVALID')),
    retrieved_at_utc timestamptz NOT NULL,
    run_id uuid NOT NULL REFERENCES meteo_etl.etl_run (run_id),
    loaded_at_utc timestamptz NOT NULL DEFAULT now(),
    UNIQUE (station_code, source_code, model_name, issue_date, target_date),
    CHECK (target_date >= issue_date AND target_date <= issue_date + 16),
    CHECK (temp_min_c <= temp_mean_c AND temp_mean_c <= temp_max_c),
    CHECK (msl_pressure_min_hpa <= msl_pressure_mean_hpa),
    CHECK (wind_speed_mean_ms <= wind_speed_max_ms),
    CHECK ((quality_flag = 'VALID') <= (hourly_coverage_count = 24))
);
CREATE INDEX forecast_station_issue_idx ON meteo_etl.daily_forecast_snapshot (station_code, issue_date DESC, lead_days);
CREATE INDEX forecast_station_target_idx ON meteo_etl.daily_forecast_snapshot (station_code, target_date DESC);
COMMENT ON TABLE meteo_etl.daily_forecast_snapshot IS
    'Ban du bao khi tuong co that tai ngay issue_date (gio VN). Giu ban dau tien trong ngay (ON CONFLICT DO NOTHING); khong UPDATE/DELETE.';

CREATE FUNCTION meteo_etl.block_forecast_snapshot_change()
RETURNS trigger LANGUAGE plpgsql
SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'meteo_etl.daily_forecast_snapshot chi cho phep INSERT (anh chup du bao khong duoc sua/xoa).';
END;
$$;
CREATE TRIGGER forecast_snapshot_append_only
BEFORE UPDATE OR DELETE ON meteo_etl.daily_forecast_snapshot
FOR EACH ROW EXECUTE FUNCTION meteo_etl.block_forecast_snapshot_change();
CREATE TRIGGER forecast_snapshot_no_truncate
BEFORE TRUNCATE ON meteo_etl.daily_forecast_snapshot
FOR EACH STATEMENT EXECUTE FUNCTION meteo_etl.block_forecast_snapshot_change();

-- ---------------------------------------------------------------------------
-- 5. Bang dac trung khi tuong cho hoc may (dung lai duoc tu bang 3 va 4)
-- ---------------------------------------------------------------------------
CREATE TABLE meteo_etl.daily_feature_mart (
    station_code varchar(64) NOT NULL REFERENCES meteo_etl.meteo_station (station_code),
    feature_mode varchar(24) NOT NULL CHECK (feature_mode IN ('OBSERVED_HISTORY', 'ASOF_FORECAST')),
    ref_date date NOT NULL,
    target_date date NOT NULL,
    lead_days smallint GENERATED ALWAYS AS ((target_date - ref_date)::smallint) STORED,
    observed_source_used varchar(32) NOT NULL
        CHECK (observed_source_used IN ('OPENMETEO_ERA5', 'OPENMETEO_FORECAST_PAST', 'NASA_POWER_DAILY')),
    -- Dac trung qua khu tinh den ref_date (khong dung so lieu sau ref_date)
    precip_sum_1d double precision CHECK (precip_sum_1d >= 0),
    precip_sum_3d double precision CHECK (precip_sum_3d >= 0),
    precip_sum_7d double precision CHECK (precip_sum_7d >= 0),
    precip_sum_14d double precision CHECK (precip_sum_14d >= 0),
    precip_sum_30d double precision CHECK (precip_sum_30d >= 0),
    dry_spell_days smallint CHECK (dry_spell_days >= 0),
    water_balance_1d double precision,
    water_balance_7d double precision,
    water_balance_14d double precision,
    onshore_wind_mean_3d double precision,
    onshore_wind_mean_7d double precision,
    wind_max_3d double precision CHECK (wind_max_3d >= 0),
    msl_anomaly_7d double precision,
    temp_max_7d_mean double precision,
    vpd_mean_7d double precision CHECK (vpd_mean_7d >= 0),
    -- Du bao tai target_date lay tu anh chup phat hanh ngay ref_date (chi khi ASOF_FORECAST)
    fc_precip_sum_mm double precision CHECK (fc_precip_sum_mm >= 0),
    fc_precip_sum_to_target_mm double precision CHECK (fc_precip_sum_to_target_mm >= 0),
    fc_temp_max_c double precision,
    fc_et0_sum_mm double precision CHECK (fc_et0_sum_mm >= 0),
    fc_wind_speed_max_ms double precision CHECK (fc_wind_speed_max_ms >= 0),
    fc_onshore_wind_mean_ms double precision,
    fc_msl_pressure_mean_hpa double precision,
    -- Mua vu tuan hoan theo target_date
    doy_sin double precision NOT NULL CHECK (doy_sin BETWEEN -1 AND 1),
    doy_cos double precision NOT NULL CHECK (doy_cos BETWEEN -1 AND 1),
    is_complete_14d boolean NOT NULL,
    computed_at_utc timestamptz NOT NULL DEFAULT now(),
    run_id uuid NOT NULL REFERENCES meteo_etl.etl_run (run_id),
    PRIMARY KEY (station_code, feature_mode, ref_date, target_date),
    CHECK (target_date >= ref_date AND target_date <= ref_date + 16),
    CHECK (feature_mode = 'ASOF_FORECAST' OR target_date = ref_date),
    CHECK (feature_mode = 'ASOF_FORECAST' OR (fc_precip_sum_mm IS NULL AND fc_precip_sum_to_target_mm IS NULL
        AND fc_temp_max_c IS NULL AND fc_et0_sum_mm IS NULL AND fc_wind_speed_max_ms IS NULL
        AND fc_onshore_wind_mean_ms IS NULL AND fc_msl_pressure_mean_hpa IS NULL))
);
CREATE INDEX feature_mart_target_idx ON meteo_etl.daily_feature_mart (station_code, target_date, lead_days);
COMMENT ON TABLE meteo_etl.daily_feature_mart IS
    'Dac trung khi tuong san cho hoc may. Tinh lai duoc hoan toan; join nhan EC theo (station_code, target_date).';

-- ---------------------------------------------------------------------------
-- 6. View tien ich
-- ---------------------------------------------------------------------------
CREATE VIEW meteo_etl.v_daily_observed_best AS
SELECT DISTINCT ON (o.station_code, o.obs_date) o.*
FROM meteo_etl.daily_observed o
WHERE o.quality_flag IN ('VALID', 'PARTIAL_HOURS')
ORDER BY o.station_code, o.obs_date,
         CASE o.source_code WHEN 'OPENMETEO_ERA5' THEN 1 WHEN 'NASA_POWER_DAILY' THEN 2 ELSE 3 END,
         CASE o.quality_flag WHEN 'VALID' THEN 1 ELSE 2 END;
COMMENT ON VIEW meteo_etl.v_daily_observed_best IS
    'Mot dong moi tram x ngay: uu tien ERA5 > NASA POWER > past_days cua API du bao; bo SUSPECT/INVALID.';

CREATE VIEW meteo_etl.v_etl_freshness AS
WITH today AS (SELECT (now() AT TIME ZONE 'Asia/Ho_Chi_Minh')::date AS d)
SELECT s.station_code,
       s.station_name,
       obs.latest_obs_date,
       obs.era5_latest_date,
       obs.days_last_30,
       30 - coalesce(obs.days_last_30, 0) AS missing_days_last_30,
       fc.latest_issue_date,
       (SELECT r.status FROM meteo_etl.etl_run r ORDER BY r.started_at_utc DESC LIMIT 1) AS last_run_status,
       (SELECT r.started_at_utc FROM meteo_etl.etl_run r ORDER BY r.started_at_utc DESC LIMIT 1) AS last_run_started_at_utc
FROM meteo_etl.meteo_station s
CROSS JOIN today
LEFT JOIN LATERAL (
    SELECT max(b.obs_date) AS latest_obs_date,
           max(b.obs_date) FILTER (WHERE b.source_code = 'OPENMETEO_ERA5') AS era5_latest_date,
           count(*) FILTER (WHERE b.obs_date > today.d - 30 AND b.obs_date <= today.d) AS days_last_30
    FROM meteo_etl.v_daily_observed_best b
    WHERE b.station_code = s.station_code
) obs ON true
LEFT JOIN LATERAL (
    SELECT max(f.issue_date) AS latest_issue_date
    FROM meteo_etl.daily_forecast_snapshot f
    WHERE f.station_code = s.station_code
) fc ON true
WHERE s.is_active;
COMMENT ON VIEW meteo_etl.v_etl_freshness IS 'Do moi du lieu khi tuong theo tram (ngay theo gio VN).';

-- ---------------------------------------------------------------------------
-- 7. Quyen
-- ---------------------------------------------------------------------------
DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'meteo_etl_writer') THEN
        CREATE ROLE meteo_etl_writer NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
    END IF;
END $$;
COMMENT ON ROLE meteo_etl_writer IS 'Nhom quyen ghi cho pipeline ETL khi tuong; chi trong schema meteo_etl.';

REVOKE ALL ON SCHEMA meteo_etl FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA meteo_etl FROM PUBLIC;

GRANT USAGE ON SCHEMA meteo_etl TO webgis_reader, meteo_etl_writer;
GRANT SELECT ON ALL TABLES IN SCHEMA meteo_etl TO webgis_reader;

GRANT SELECT ON ALL TABLES IN SCHEMA meteo_etl TO meteo_etl_writer;
GRANT INSERT, UPDATE ON meteo_etl.etl_run, meteo_etl.daily_observed TO meteo_etl_writer;
GRANT INSERT ON meteo_etl.daily_forecast_snapshot TO meteo_etl_writer;
GRANT INSERT, UPDATE, DELETE ON meteo_etl.daily_feature_mart TO meteo_etl_writer;
GRANT USAGE ON ALL SEQUENCES IN SCHEMA meteo_etl TO meteo_etl_writer;
