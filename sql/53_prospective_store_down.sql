-- Rollback migration 53 (schema prospective).
-- Tu choi neu da co du lieu, tru khi phien dat: SET prospective.force_drop_data = 'on' (co chu dich).
-- Ban goc CSV/JSONL khong bi anh huong: co the dong bo lai bat cu luc nao.
DO $$
BEGIN
    IF current_database() <> 'dongthap_gis' THEN
        RAISE EXCEPTION 'Rollback 53 chi chay tren dongthap_gis. Dang o: %', current_database();
    END IF;
    IF to_regnamespace('prospective') IS NULL THEN
        RAISE EXCEPTION 'Schema prospective khong ton tai; khong co gi de rollback.';
    END IF;
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'prospective_loader') THEN
        RAISE EXCEPTION 'Xoa role prospective_loader truoc (DROP ROLE prospective_loader).';
    END IF;
    IF coalesce(current_setting('prospective.force_drop_data', true), '') <> 'on'
       AND EXISTS (SELECT 1 FROM prospective.sync_run) THEN
        RAISE EXCEPTION 'prospective da co du lieu; SET prospective.force_drop_data = on neu that su muon xoa.';
    END IF;
END $$;

DROP SCHEMA prospective CASCADE;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'prospective_writer') THEN
        REVOKE ALL PRIVILEGES ON DATABASE dongthap_gis FROM prospective_writer;
        DROP ROLE prospective_writer;
    END IF;
END $$;
