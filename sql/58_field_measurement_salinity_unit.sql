-- Allow direct salinity measurements in g/L alongside EC units on dss_reference.field_measurement.
DO $$
DECLARE
    constraint_name text;
BEGIN
    IF current_database() <> 'dongthap_gis' THEN
        RAISE EXCEPTION 'Wrong database for field measurement salinity unit migration: %', current_database();
    END IF;

    FOR constraint_name IN
        SELECT c.conname
        FROM pg_constraint c
        JOIN pg_class t ON t.oid = c.conrelid
        JOIN pg_namespace n ON n.oid = t.relnamespace
        WHERE n.nspname = 'dss_reference'
          AND t.relname = 'field_measurement'
          AND c.contype = 'c'
          AND pg_get_constraintdef(c.oid) LIKE '%unit_original%'
    LOOP
        EXECUTE format('ALTER TABLE dss_reference.field_measurement DROP CONSTRAINT %I', constraint_name);
    END LOOP;

    ALTER TABLE dss_reference.field_measurement
        ADD CONSTRAINT field_measurement_unit_original_check
        CHECK (unit_original IN ('g/L','µS/cm','dS/m','mS/cm','mS/m'));
END $$;
