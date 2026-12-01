"""Check new MRC EC evidence; no model or registry updates."""
from pathlib import Path
import sys
import json
import hashlib

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from scripts.live.collect_live import read_rows,stamp,utcnow


def check_new_ec(store,output,retrieved_at):
    rows=[r for r in read_rows(store) if r['observation_date']>'2023-12-31'
          and r['station'] in ('MY_THO','MY_THUAN','TAN_CHAU')]
    counts={s:sum(r['station']==s for r in rows) for s in ('MY_THO','MY_THUAN','TAN_CHAU')}
    lines=['# EC MRC mới sau 2023-12-31','',f'Lần kiểm nguồn: {retrieved_at}.',
           f'Kho: `{store}`; SHA-256 `{hashlib.sha256(store.read_bytes()).hexdigest()}`.',
           '', '| Trạm | Số mẫu |','| --- | ---: |']
    lines += [f'| {s} | {n} |' for s,n in counts.items()]
    if not counts['MY_THO']:
        lines += ['',f'EC Mỹ Tho mới: chưa có trên cổng MRC tại {retrieved_at}, trong phản hồi các series đã kiểm. '
                  'Không suy rộng sang mọi kho MRC. Không tạo holdout rỗng, không chấm mô hình tháng. '
                  'Collector MRC tiếp tục kiểm mỗi chu kỳ. Registry tháng và mẫu 692 mS/m giữ nguyên.']
    else:
        lines += ['', 'Có mẫu mới: đóng băng danh sách trước khi đánh giá một lần; không tự huấn luyện/đổi registry.']
    for r in rows:
        lines.append(f"- {r['station']} {r['observation_date']}: {r['ec_mS_m']} mS/m; nguồn `{r['source_file']}`.")
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text('\n'.join(lines)+'\n',encoding='utf-8')
    return counts


def main():
    manifests=sorted((ROOT/'data/live/mrc').glob('*/manifest.json'))
    latest=json.loads(manifests[-1].read_text(encoding='utf-8')) if manifests else {}
    retrieved=latest.get('completed_at_utc','NOT_CHECKED')
    counts=check_new_ec(ROOT/'data/live/mrc_ec_new.csv',ROOT/'outputs/operations/prospective_202612/mytho_new_ec.md',retrieved)
    if counts['MY_THO']:
        raise RuntimeError('New EC found: freeze post-2023 holdout and evaluate once before reporting metrics')
    print(json.dumps(counts))


if __name__=='__main__': main()
