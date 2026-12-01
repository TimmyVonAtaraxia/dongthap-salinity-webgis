-- Down migration 49 (acceptance database only): drop the views added by 49_daily_anchor_v4_acc.sql.
DO $$ BEGIN
    IF current_database() <> 'dongthap_gis_acc' THEN
        RAISE EXCEPTION 'Down migration 49 is only for dongthap_gis_acc; connected to %', current_database();
    END IF;
END $$;

DROP VIEW IF EXISTS dss_reference.v_acceptance_source_versions;
DROP VIEW IF EXISTS dss_reference.v_daily_peak_label_sources_v4;
DROP VIEW IF EXISTS dss_reference.v_daily_anchor_v4;
DROP VIEW IF EXISTS dss_reference.v_daily_anchor_location_v4;
