-- Rollback Migration 57
DO $$
BEGIN
    IF current_database() <> 'dongthap_gis' THEN
        RAISE EXCEPTION 'Migration 57 rollback chi chay tren dongthap_gis. Dang o: %', current_database();
    END IF;
END $$;

DROP INDEX IF EXISTS dss_reference.salinity_daily_obs_collected_idx;
ALTER TABLE dss_reference.salinity_daily_obs
    DROP CONSTRAINT IF EXISTS salinity_daily_obs_natural_key;
ALTER TABLE dss_reference.salinity_daily_obs
    DROP COLUMN IF EXISTS collected_at;
