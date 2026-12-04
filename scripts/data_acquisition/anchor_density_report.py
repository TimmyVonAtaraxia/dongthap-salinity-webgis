"""BEFORE/AFTER anchor density of the 2026-12-03 acquisition round. Reads only existing files; writes tables and figures to outputs/data_acquisition_20261203/.

BEFORE = data/derived/ec_unified_20261129/ec_unified.csv (13,769 normalised rows). AFTER adds only what was really extracted and staged:
  * Vinh Long bulletin XMAN-16 of 30/04/2026 (PERIOD_MAX observed over 23-30/04/2026, 41 values, 43 listed positions, distances from river mouth, no coordinates);
  * Nam Mang Thit bulletin week 03/2026 (CAMPAIGN_OBSERVATION on 01/04/2026, 13 stations, 2 on the Mang Thit river, 11 inland canals/gates).
Nothing here is interpolated in time and no weekly maximum is spread over days. A 'simultaneous anchor' is counted only inside one observation event of one type.
Run: python -I scripts/data_acquisition/anchor_density_report.py
"""
import csv
import statistics
from collections import defaultdict
from pathlib import Path

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'outputs/data_acquisition_20261203'
OUT.mkdir(parents=True, exist_ok=True)
plt.rcParams.update({'font.family': 'DejaVu Sans', 'font.size': 11})


def load_before():
    return list(csv.DictReader((ROOT / 'data/derived/ec_unified_20261129/ec_unified.csv').open(encoding='utf-8')))


def density(rows, lo, hi, agg=None):
    by = defaultdict(set)
    for r in rows:
        if lo <= r['observation_date'] <= hi and (agg is None or r['aggregation'] == agg):
            by[r['observation_date']].add(r['station'])
    stations = {s for v in by.values() for s in v}
    return {'stations': len(stations), 'days': len(by), **{f'days_ge_{k}': sum(1 for v in by.values() if len(v) >= k) for k in (2, 3, 5, 8)}, 'max_per_day': max((len(v) for v in by.values()), default=0), 'by': by}


def gaps(distances):
    d = sorted(distances)
    g = [b - a for a, b in zip(d, d[1:])]
    return g


def main():
    rows = load_before()
    # ---- table 1: BEFORE by observation type, 2024-2026
    t1 = []
    for agg in [None] + sorted({r['aggregation'] for r in rows}):
        d = density(rows, '2024-01-01', '2026-12-31', agg)
        t1.append({'period': '2024-2026', 'type': agg or 'ALL_TYPES_NOT_COMPARABLE', **{k: v for k, v in d.items() if k != 'by'}})
    with (OUT / 'before_density_by_type_2024_2026.csv').open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(t1[0]))
        w.writeheader()
        w.writerows(t1)
    apr = density(rows, '2026-04-01', '2026-04-30')
    # ---- table 2: new events (AFTER additions), per branch
    vl = list(csv.DictReader((ROOT / 'data/staging/vilo_xman_20261203/period_max_observed.csv').open(encoding='utf-8-sig')))
    nmt = list(csv.DictReader((ROOT / 'data/staging/nammangthit_20261203/stations.csv').open(encoding='utf-8-sig')))
    t2 = []
    for river in dict.fromkeys(r['river'] for r in vl):
        rs = [r for r in vl if r['river'] == river and r['salinity_max_permil'] != '' and r['distance_from_mouth_km'] not in ('', 'None')]
        dist = [float(r['distance_from_mouth_km']) for r in rs]
        g = gaps(dist)
        t2.append({'event': 'VILO_XMAN_20260430 PERIOD_MAX 2026-04-23..30', 'river': river, 'anchors_with_value': len(rs), 'listed_positions': sum(1 for r in vl if r['river'] == river),
                   'first_km': min(dist, default=''), 'last_km': max(dist, default=''), 'supported_length_km': round(max(dist) - min(dist), 1) if len(dist) > 1 else 0,
                   'median_gap_km': round(statistics.median(g), 1) if g else '', 'max_gap_km': round(max(g), 1) if g else '',
                   'share_of_span_in_gaps_over_15km': round(sum(x for x in g if x > 15) / sum(g), 3) if g and sum(g) else '', 'coordinates': 'none', 'main_river_anchor': 'false (not placed on the project route yet)'})
    t2.append({'event': 'NMT_week03 CAMPAIGN 2026-04-01', 'river': 'Măng Thít (MT12, MT13)', 'anchors_with_value': 2, 'listed_positions': 13, 'first_km': '', 'last_km': '', 'supported_length_km': '', 'median_gap_km': '', 'max_gap_km': '',
               'share_of_span_in_gaps_over_15km': '', 'coordinates': 'APPROXIMATE (datum unstated)', 'main_river_anchor': 'false (extension branch); 11 other points are inland canals or gates and are not river anchors'})
    with (OUT / 'after_new_events_by_branch.csv').open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(t2[0]))
        w.writeheader()
        w.writerows(t2)
    # ---- table 3: BEFORE vs AFTER, simultaneous anchors per event
    t3 = [
        {'scope': 'PERIOD_MAX events 2024-2026 (NCHMF, 10-day)', 'events': density(rows, '2024-01-01', '2026-12-31', 'period_max')['days'], 'stations_distinct': density(rows, '2024-01-01', '2026-12-31', 'period_max')['stations'],
         'max_anchors_in_one_event': density(rows, '2024-01-01', '2026-12-31', 'period_max')['max_per_day'], 'events_ge_8_anchors': density(rows, '2024-01-01', '2026-12-31', 'period_max')['days_ge_8']},
        {'scope': 'PERIOD_MAX events 2024-2026 + VILO 30/04/2026', 'events': density(rows, '2024-01-01', '2026-12-31', 'period_max')['days'] + 1,
         'stations_distinct': density(rows, '2024-01-01', '2026-12-31', 'period_max')['stations'] + sum(1 for r in vl if r['salinity_max_permil'] != ''),
         'max_anchors_in_one_event': sum(1 for r in vl if r['salinity_max_permil'] != ''), 'events_ge_8_anchors': 1},
        {'scope': 'April 2026, all types (BEFORE)', 'events': apr['days'], 'stations_distinct': apr['stations'], 'max_anchors_in_one_event': apr['max_per_day'], 'events_ge_8_anchors': apr['days_ge_8']},
    ]
    with (OUT / 'before_after_events.csv').open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(t3[0]))
        w.writeheader()
        w.writerows(t3)
    # ---- figure 1: anchors per day 2024-2026 (BEFORE) by type, with the new events marked
    fig, ax = plt.subplots(figsize=(11, 4.6))
    colors = {'at_07h': '#0072b2', 'tidal_peak_am': '#56b4e9', 'tidal_peak_pm': '#009e73', 'max_to_morning': '#cc79a7', 'period_max': '#d55e00'}
    marks = {'at_07h': 'o', 'tidal_peak_am': 's', 'tidal_peak_pm': '^', 'max_to_morning': 'D', 'period_max': 'X'}
    from datetime import date
    for agg in colors:
        d = density(rows, '2024-01-01', '2026-12-31', agg)['by']
        xs = sorted(d)
        ax.scatter([date.fromisoformat(x) for x in xs], [len(d[x]) for x in xs], s=14, c=colors[agg], marker=marks[agg], label=agg, alpha=.8)
    ax.scatter([date(2026, 4, 30)], [41], s=140, c='#d55e00', marker='*', edgecolor='k', label='VILO 30/04/2026 PERIOD_MAX (new, 41)', zorder=5)
    ax.scatter([date(2026, 4, 1)], [13], s=110, c='#7a7a7a', marker='P', edgecolor='k', label='NMT 01/04/2026 CAMPAIGN (new, 13; 2 river)', zorder=5)
    ax.set_ylabel('Số trạm có số đo trong cùng một ngày/đợt'); ax.set_xlabel('Ngày (mỗi chấm là một ngày hoặc đợt của một kiểu quan trắc)')
    ax.set_title('Số neo đồng thời theo ngày, 2024–2026: trước và sau đợt thu thập'); ax.grid(alpha=.3); ax.legend(fontsize=8, ncol=2, loc='upper left')
    fig.tight_layout(); fig.savefig(OUT / 'fig_anchors_per_day_before_after.png', dpi=200); plt.close(fig)
    # ---- figure 2: distance strip per branch from the new bulletin
    rivers = list(dict.fromkeys(r['river'] for r in vl if r['river'] != 'Nội đồng'))
    fig, ax = plt.subplots(figsize=(11, 4.8))
    for i, rv in enumerate(rivers):
        rs = [r for r in vl if r['river'] == rv and r['distance_from_mouth_km'] not in ('', 'None')]
        for r in rs:
            v = r['salinity_max_permil']
            x = float(r['distance_from_mouth_km'])
            if v == '':
                ax.scatter(x, i, s=60, facecolors='none', edgecolors='#555', marker='o')
            else:
                ax.scatter(x, i, s=40 + 14 * float(v), c='#d55e00' if float(v) >= 4 else '#0072b2', marker='o', edgecolor='k', linewidth=.5)
        ax.plot([0, max(float(r['distance_from_mouth_km']) for r in rs)], [i, i], c='#bbb', lw=1, zorder=0)
    ax.set_yticks(range(len(rivers))); ax.set_yticklabels(rivers); ax.invert_yaxis()
    ax.set_xlabel('Khoảng cách từ cửa sông theo bản tin (km); cỡ chấm tỉ lệ độ mặn cực đại tuần (‰); vòng rỗng: nghỉ đo')
    ax.set_title('Neo mới theo nhánh sông: bản tin Vĩnh Long 30/04/2026 (cực đại kỳ 23–30/04, chưa có tọa độ)')
    ax.grid(axis='x', alpha=.3); fig.tight_layout(); fig.savefig(OUT / 'fig_new_anchors_by_branch.png', dpi=200); plt.close(fig)
    # ---- figure 3: heatmap, branch x source event (availability of anchors)
    labels = ['Cửa Đại', 'Ba Lai', 'Hàm Luông', 'Sông Tiền', 'Cổ Chiên', 'Long Toàn', 'Sông Hậu', 'Măng Thít']
    before_ct = {'Hàm Luông': 1, 'Cổ Chiên': 1, 'Sông Hậu': 1}  # Song Doc, Ben Trai, Tra Kha: stations of the existing 10-day NCHMF series that lie on these branches
    after_ct = {r: sum(1 for x in vl if x['river'] == r and x['salinity_max_permil'] != '') for r in labels[:7]}
    after_ct['Măng Thít'] = 2
    fig, ax = plt.subplots(figsize=(9, 3.8))
    data = [[before_ct.get(l, 0) for l in labels], [after_ct.get(l, 0) for l in labels]]
    im = ax.imshow(data, cmap='YlGnBu', aspect='auto')
    ax.set_xticks(range(len(labels))); ax.set_xticklabels(labels, rotation=20, ha='right'); ax.set_yticks([0, 1]); ax.set_yticklabels(['Trước: kỳ 10 ngày NCHMF (3 trạm trên các nhánh này)', 'Sau: + bản tin VILO 30/04/2026 (một kỳ)'])
    for i in range(2):
        for j in range(len(labels)):
            ax.text(j, i, data[i][j], ha='center', va='center', color='k' if data[i][j] < 8 else 'w')
    ax.set_title('Số neo có giá trị trong một đợt, theo nhánh sông (không cộng dồn các kiểu)'); fig.colorbar(im, ax=ax, label='số neo'); fig.tight_layout()
    fig.savefig(OUT / 'fig_branch_coverage_heatmap.png', dpi=200); plt.close(fig)
    print('tables and figures written to', OUT)
    for t in t1:
        print(t)
    for t in t2:
        print(t)


if __name__ == '__main__':
    main()
