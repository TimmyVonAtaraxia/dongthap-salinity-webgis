"""Compare the legacy 2026-12-04 level DIRECT_DAILY_V2 bundle against the latest canonical residual bundle."""
from __future__ import annotations

import csv
import gzip
import json
import math
from collections import defaultdict
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

LEGACY_RUN = ROOT / 'outputs/integration_delivery_20261204/trained_daily/20261204T212733869716Z'
POINTER = ROOT / 'outputs/integration_delivery_20261204/latest_trained_daily.json'
OUT_DIR = ROOT / 'outputs/daily_research/canonical_20261210_evaluation'


def _eval_run(run_dir: Path) -> dict:
    settings = json.loads((run_dir / 'settings.json').read_text(encoding='utf-8'))
    manifest = json.loads((run_dir / 'manifest.json').read_text(encoding='utf-8'))
    summary = {
        'run_id': run_dir.name,
        'created_at': settings.get('created_at'),
        'warehouse_version': settings.get('warehouse_version') or 'STATION_RESEARCH_V2_20261204',
        'target_form': settings.get('target_form') or 'level (y)',
        'kinds': {},
    }
    for artifact in manifest['artifacts']:
        kind = artifact['kind']
        family = artifact['family']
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


def build_report() -> dict:
    pointer = json.loads(POINTER.read_text(encoding='utf-8'))
    new_run = ROOT / 'outputs/integration_delivery_20261204/trained_daily' / pointer['run_id']
    legacy = _eval_run(LEGACY_RUN)
    canonical = _eval_run(new_run)
    report = {'legacy_20261204': legacy, 'canonical_residual': canonical}
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    (OUT_DIR / 'comparison_summary.json').write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding='utf-8')

    lines = [
        '# So sánh hiệu năng DIRECT_DAILY_V2: Legacy Level (04/12) vs Canonical Residual (ec_unified_20261210)',
        '',
        f"- **Bản cũ (`legacy`):** `{legacy['run_id']}` · `{legacy['warehouse_version']}` · `{legacy['target_form']}`",
        f"- **Bản mới (`canonical`):** `{canonical['run_id']}` · `{canonical['warehouse_version']}` · `{canonical['target_form']}`",
        '',
        '## 1. Tập kiểm tra ghép cặp (NATURAL, `paired_test` theo station-macro MAE, đơn vị g/L)',
        '',
        '| Nhãn | Tầm | Bản cũ (n / trạm) | RF cũ | Persistence cũ | Bản mới (n / trạm) | RF mới (Residual) | MLP mới (Residual) | Persistence mới |',
        '|---|---|---|---:|---:|---|---:|---:|---:|',
    ]
    for kind in ('h07', 'peak2', 'morning'):
        for h in ('D+1', 'D+3', 'D+7'):
            old_rf = legacy['kinds'].get(kind, {}).get('RF', {}).get('NATURAL', {}).get(h, {}).get('paired')
            new_rf = canonical['kinds'].get(kind, {}).get('RF', {}).get('NATURAL', {}).get(h, {}).get('paired')
            new_mlp = canonical['kinds'].get(kind, {}).get('MLP', {}).get('NATURAL', {}).get(h, {}).get('paired')
            old_meta = f"{old_rf['n']} / {old_rf['stations']}" if old_rf else '—'
            old_rf_v = f"{old_rf['model_macro_MAE']:.3f}" if old_rf else '—'
            old_p_v = f"{old_rf['persistence_macro_MAE']:.3f}" if old_rf else '—'
            new_meta = f"{new_rf['n']} / {new_rf['stations']}" if new_rf else '—'
            new_rf_v = f"{new_rf['model_macro_MAE']:.3f}" if new_rf else '—'
            new_mlp_v = f"{new_mlp['model_macro_MAE']:.3f}" if new_mlp else '—'
            new_p_v = f"{new_rf['persistence_macro_MAE']:.3f}" if new_rf else '—'
            lines.append(f"| `{kind}` | `{h}` | {old_meta} | {old_rf_v} | {old_p_v} | {new_meta} | {new_rf_v} | {new_mlp_v} | {new_p_v} |")

    lines.extend([
        '',
        '## 2. Toàn bộ tập kiểm tra (NATURAL + MASKED_HISTORY, gồm ca thiếu lịch sử riêng)',
        '',
        '| Nhãn | Kịch bản | Tầm | RF cũ (MAE / Bỏ sót >=4) | RF mới (MAE / Bỏ sót >=4) | MLP mới (MAE / Bỏ sót >=4) |',
        '|---|---|---|---:|---:|---:|',
    ])
    for kind in ('h07', 'peak2', 'morning'):
        for scen in ('NATURAL', 'MASKED_HISTORY'):
            for h in ('D+1', 'D+3', 'D+7'):
                o_rf = legacy['kinds'].get(kind, {}).get('RF', {}).get(scen, {}).get(h)
                n_rf = canonical['kinds'].get(kind, {}).get('RF', {}).get(scen, {}).get(h)
                n_mlp = canonical['kinds'].get(kind, {}).get('MLP', {}).get(scen, {}).get(h)
                o_s = f"{o_rf['station_macro_MAE']:.3f} / {o_rf['missed_4']}" if o_rf else '—'
                n_rf_s = f"{n_rf['station_macro_MAE']:.3f} / {n_rf['missed_4']}" if n_rf else '—'
                n_mlp_s = f"{n_mlp['station_macro_MAE']:.3f} / {n_mlp['missed_4']}" if n_mlp else '—'
                lines.append(f"| `{kind}` | `{scen}` | `{h}` | {o_s} | {n_rf_s} | {n_mlp_s} |")

    (OUT_DIR / 'comparison_summary.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    return report


if __name__ == '__main__':
    res = build_report()
    print(json.dumps({
        'legacy_run': res['legacy_20261204']['run_id'],
        'new_run': res['canonical_residual']['run_id'],
        'out_dir': str(OUT_DIR),
    }, ensure_ascii=False))
