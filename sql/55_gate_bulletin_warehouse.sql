-- Field-side gate bulletin store (Tiền Giang irrigation bulletin, sections III/IV and gate operations) in dss_reference.
-- Field-side water level and salinity at a gate / 200 m inside it; never river salinity, never merged into salinity_daily_obs.
-- Same access model as 54: RLS by rights_class and webgis.access_scope; webgis_reader SELECT only; loaded by the owner sync.

CREATE TABLE IF NOT EXISTS dss_reference.gate_bulletin_point (
    point_key varchar(120) PRIMARY KEY,
    point_name varchar(160) NOT NULL,
    section varchar(8) NOT NULL CHECK (section IN ('EAST', 'WEST')),
    project varchar(160),
    match_status varchar(16) NOT NULL CHECK (match_status IN ('MATCHED', 'AMBIGUOUS', 'NO_MATCH')),
    gate_ids text[] NOT NULL DEFAULT '{}',
    first_date date,
    last_date date,
    readings integer NOT NULL DEFAULT 0,
    salinity_readings integer NOT NULL DEFAULT 0,
    rights_class varchar(16) NOT NULL CHECK (rights_class IN ('PUBLIC', 'INTERNAL'))
);
CREATE INDEX IF NOT EXISTS gate_bulletin_point_gate_idx ON dss_reference.gate_bulletin_point USING gin (gate_ids);

CREATE TABLE IF NOT EXISTS dss_reference.gate_bulletin_reading (
    reading_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    report_id bigint NOT NULL,
    observed_date date NOT NULL,
    section varchar(8) NOT NULL CHECK (section IN ('EAST', 'WEST')),
    project varchar(160),
    point_name varchar(160) NOT NULL,
    point_key varchar(120) NOT NULL,
    water_level_m double precision,
    gate_status varchar(16) CHECK (gate_status IN ('TAKING_WATER', 'DRAINING', 'FREE_FLOW', 'CLOSED')),
    level_text varchar(40),
    range_min_m double precision,
    range_max_m double precision,
    change_m double precision,
    change_text varchar(60),
    salinity_gate_g_l double precision CHECK (salinity_gate_g_l IS NULL OR salinity_gate_g_l >= 0),
    salinity_200m_g_l double precision CHECK (salinity_200m_g_l IS NULL OR salinity_200m_g_l >= 0),
    salinity_columns smallint NOT NULL CHECK (salinity_columns IN (0, 1, 2)),
    rain_mm double precision CHECK (rain_mm IS NULL OR rain_mm >= 0),
    source_url text NOT NULL,
    source_file text NOT NULL,
    rights_class varchar(16) NOT NULL CHECK (rights_class IN ('PUBLIC', 'INTERNAL')),
    UNIQUE (observed_date, section, point_key)
);
CREATE INDEX IF NOT EXISTS gate_bulletin_reading_point_idx
    ON dss_reference.gate_bulletin_reading (point_key, observed_date DESC);

CREATE TABLE IF NOT EXISTS dss_reference.gate_bulletin_operation (
    operation_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    report_id bigint NOT NULL,
    operation_date date NOT NULL,
    area varchar(200),
    gate_name varchar(160) NOT NULL,
    point_key varchar(120) NOT NULL,
    action varchar(16) NOT NULL CHECK (action IN ('TAKING_WATER', 'DRAINING', 'FREE_FLOW', 'CLOSED')),
    planned boolean NOT NULL,
    sentence text NOT NULL,
    source_url text NOT NULL,
    rights_class varchar(16) NOT NULL CHECK (rights_class IN ('PUBLIC', 'INTERNAL')),
    UNIQUE (operation_date, point_key, action, planned)
);
CREATE INDEX IF NOT EXISTS gate_bulletin_operation_point_idx
    ON dss_reference.gate_bulletin_operation (point_key, operation_date DESC);

ALTER TABLE dss_reference.gate_bulletin_point ENABLE ROW LEVEL SECURITY;
ALTER TABLE dss_reference.gate_bulletin_point FORCE ROW LEVEL SECURITY;
ALTER TABLE dss_reference.gate_bulletin_reading ENABLE ROW LEVEL SECURITY;
ALTER TABLE dss_reference.gate_bulletin_reading FORCE ROW LEVEL SECURITY;
ALTER TABLE dss_reference.gate_bulletin_operation ENABLE ROW LEVEL SECURITY;
ALTER TABLE dss_reference.gate_bulletin_operation FORCE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS gate_bulletin_point_scope_select ON dss_reference.gate_bulletin_point;
CREATE POLICY gate_bulletin_point_scope_select ON dss_reference.gate_bulletin_point
    FOR SELECT TO webgis_reader
    USING (rights_class = 'PUBLIC' OR current_setting('webgis.access_scope', true) = 'INTERNAL');
DROP POLICY IF EXISTS gate_bulletin_reading_scope_select ON dss_reference.gate_bulletin_reading;
CREATE POLICY gate_bulletin_reading_scope_select ON dss_reference.gate_bulletin_reading
    FOR SELECT TO webgis_reader
    USING (rights_class = 'PUBLIC' OR current_setting('webgis.access_scope', true) = 'INTERNAL');
DROP POLICY IF EXISTS gate_bulletin_operation_scope_select ON dss_reference.gate_bulletin_operation;
CREATE POLICY gate_bulletin_operation_scope_select ON dss_reference.gate_bulletin_operation
    FOR SELECT TO webgis_reader
    USING (rights_class = 'PUBLIC' OR current_setting('webgis.access_scope', true) = 'INTERNAL');

REVOKE ALL ON TABLE dss_reference.gate_bulletin_point FROM PUBLIC, webgis_writer;
REVOKE ALL ON TABLE dss_reference.gate_bulletin_reading FROM PUBLIC, webgis_writer;
REVOKE ALL ON TABLE dss_reference.gate_bulletin_operation FROM PUBLIC, webgis_writer;
GRANT SELECT ON TABLE
    dss_reference.gate_bulletin_point,
    dss_reference.gate_bulletin_reading,
    dss_reference.gate_bulletin_operation
    TO webgis_reader;
