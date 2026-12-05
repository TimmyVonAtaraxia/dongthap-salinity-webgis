"""WP2 (lượt mới): bảng các nhóm trạm có xung đột tọa độ thật (>1 km giữa ít nhất hai nguồn), cần owner
duyệt riêng. Không tự chọn tọa độ đúng; chỉ liệt kê bằng chứng, khoảng cách và ảnh hưởng tới số neo.
Đọc station_reconciliation_matrix.csv (đã có), không ghi gì vào station_location_v5 (tài sản khóa).
"""
import csv
import math
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'outputs/data_acquisition_20261203/round5'


def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def main():
    rows = list(csv.DictReader((OUT / 'station_reconciliation_matrix.csv').open(encoding='utf-8-sig')))
    groups = defaultdict(list)
    for r in rows:
        groups[r['canonical_group']].append(r)

    decisions = []
    for g, members in groups.items():
        pts = [(m['source'], m['name_as_in_source'], float(m['lat']), float(m['lon']), m['river_branch_as_in_source'], m['evidence'])
               for m in members if m['lat'] and m['lon']]
        if len(pts) < 2:
            continue
        max_d = 0.0
        pair = None
        for i in range(len(pts)):
            for j in range(i + 1, len(pts)):
                d = haversine_km(pts[i][2], pts[i][3], pts[j][2], pts[j][3])
                if d > max_d:
                    max_d, pair = d, (pts[i], pts[j])
        if max_d <= 1.0:
            continue
        rivers = sorted({p[4] for p in pts if p[4]})
        decisions.append({
            'canonical_group': g, 'n_sources_with_coord': len(pts), 'max_pairwise_distance_km': round(max_d, 3),
            'river_branch_conflict': 'YES' if len(rivers) > 1 else ('UNKNOWN' if not rivers else 'NO'),
            'river_branches_seen': '; '.join(rivers), 'source_a': pair[0][0], 'coord_a': '%.6f,%.6f' % (pair[0][2], pair[0][3]),
            'source_b': pair[1][0], 'coord_b': '%.6f,%.6f' % (pair[1][2], pair[1][3]),
            'all_candidate_coords': ' | '.join('%s(%s): %.6f,%.6f' % (p[0], p[1], p[2], p[3]) for p in pts),
            'evidence_a': pair[0][5], 'evidence_b': pair[1][5],
            'decision_needed': 'Owner chọn tọa độ dùng làm neo (nếu có), hoặc giữ UNRESOLVED',
            'owner_decision': '', 'owner_decision_date': '',
        })
    decisions.sort(key=lambda d: -d['max_pairwise_distance_km'])
    cols = list(decisions[0].keys()) if decisions else []
    with (OUT / 'station_owner_decisions.csv').open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(decisions)
    print('nhóm cần owner duyệt (xung đột tọa độ > 1 km):', len(decisions))
    for d in decisions[:20]:
        print('  %-20s %7.2f km  river_conflict=%s  (%s vs %s)' % (d['canonical_group'], d['max_pairwise_distance_km'], d['river_branch_conflict'], d['source_a'], d['source_b']))


if __name__ == '__main__':
    main()
