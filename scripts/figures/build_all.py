"""Build the thesis figure library: python scripts/figures/build_all.py [FIG-ID ...]

Writes outputs/thesis/figures/<group>/<ID>_a4.{png,pdf,svg}, a 16:9 PNG for DEFENSE figures, figure_catalog.csv, captions.json and FIGURE_INDEX.html.
The library is PRIVATE by default (nothing here is committed or published). Use the system Python.
"""
import csv
import importlib
import json
import sys
import traceback
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402

MODULES = ['fig_tide', 'fig_prop', 'fig_bathy', 'fig_area', 'fig_data', 'fig_forecast', 'fig_arch', 'fig_ui']
LICENCE = {
    'Hull': 'Hull CC BY-NC-SA 4.0: dùng trong báo cáo học thuật có ghi nguồn; chưa được phép đăng công khai hoặc thương mại khi chủ dự án chưa duyệt.',
    'GTSM': 'Copernicus C3S (CDS ghi CC-BY-4.0, tệp NetCDF ghi Copernicus Products License; chưa thống nhất): dùng học thuật có ghi nguồn; hỏi Copernicus trước khi công bố.',
    'FES': 'FES2022b (AVISO): kiểm tra điều khoản atlas trước khi phân phối lại; hình dẫn xuất dùng nội bộ và học thuật có ghi nguồn.',
    'MRC': 'MRC: một phần nguồn bị hạn chế phân phối lại; hình tổng hợp dùng trong báo cáo có ghi nguồn, chưa đăng công khai.',
    'PANGAEA': 'PANGAEA 909665: CC BY 4.0, ghi nguồn.', 'Zenodo': 'Zenodo: theo giấy phép từng bản ghi (CC BY 4.0), ghi nguồn.',
}


def publication_status(sources, kind):
    text = ' '.join(sources)
    notes = [v for k, v in LICENCE.items() if k.lower() in text.lower()]
    base = 'NỘI BỘ (Private Data by Default). Không commit, không đăng lên Internet khi chưa được chủ dự án duyệt.'
    if kind == 'screenshot':
        base += ' Ảnh chụp từ hệ thống đang chạy trên máy cục bộ với dữ liệu nghiên cứu riêng tư.'
    return base + (' ' + ' '.join(notes) if notes else '')


def main(only):
    common.style()
    for m in MODULES:
        try:
            importlib.import_module(m)
        except ModuleNotFoundError as exc:
            if exc.name == m:
                continue
            raise
    rows, captions, failed = [], {}, []
    for entry in common.REGISTRY:
        if only and entry['id'] not in only:
            continue
        fid, group = entry['id'], entry['group']
        try:
            fig = entry['fn']()
            defense = entry['fn'](slide=True) if 'DEFENSE' in entry['priority'] and entry.get('kind', 'plot') != 'screenshot' and 'slide' in entry['fn'].__code__.co_varnames[:entry['fn'].__code__.co_argcount] else None
            files = common.save(fid, group, fig, defense)
        except Exception:
            failed.append((fid, traceback.format_exc().splitlines()[-1]))
            print('FAILED', fid, failed[-1][1])
            continue
        kind = entry.get('kind', 'plot')
        rec = {'id': fid, 'group': group, 'title_vi': entry['title_vi'], 'title_en': entry['title_en'], 'priority': '|'.join(entry['priority']), 'chapter': entry['chapter'],
               'keywords': '|'.join(entry.get('keywords', [])), 'sources': ' ; '.join(entry['sources']), 'inputs': ' ; '.join(entry.get('inputs', [])),
               'script': f"scripts/figures/{entry['fn'].__module__}.py::{entry['fn'].__name__}", 'research_version': 'V2/V4/V5 không đổi; dữ liệu 02/12/2026',
               'publication_status': publication_status(entry['sources'], kind), 'png': files['png'], 'pdf': files['pdf'], 'svg': files['svg'], 'slide_png': files.get('slide', ''),
               'generated_at_utc': datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'), 'origin': entry.get('origin', 'NEW'), 'kind': kind}
        rows.append(rec)
        caption = f"{entry['title_vi']}. {entry['meaning']} {entry['findings']}"
        captions[fid] = {**{k: entry.get(k) for k in ('title_vi', 'title_en', 'method', 'meaning', 'findings', 'limits', 'chapter', 'refs', 'sources', 'priority', 'keywords')},
                         'caption_vi': caption, 'latex': latex(fid, files, entry), 'publication_status': rec['publication_status'], 'script': rec['script'], 'inputs': entry.get('inputs', [])}
        print('OK', fid)
    common.OUT.mkdir(parents=True, exist_ok=True)
    existing = []
    cat = common.OUT / 'figure_catalog.csv'
    if only and cat.is_file():
        with cat.open(encoding='utf-8-sig', newline='') as fh:
            existing = [r for r in csv.DictReader(fh) if r['id'] not in {x['id'] for x in rows}]
    cap_path = common.OUT / 'captions.json'
    old_caps = json.loads(cap_path.read_text(encoding='utf-8')) if only and cap_path.is_file() else {}
    all_rows = sorted(existing + rows, key=lambda r: r['id'])
    keys = list(rows[0].keys()) if rows else (list(existing[0].keys()) if existing else [])
    with cat.open('w', encoding='utf-8-sig', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=keys); w.writeheader(); w.writerows(all_rows)
    cap_path.write_text(json.dumps({**old_caps, **captions}, ensure_ascii=False, indent=1), encoding='utf-8')
    (common.OUT / '.gitignore').write_bytes(b'*\n')
    print(f'{len(rows)} built, {len(failed)} failed; catalog rows: {len(all_rows)}')
    for f in failed:
        print('  ', f)


def latex(fid, files, entry):
    stem = Path(files['pdf']).with_suffix('').as_posix()
    cap = entry['title_vi'].replace('%', '\\%')
    return (f"\\begin{{figure}}[htbp]\n  \\centering\n  \\includegraphics[width=\\textwidth]{{{stem}}}\n  \\caption{{{cap}. Nguồn: {'; '.join(entry['sources'])[:160]}.}}\n  \\label{{fig:{fid.lower()}}}\n\\end{{figure}}")


if __name__ == '__main__':
    main(set(sys.argv[1:]))
