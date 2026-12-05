-- Rollback migration 51. Chay qua: python scripts/db/rollback_meteo_daily_etl.py --apply
-- Mac dinh tu choi neu schema da co du lieu khi tuong (tranh mat du lieu thu thap).
-- Muon xoa ca du lieu: chay script voi --force-drop-data (co chu dich).
DO $$
BEGIN
    IF current_database() <> 'dongthap_gis' THEN
        RAISE EXCEPTION 'Rollback 51 chi chay tren dongthap_gis. Dang o: %', current_database();
    END IF;
    IF to_regnamespace('meteo_etl') IS NULL THEN
        RAISE EXCEPTION 'Schema meteo_etl khong ton tai; khong co gi de rollback.';
    END IF;
    IF coalesce(current_setting('meteo_etl.force_drop_data', true), '') <> 'on' AND (
           EXISTS (SELECT 1 FROM meteo_etl.daily_observed)
        OR EXISTS (SELECT 1 FROM meteo_etl.daily_forecast_snapshot)
        OR EXISTS (SELECT 1 FROM meteo_etl.daily_feature_mart)
        OR EXISTS (SELECT 1 FROM meteo_etl.etl_run)
    ) THEN
        RAISE EXCEPTION 'meteo_etl da co du lieu; dung --force-drop-data neu that su muon xoa.';
    END IF;
END $$;

DROP SCHEMA meteo_etl CASCADE;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'meteo_etl_writer') THEN
        REVOKE ALL PRIVILEGES ON DATABASE dongthap_gis FROM meteo_etl_writer;
        DROP ROLE meteo_etl_writer;
    END IF;
END $$;
