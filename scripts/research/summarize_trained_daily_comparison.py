"""Compare Legacy (2026-12-04 level), Canonical Residual (no meteo), and Candidate/Active Residual DIRECT_DAILY_V2 bundles."""
from __future__ import annotations

import argparse
import csv
import gzip
import json
import math
from collections import defaultdict
from pathlib import Path
import sys

import joblib

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

LEGACY_RUN = ROOT / 'outputs/integration_delivery_20261204/trained_daily/20261204T212733869716Z'
NO_METEO_RUN = ROOT / 'outputs/integration_delivery_20261204/trained_daily/20261211T061529304961Z'
POINTER = ROOT / 'outputs/integration_delivery_20261204/latest_trained_daily.json'
OUT_DIR = ROOT / 'outputs/daily_research/canonical_20261210_evaluation'


def _rf_meteo_importance(run_dir: Path, kind: str) -> dict | None:
    path = run_dir / f'evaluation_{kind}_RF.joblib'
    if not path.is_file():
        return None
    art = joblib.load(path)
    meteo_cols = set(art.get('meteo_features') or [])
    if not meteo_cols:
        return None
    cols = art.get('columns') or []
    models = art.get('models') or []
    if not models or not cols:
        return None
    imps = models[0].feature_importances_
    by_col = {col: float(imp) for col, imp in zip(cols, imps) if col in meteo_cols}
    total = sum(by_col.values())
    return {
        'total_share': round(total, 4),
        'by_feature': {k: round(v, 4) for k, v in sorted(by_col.items(), key=lambda kv: -kv[1])},
    }


def _eval_run(run_dir: Path) -> dict:
    settings = json.loads((run_dir / 'settings.json').read_text(encoding='utf-8'))
    manifest = json.loads((run_dir / 'manifest.json').read_text(encoding='utf-8'))
    summary = {
        'run_id': run_dir.name,
        'created_at': settings.get('created_at'),
        'warehouse_version': settings.get('warehouse_version') or 'STATION_RESEARCH_V2_20261204',
        'target_form': settings.get('target_form') or 'level (y)',
        'meteo_source': settings.get('meteo_source'),
        'meteo_features': settings.get('meteo_features') or [],
        'rf_meteo_importance': {},
        'kinds': {},
    }
    for artifact in manifest['artifacts']:
        kind = artifact['kind']
        family = artifact['family']
        if family == 'RF' and kind not in summary['rf_meteo_importance']:
            imp = _rf_meteo_importance(run_dir, kind)
            if imp is not None:
                summary['rf_meteo_importance'][kind] = imp
        path = run_dir / f'evaluation_{kind}_{family}.csv.gz'
        if not path.is_file():
            continue
        rows = list(csv.DictReader(gzip.decompress(path.read_bytes()).decode('utf-8').splitlines()))
        kind_entry = summary['kinds'].setdefault(kind, {})
        fam_entry = kind_entry.setdefault(family, {'NATURAL': {}, 'MASKED_HISTORY': {}})
        for scenario in ('NATURAL', 'MASKED_HISTORY'):
            for h in (1, 3, 7):
                by_station = defaultdict(lambda: [0, 0.0, 0.0, 0, 0, 0, 0.0, 0.0])
                # [n, abs_err_sum, sq_err_sum, missed_4, false_4, pers_n, pers_abs_sum, pers_sq_sum]
                for r in rows:
                    if r['scenario'] != scenario or int(r['h']) != h:
                        continue
                    y = float(r['y'])
                    pred = float(r['pred'])
                    if not (math.isfinite(y) and math.isfinite(pred)):
                        continue
                    st = by_station[r['station_id']]
                    st[0] += 1
                    st[1] += abs(pred - y)
                    st[2] += (pred - y) ** 2
                    if y >= 4.0 and pred < 4.0:
                        st[3] += 1
                    if y < 4.0 and pred >= 4.0:
                        st[4] += 1
                    if r.get('persistence'):
                        pers = float(r['persistence'])
                        if math.isfinite(pers):
                            st[5] += 1
                            st[6] += abs(pers - y)
                            st[7] += (pers - y) ** 2
                if not by_station:
                    continue
                paired = {k: v for k, v in by_station.items() if v[5] > 0}
                all_n = sum(v[0] for v in by_station.values())
                all_mae = sum(v[1] / v[0] for v in by_station.values()) / len(by_station)
                all_rmse = sum(math.sqrt(v[2] / v[0]) for v in by_station.values()) / len(by_station)
                entry = {
                    'n': all_n,
                    'stations': len(by_station),
                    'station_macro_MAE': round(all_mae, 4),
                    'station_macro_RMSE': round(all_rmse, 4),
                    'missed_4': sum(v[3] for v in by_station.values()),
                    'false_4': sum(v[4] for v in by_station.values()),
                }
                if paired:
                    # Paired comparison restricted strictly to rows with valid persistence
                    p_mae_model = []
                    p_mae_pers = []
                    p_n = 0
                    for sid in paired:
                        p_vals = [r for r in rows if r['scenario'] == scenario and int(r['h']) == h and r['station_id'] == sid and r.get('persistence') and math.isfinite(float(r['persistence']))]
                        if p_vals:
                            p_n += len(p_vals)
                            p_mae_model.append(sum(abs(float(r['pred']) - float(r['y'])) for r in p_vals) / len(p_vals))
                            p_mae_pers.append(sum(abs(float(r['persistence']) - float(r['y'])) for r in p_vals) / len(p_vals))
                    entry['paired'] = {
                        'n': p_n,
                        'stations': len(p_mae_model),
                        'model_macro_MAE': round(sum(p_mae_model) / len(p_mae_model), 4),
                        'persistence_macro_MAE': round(sum(p_mae_pers) / len(p_mae_pers), 4),
                    }
                fam_entry[scenario][f'D+{h}'] = entry
    return summary


def build_report(candidate_run_id: str | None = None, *, dry_run: bool = False) -> dict:
    pointer = json.loads(POINTER.read_text(encoding='utf-8'))
    target_id = candidate_run_id or pointer['run_id']
    new_run = ROOT / 'outputs/integration_delivery_20261204/trained_daily' / target_id
    legacy = _eval_run(LEGACY_RUN)
    no_meteo = _eval_run(NO_METEO_RUN)
    canonical = _eval_run(new_run)
    report = {
        'legacy_20261204': legacy,
        'canonical_residual_no_meteo': no_meteo,
        'canonical_residual': canonical,
    }

    lines = [
        '# So sánh hiệu năng DIRECT_DAILY_V2 (3 phương án): Legacy Level (04/12) vs Canonical Residual (không khí tượng) vs Canonical Residual (+ Open-Meteo Historical Forecast)',
        '',
        f"- **Bản cũ (`legacy`):** `{legacy['run_id']}` · `{legacy['warehouse_version']}` · `{legacy['target_form']}`",
        f"- **Bản không khí tượng (`no_meteo`):** `{no_meteo['run_id']}` · `{no_meteo['warehouse_version']}` · `{no_meteo['target_form']}`",
        f"- **Bản ứng viên / hiện hành (`candidate`):** `{canonical['run_id']}` · `{canonical['warehouse_version']}` · `{canonical['target_form']}` · meteo=`{canonical.get('meteo_source') or 'none'}`",
        '',
        '## 1. Tập kiểm tra ghép cặp (NATURAL, `paired_test` theo station-macro MAE, đơn vị g/L)',
        '',
        '| Nhãn | Tầm | Bản cũ (n / trạm) | RF cũ | Pers cũ | Bản canonical (n / trạm) | RF không KT | RF + Open-Meteo | MLP + Open-Meteo | Pers canonical |',
        '|---|---|---|---:|---:|---|---:|---:|---:|---:|',
    ]
    for kind in ('h07', 'peak2', 'morning'):
        for h in ('D+1', 'D+3', 'D+7'):
            old_rf = legacy['kinds'].get(kind, {}).get('RF', {}).get('NATURAL', {}).get(h, {}).get('paired')
            nm_rf = no_meteo['kinds'].get(kind, {}).get('RF', {}).get('NATURAL', {}).get(h, {}).get('paired')
            new_rf = canonical['kinds'].get(kind, {}).get('RF', {}).get('NATURAL', {}).get(h, {}).get('paired')
            new_mlp = canonical['kinds'].get(kind, {}).get('MLP', {}).get('NATURAL', {}).get(h, {}).get('paired')
            old_meta = f"{old_rf['n']} / {old_rf['stations']}" if old_rf else '—'
            old_rf_v = f"{old_rf['model_macro_MAE']:.3f}" if old_rf else '—'
            old_p_v = f"{old_rf['persistence_macro_MAE']:.3f}" if old_rf else '—'
            new_meta = f"{new_rf['n']} / {new_rf['stations']}" if new_rf else '—'
            nm_rf_v = f"{nm_rf['model_macro_MAE']:.3f}" if nm_rf else '—'
            new_rf_v = f"{new_rf['model_macro_MAE']:.3f}" if new_rf else '—'
            new_mlp_v = f"{new_mlp['model_macro_MAE']:.3f}" if new_mlp else '—'
            new_p_v = f"{new_rf['persistence_macro_MAE']:.3f}" if new_rf else '—'
            lines.append(f"| `{kind}` | `{h}` | {old_meta} | {old_rf_v} | {old_p_v} | {new_meta} | {nm_rf_v} | {new_rf_v} | {new_mlp_v} | {new_p_v} |")

    lines.extend([
        '',
        '## 2. Toàn bộ tập kiểm tra (NATURAL + MASKED_HISTORY, gồm ca thiếu lịch sử riêng)',
        '',
        '| Nhãn | Kịch bản | Tầm | RF cũ (MAE / Bỏ sót >=4) | RF không KT (MAE / Bỏ sót >=4) | RF + Open-Meteo (MAE / Bỏ sót >=4) | MLP + Open-Meteo (MAE / Bỏ sót >=4) |',
        '|---|---|---|---:|---:|---:|---:|',
    ])
    for kind in ('h07', 'peak2', 'morning'):
        for scen in ('NATURAL', 'MASKED_HISTORY'):
            for h in ('D+1', 'D+3', 'D+7'):
                o_rf = legacy['kinds'].get(kind, {}).get('RF', {}).get(scen, {}).get(h)
                nm_rf = no_meteo['kinds'].get(kind, {}).get('RF', {}).get(scen, {}).get(h)
                n_rf = canonical['kinds'].get(kind, {}).get('RF', {}).get(scen, {}).get(h)
                n_mlp = canonical['kinds'].get(kind, {}).get('MLP', {}).get(scen, {}).get(h)
                o_s = f"{o_rf['station_macro_MAE']:.3f} / {o_rf['missed_4']}" if o_rf else '—'
                nm_s = f"{nm_rf['station_macro_MAE']:.3f} / {nm_rf['missed_4']}" if nm_rf else '—'
                n_rf_s = f"{n_rf['station_macro_MAE']:.3f} / {n_rf['missed_4']}" if n_rf else '—'
                n_mlp_s = f"{n_mlp['station_macro_MAE']:.3f} / {n_mlp['missed_4']}" if n_mlp else '—'
                lines.append(f"| `{kind}` | `{scen}` | `{h}` | {o_s} | {nm_s} | {n_rf_s} | {n_mlp_s} |")

    if canonical.get('rf_meteo_importance'):
        lines.extend(['', '## 3. Tỷ trọng đóng góp (RF Feature Importance) của nhóm biến Open-Meteo', ''])
        for kind, imp in canonical['rf_meteo_importance'].items():
            top = ', '.join(f"`{k}`={v * 100:.2f}%" for k, v in imp['by_feature'].items())
            lines.append(f"- **`{kind}`** (tổng {imp['total_share'] * 100:.2f}%): {top}")

    md_text = '\n'.join(lines) + '\n'
    if not dry_run:
        OUT_DIR.mkdir(parents=True, exist_ok=True)
        (OUT_DIR / 'comparison_summary.json').write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')
        (OUT_DIR / 'comparison_summary.md').write_text(md_text, encoding='utf-8')
    report['_markdown'] = md_text
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--candidate', default=None, help='Run ID under trained_daily/ (defaults to latest_trained_daily.json)')
    parser.add_argument('--dry-run', action='store_true', help='Print comparison without writing files')
    cli = parser.parse_args()
    res = build_report(cli.candidate, dry_run=cli.dry_run)
    if cli.dry_run:
        print(res['_markdown'])
    else:
        print(json.dumps({
            'legacy_run': res['legacy_20261204']['run_id'],
            'no_meteo_run': res['canonical_residual_no_meteo']['run_id'],
            'new_run': res['canonical_residual']['run_id'],
            'out_dir': str(OUT_DIR),
        }, ensure_ascii=False))
