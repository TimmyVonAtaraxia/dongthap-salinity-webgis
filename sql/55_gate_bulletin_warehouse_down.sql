-- Rollback of 55_gate_bulletin_warehouse.sql. The file store data/derived/tiengiang_gate_bulletin_v1 is kept.
DROP TABLE IF EXISTS dss_reference.gate_bulletin_operation;
DROP TABLE IF EXISTS dss_reference.gate_bulletin_reading;
DROP TABLE IF EXISTS dss_reference.gate_bulletin_point;
DELETE FROM dss_reference.schema_migrations WHERE version = '55_gate_bulletin_warehouse';
