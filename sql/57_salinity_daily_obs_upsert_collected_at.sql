-- Migration 57: Add collected_at timestamp and natural-key UNIQUE constraint on dss_reference.salinity_daily_obs for idempotent UPSERT.
-- Rollback: sql/57_salinity_daily_obs_upsert_collected_at_down.sql

DO $$
BEGIN
    IF current_database() <> 'dongthap_gis' THEN
        RAISE EXCEPTION 'Migration 57 chi chay tren dongthap_gis. Dang o: %', current_database();
    END IF;
    IF to_regclass('dss_reference.salinity_daily_obs') IS NULL THEN
        RAISE EXCEPTION 'Thieu bang dss_reference.salinity_daily_obs (sql/54_salinity_warehouse_rls_audit.sql).';
    END IF;
END $$;

ALTER TABLE dss_reference.salinity_daily_obs
    ADD COLUMN IF NOT EXISTS collected_at timestamptz NOT NULL DEFAULT now();

-- Deduplicate any historical duplicate rows before enforcing the natural-key constraint (keep highest obs_id).
DELETE FROM dss_reference.salinity_daily_obs a
USING dss_reference.salinity_daily_obs b
WHERE a.obs_id < b.obs_id
  AND a.station_id = b.station_id
  AND a.obs_date = b.obs_date
  AND a.statistic = b.statistic
  AND a.parameter = b.parameter
  AND a.observation_time_local IS NOT DISTINCT FROM b.observation_time_local
  AND a.source_dataset = b.source_dataset
  AND a.is_supplement = b.is_supplement
  AND a.is_live = b.is_live;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'salinity_daily_obs_natural_key'
          AND conrelid = 'dss_reference.salinity_daily_obs'::regclass
    ) THEN
        ALTER TABLE dss_reference.salinity_daily_obs
            ADD CONSTRAINT salinity_daily_obs_natural_key
            UNIQUE NULLS NOT DISTINCT (
                station_id, obs_date, statistic, parameter,
                observation_time_local, source_dataset, is_supplement, is_live
            );
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS salinity_daily_obs_collected_idx
    ON dss_reference.salinity_daily_obs (is_live, collected_at DESC);
