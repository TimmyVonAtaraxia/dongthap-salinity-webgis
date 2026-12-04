"""Assemble the PRIVATE derived-results store read by the hydrology explorer (owner decision 02/12/2026).

Copies already-computed result tables (no recomputation, no editing) from the private analysis folder into
data/raw/hydrology/hydro_explorer_results_20261202/, writes a manifest with sha256 and provenance, and keeps the
folder out of Git (local .gitignore of '*' plus .git/info/exclude is checked separately). Nothing is published.
Usage: python scripts/hydro/build_explorer_results_store.py
"""
import hashlib, json, shutil
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / 'outputs/data_acquisition_20261202_private'
V = SRC / 'validation_2016_2018'
DST = ROOT / 'data/raw/hydrology/hydro_explorer_results_20261202'
TABLES = {
    'published': ['harmonics_vs_hull_vungtau.csv', 'comparison_lag0_and_diagnostic.csv', 'amplitudes_range_by_source_year_window.csv',
                  'range_ratio_vs_upstream_discharge.csv', 'range_prediction_cross_year.csv', 'timestamp_sensitivity_lag_scan.csv',
                  'audit_discharge_range_variants.csv', 'audit_discharge_range_cross_year_variants.csv', 'audit_discharge_range_notes.json',
                  'audit_discharge_range_reproduction.csv', 'audit_discharge_range_reproduction_cross_year.csv'],
    'utc7': ['harmonics_vs_hull_vungtau.csv', 'comparison_lag0_and_diagnostic.csv', 'amplitudes_range_by_source_year_window.csv',
             'range_ratio_vs_upstream_discharge.csv', 'range_prediction_cross_year.csv', 'timestamp_sensitivity_lag_scan.csv'],
}
FOLDER = {'published': V / 'hull_clock_as_published', 'utc7': V / 'hull_clock_read_as_UTC_plus_7_hypothesis'}
COMMON = [(V / 'coverage_matrix_2016_2018_by_month.csv', 'coverage_matrix_2016_2018_by_month.csv'),
          (SRC / 'simultaneity_matrix_by_year.csv', 'simultaneity_matrix_by_year.csv'),
          (SRC / 'pairwise_overlap_years.csv', 'pairwise_overlap_years.csv')]


def sha(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for b in iter(lambda: f.read(1 << 20), b''):
            h.update(b)
    return h.hexdigest()


def main():
    DST.mkdir(parents=True, exist_ok=True)
    (DST / '.gitignore').write_bytes(b'*\n')
    files = []
    for variant, names in TABLES.items():
        out = DST / variant
        out.mkdir(exist_ok=True)
        for name in names:
            src = FOLDER[variant] / name
            if not src.is_file():
                raise SystemExit(f'missing result table: {src}')
            shutil.copyfile(src, out / name)
            files.append(f'{variant}/{name}')
    for src, name in COMMON:
        if not src.is_file():
            raise SystemExit(f'missing result table: {src}')
        shutil.copyfile(src, DST / name)
        files.append(name)
    manifest = {
        'schema_version': 1, 'source_id': 'hydro_explorer_results_20261202',
        'access': 'PRIVATE (Master Working Policy V2.1): derived from Hull (CC BY-NC-SA 4.0), Copernicus GTSM, FES2022b, MRC; never commit, push or embed',
        'built_at_utc': datetime.now(timezone.utc).isoformat(),
        'origin': 'outputs/data_acquisition_20261202_private (results of validation_2016_2018.py, audit_discharge_range.py, coverage and simultaneity scripts); copied unchanged',
        'variants': {'published': 'Hull clock exactly as published (naive local time, zone not stated)',
                     'utc7': 'HYPOTHESIS: Hull naive clock read as UTC+7; two independent lines of evidence, not documented by the source'},
        'files': [{'file': f, 'bytes': (DST / f).stat().st_size, 'sha256': sha(DST / f)} for f in sorted(files)],
    }
    (DST / 'manifest.json').write_bytes(json.dumps(manifest, ensure_ascii=False, indent=1).encode('utf-8'))
    print(len(files), 'tables;', round(sum(f['bytes'] for f in manifest['files']) / 1e3), 'kB')


if __name__ == '__main__':
    main()
