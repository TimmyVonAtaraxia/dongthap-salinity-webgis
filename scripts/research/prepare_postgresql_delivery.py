"""Offline loader preparation. No DSN, no connection, no SQL execution.

Produces a deterministic load plan, checksums, row accounting and duplicate-key audit.
Actual DML must follow the owner-approved physical-schema audit; this script cannot apply it.
"""
import csv
import gzip
import hashlib
import json
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'outputs/integration_delivery_20261204/postgresql'
SNAPSHOT = ROOT / 'data/derived/station_research_v2_20261204'


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((SNAPSHOT / 'manifest.json').read_text(encoding='utf-8'))
    for name, expected in manifest['files'].items():
        if sha(SNAPSHOT / name) != expected:
            raise ValueError(f'Snapshot checksum mismatch: {name}')
    catalog = json.loads((SNAPSHOT / 'catalog.json').read_text(encoding='utf-8'))
    with gzip.open(SNAPSHOT / 'observations.csv.gz', 'rt', encoding='utf-8', newline='') as f:
        observations = list(csv.DictReader(f))
    key_columns = ['unit', 'source_dataset', 'source_station_id', 'day', 'observation_time_local', 'statistic', 'parameter', 'depth_m']
    keys = Counter(tuple(r[c] for c in key_columns) for r in observations)
    duplicate_groups = [{'key': dict(zip(key_columns, k)), 'rows': n} for k, n in keys.items() if n > 1]
    sources = Counter(r['source_dataset'] for r in observations)
    drivers = json.loads((SNAPSHOT / 'series.json').read_text(encoding='utf-8'))
    mapping = [
        dict(asset='catalogue', rows=len(catalog['stations']), target='dss_reference.station + station_alias',
             action='Resolve text station_id to existing canonical key; do not use it as bigint PK.'),
        dict(asset='coordinates', rows=sum(bool(s['location']) for s in catalog['stations']), target='dss_reference.station_location',
             action='New research version with original quality; preserve station_location_v5.'),
        dict(asset='observations_snapshot', rows=len(observations), target='dss_reference.station_observation + dataset_version + observation_source',
             action='Require original source_file/source_row provenance; snapshot natural keys are audit keys, not database insert keys.'),
        dict(asset='surveys', rows=len(json.loads((SNAPSHOT / 'surveys.json').read_text(encoding='utf-8'))), target='station + station_observation',
             action='Survey points keep survey identity, date and depth; do not call all points permanent stations.'),
        dict(asset='driver_series', rows=len(drivers), target='candidate: dss_reference.driver_series + driver_value',
             action='First verify physical schema has no compatible series/value tables. available_at and licence required.'),
        dict(asset='river_network', rows=None, target='river_network_version + river_segment + river_route + station_river_association',
             action='Reuse GRIT network version; separate provisional route decision from hydraulic confirmation.'),
        dict(asset='research_models_and_validation', rows=None, target='dataset_version.manifest (artifact files stay external)',
             action='Store checksum, version and URI; no duplicate validation database.'),
        dict(asset='research_daily_issues', rows=None, target='decision pending physical-schema audit',
             action='Current forecast_slot has fixed monthly station/schedule checks and immutable triggers. Do not alter this ledger blindly.'),
    ]
    plan = dict(status='OFFLINE_DRY_RUN_ONLY', database_connected=False, database_writes=0,
        protected_qa_rows=34528, qa_recounted=False, snapshot_manifest_sha256=sha(SNAPSHOT / 'manifest.json'),
        source_row_counts=dict(sorted(sources.items())), natural_key_columns=key_columns,
        observation_rows=len(observations), unique_audit_keys=len(keys), duplicate_groups=duplicate_groups,
        mapping=mapping, driver_series=[{k: s.get(k) for k in ['id','source','licence','file','rows','first','last','rights_class']} for s in drivers],
        required_before_apply=['Owner-approved connection and physical schema capture', 'Canonical station/alias crosswalk reviewed',
            'Original source_file/source_row provenance reconciled', 'Publication and available_at metadata mapped',
            'Backup restored in disposable database and loader rerun inserts zero rows', 'Specific migration/DML approval'])
    encoded = json.dumps(plan, ensure_ascii=False, sort_keys=True, indent=2).encode('utf-8')
    path = OUT / 'load_plan.json'
    before = path.read_bytes() if path.exists() else None
    path.write_bytes(encoded)
    (OUT / 'dry_run_verification.json').write_text(json.dumps(dict(plan_sha256=hashlib.sha256(encoded).hexdigest(),
        identical_to_previous_plan=before == encoded if before is not None else None,
        database_idempotency_tested=False, database_duplicate_check_tested=False,
        note='Identical offline plans are not evidence of database-loader idempotency.'), indent=2), encoding='utf-8')
    print(json.dumps(dict(observations=len(observations), duplicate_groups=len(duplicate_groups), database_writes=0)))


if __name__ == '__main__':
    main()
