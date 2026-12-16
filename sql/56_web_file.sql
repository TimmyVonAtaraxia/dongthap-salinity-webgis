-- Web data files served from PostgreSQL. The web server copies this table into a private cache and reads only that
-- copy; the repository's data/ and outputs/ folders are the loading source (scripts/db/sync_web_data.py), not the web's.
CREATE TABLE IF NOT EXISTS dss_reference.web_file (
    path text PRIMARY KEY,
    sha256 text NOT NULL,
    size_bytes bigint NOT NULL,
    content bytea NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);
REVOKE ALL ON TABLE dss_reference.web_file FROM PUBLIC, webgis_writer;
GRANT SELECT ON TABLE dss_reference.web_file TO webgis_reader;
