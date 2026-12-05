"""Add the three data-acquisition figures (2026-12-03 round) to the thesis figure library. Idempotent; run after build_all.py. Sources: outputs/data_acquisition_20261203/."""
import csv, json, shutil, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path
ROOT = Path(__file__).resolve().parents[2]; FIG = ROOT / 'outputs/thesis/figures'; SRC = ROOT / 'outputs/data_acquisition_20261203'; G = '12_data_acquisition'
NEW = [('FIG-ACQ-001', 'fig_anchors_per_day_before_after.png', 'Số neo đồng thời theo ngày 2024–2026, trước và sau đợt thu thập', 'Simultaneous anchors per day 2024-2026, before and after acquisition',
        'Số trạm có số đo trong cùng một ngày hoặc đợt, theo kiểu quan trắc, 2024–2026; hai đợt mới (bản tin Vĩnh Long 30/04/2026 cực đại kỳ, bản tin Nam Măng Thít 01/04/2026) được đánh dấu riêng.', 'Mỗi chấm là một ngày hoặc đợt của một kiểu quan trắc; các kiểu không cộng gộp.', 'Hình của đợt đầu (chỉ hai bản tin); xem FIG-ACQ-004 và 005 cho kết quả sau khi tìm được chuỗi bản tin.'),
       ('FIG-ACQ-002', 'fig_new_anchors_by_branch.png', 'Neo mới theo nhánh sông từ bản tin Vĩnh Long 30/04/2026', 'New anchors by river branch from the Vinh Long bulletin of 30/04/2026',
        'Vị trí 41 neo có giá trị (2 nghỉ đo) trên Cửa Đại, Ba Lai, Hàm Luông, sông Tiền, Cổ Chiên, Long Toàn và sông Hậu theo khoảng cách từ cửa sông ghi trong bản tin; cỡ chấm là độ mặn cực đại kỳ 23–30/04.', 'Cực đại kỳ, không phải số đo từng ngày; ngày xuất hiện cực đại khác nhau giữa các trạm.', 'Bản tin không có tọa độ; chưa đặt lên tuyến sông của hệ thống.'),
       ('FIG-ACQ-003', 'fig_branch_coverage_heatmap.png', 'Số neo trong một đợt theo nhánh sông, trước và sau', 'Anchors per event by river branch, before and after',
        'Số neo có giá trị trong một đợt theo nhánh sông: trước (kỳ 10 ngày NCHMF) và sau khi thêm bản tin Vĩnh Long 30/04/2026.', 'So sánh số neo trong cùng một kiểu quan trắc (cực đại kỳ).', 'Gán trạm cũ vào nhánh dựa trên tên trạm; Măng Thít chỉ có hai trạm sông, tọa độ gần đúng.')]
NEW += [('FIG-ACQ-004', 'fig_heatmap_branch_period.png', 'Số neo ứng viên theo nhánh sông và kỳ bản tin', 'Candidate anchors by branch and bulletin period',
         'Số trạm có cực đại kỳ trong mỗi bản tin (Bến Tre 2017, 2024; Vĩnh Long 2026) theo nhánh sông.', 'Neo ứng viên, không phải neo hợp lệ: chưa trạm nào xác minh tọa độ.', 'Chuỗi bản tin còn thiếu kỳ; cực đại kỳ không phải số đo từng ngày.'),
        ('FIG-ACQ-005', 'fig_before_after_branch.png', 'Số kỳ có từ 3 trạm trở lên theo nhánh, trước và sau thu thập', 'Periods with at least three stations per branch, before and after',
         'So sánh số kỳ cực đại có từ ba trạm trở lên trên mỗi nhánh trước và sau đợt thu thập.', 'Cùng một kiểu quan trắc (cực đại kỳ).', 'Gán trạm cũ vào nhánh theo tên; neo mới là ứng viên.')]
now = datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
rows = list(csv.DictReader((FIG / 'figure_catalog.csv').open(encoding='utf-8-sig', newline=''))); fields = list(rows[0]); caps = json.loads((FIG / 'captions.json').read_text(encoding='utf-8'))
rows = [r for r in rows if not r['id'].startswith('FIG-ACQ-')]
(FIG / G).mkdir(exist_ok=True)
for fid, f, tvi, ten, cap, meaning, limits in NEW:
    shutil.copyfile(SRC / f, FIG / G / f'{fid}.png')
    rows.append({'id': fid, 'group': G, 'title_vi': tvi, 'title_en': ten, 'priority': 'CORE_THESIS', 'chapter': 'Chương về dữ liệu', 'keywords': 'neo|độ mặn|thu thập dữ liệu', 'sources': 'Bản tin Vĩnh Long 30/04/2026; bản tin Nam Măng Thít tuần 03/2026; ec_unified_20261129',
                 'inputs': 'data/staging/vilo_xman_20261203 ; data/staging/nammangthit_20261203', 'script': 'scripts/data_acquisition/anchor_density_report.py', 'research_version': 'V2/V4/V5 không đổi', 'publication_status': 'NỘI BỘ (Private Data by Default).',
                 'png': f'{G}/{fid}.png', 'pdf': '', 'svg': '', 'slide_png': f'{G}/{fid}.png', 'generated_at_utc': now, 'origin': 'NEW_PLOT', 'kind': 'plot'})
    caps[fid] = {'caption_vi': cap, 'method': 'Đếm trạm theo ngày/đợt trong ec_unified và các bảng đã trích xuất; không nội suy thời gian.', 'meaning': meaning, 'findings': '', 'limits': limits, 'refs': [], 'latex': ''}
with (FIG / 'figure_catalog.csv').open('w', encoding='utf-8-sig', newline='') as fh:
    w = csv.DictWriter(fh, fieldnames=fields); w.writeheader(); w.writerows(rows)
(FIG / 'captions.json').write_text(json.dumps(caps, ensure_ascii=False, indent=1), encoding='utf-8')
subprocess.run([sys.executable, str(ROOT / 'scripts/figures/make_index.py')], check=True)
