"""Station reconciliation matrix and honest anchor accounting (reads only; writes data/staging/reconcile_20261203/).

Coordinate sources, all already published and held by the project:
  ZEN  Zenodo 20003854 Mekong_Station_Metadata.csv (CC BY 4.0): authors' field-station locations; accuracy not stated. station_location_v5 already uses it.
  GFZ  GFZ Son Doc data description (CC BY 4.0).
  V5   data/metadata/stations/station_location_v5 (MRC measurement points where present).
A coordinate is only linked to a bulletin station by identical name on the same branch (identity PROVISIONAL: same name is not proof of same point).
Checks: (1) two coordinate sources more than 1 km apart -> CONFLICT; (2) on one branch the straight-line distance between two stations cannot exceed the
difference of their documented distances from the mouth by more than 1.5 km, otherwise both are flagged (a river path is never shorter than a straight line).
Nothing here is a STRICT anchor: no instrument coordinate has been verified by the operator.
Run: python -X utf8 scripts/data_acquisition/reconcile_stations.py"""
import csv
import math
import re
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ST = ROOT / 'data/staging'
OUT = ST / 'reconcile_20261203'
ZEN = ROOT / 'data/raw/salinity_models/zenodo_salinity_maps_metadata_20261129/Mekong_Station_Metadata.csv'
V5 = ROOT / 'data/metadata/stations/station_location_v5_20261201/station_location_v5.csv'
BRANCH = {'Cua Dai': 'Cửa Đại', 'Ham Luong': 'Hàm Luông', 'Co Chien': 'Cổ Chiên', 'Hau': 'Sông Hậu', 'Tien': 'Sông Tiền', 'Cua Tieu': 'Cửa Tiểu'}


def read(p):
    return list(csv.DictReader(Path(p).open(encoding='utf-8-sig')))


def key(s):
    s = unicodedata.normalize('NFD', s.lower())
    return re.sub(r'[^a-z0-9]', '', ''.join(c for c in s if not unicodedata.combining(c)).replace('đ', 'd'))


def km(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (*a, *b))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 12742 * math.asin(math.sqrt(h))


def write(name, rows):
    with (OUT / name).open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    coords = defaultdict(dict)
    zen_branch = {}
    for r in read(ZEN):
        k = key(r['station_id'])
        coords[k]['ZEN'] = (float(r['latitude_degN']), float(r['longitude_degE']))
        zen_branch[k] = BRANCH.get(r['river_branch'], r['river_branch'])
    coords['sondoc']['GFZ'] = (10.06425, 106.45747)
    for r in read(V5):
        if r['location_kind'] == 'MEASUREMENT_POINT' and r['lat'] and r['location_id'].endswith(('__MRC', '__MASTER')):
            coords[key(r['canonical_station'])]['V5_' + r['location_id'].rsplit('__', 1)[1]] = (float(r['lat']), float(r['lon']))
    inv = read(ROOT / 'outputs/data_acquisition_20261203/station_inventory.csv')
    qd = read(ST / 'direct_20261203/qd1508_salinity_stations.csv')
    qd_by = defaultdict(list)
    for r in qd:
        if 'nội đồng' not in r['name']:
            qd_by[key(re.sub(r'^Vàm ', '', r['name']))].append(r)
    matrix = []
    for s in inv:
        if s['sources'] == 'NMT':
            continue
        k = key(s['station'])
        src = coords.get(k, {})
        if k in zen_branch and zen_branch[k] != s['river']:
            src = {}
        spread = max((km(a, b) for a in src.values() for b in src.values()), default=0)
        best = src.get('V5_MRC') or src.get('ZEN') or src.get('GFZ') or next(iter(src.values()), None)
        q = qd_by.get(key(re.sub(r'^Vàm ', '', s['station'])), [])
        matrix.append({'station': s['station'], 'river': s['river'], 'km_in_documents': s['km_values_in_documents'], 'bulletin_sources': s['sources'], 'place_text': s['location_text'],
                       'in_QD1508': 'yes (%d rows)' % len(q) if q else '', 'coord_sources': ' '.join(sorted(src)), 'lat': round(best[0], 6) if best else '', 'lon': round(best[1], 6) if best else '',
                       'source_spread_km': round(spread, 2) if len(src) > 1 else '', 'chainage_check': '', 'status': '', 'strict': 'false'})
    # chainage consistency per branch
    for river in {m['river'] for m in matrix}:
        pts = [m for m in matrix if m['river'] == river and m['lat'] != '' and m['km_in_documents']]
        bad = Counter()
        pairs = 0
        for i, a in enumerate(pts):
            for b in pts[i + 1:]:
                ka = [float(x) for x in a['km_in_documents'].split(' / ')]
                kb = [float(x) for x in b['km_in_documents'].split(' / ')]
                allowed = max(abs(x - y) for x in ka for y in kb) + 1.5
                straight = km((a['lat'], a['lon']), (b['lat'], b['lon']))
                pairs += 1
                if straight > allowed:
                    bad[a['station']] += 1
                    bad[b['station']] += 1
        for m in pts:
            others = len(pts) - 1
            m['chainage_check'] = 'no_pair' if others == 0 else ('pass' if bad[m['station']] == 0 else 'fail_%d_of_%d_pairs' % (bad[m['station']], others))
    for m in matrix:
        if m['lat'] == '':
            m['status'] = 'UNRESOLVED'
        elif m['source_spread_km'] != '' and m['source_spread_km'] > 1:
            m['status'] = 'CONFLICT'
        elif m['chainage_check'].startswith('fail'):
            m['status'] = 'CONFLICT' if int(m['chainage_check'].split('_')[1]) * 2 > int(m['chainage_check'].split('_')[3]) else 'APPROXIMATE_CHECK_PARTIAL'
        else:
            m['status'] = 'APPROXIMATE'
    write('station_reconciliation_matrix.csv', matrix)
    print('stations', len(matrix), dict(Counter(m['status'] for m in matrix)))
    for m in matrix:
        if m['coord_sources']:
            print(' ', m['river'], '|', m['station'], m['km_in_documents'], m['coord_sources'], m['source_spread_km'], m['chainage_check'], m['status'])

    # anchors per branch and period under a RESEARCH policy (APPROXIMATE coordinate, consistent); STRICT stays 0
    usable = {(key(m['station']), m['river']): m for m in matrix if m['status'].startswith('APPROXIMATE')}
    obs = read(ROOT / 'outputs/data_acquisition_20261203/period_max_observations.csv')
    per = defaultdict(list)
    for o in obs:
        per[(o['river'], o['period_end'])].append(usable.get((key(o['station']), o['river'])))
    cover = []
    for (river, end), items in sorted(per.items()):
        good = [x for x in items if x]
        d = sorted(float(x['km_in_documents'].split(' / ')[0]) for x in good if x['km_in_documents'])
        gaps = [b - a for a, b in zip(d, d[1:])]
        cover.append({'river': river, 'period_end': end, 'stations_with_value': len(items), 'research_anchors_with_coordinates': len(good), 'strict_anchors': 0,
                      'max_gap_km': max(gaps) if gaps else '', 'span_km': round(d[-1] - d[0], 1) if len(d) > 1 else 0})
    write('anchors_by_branch_period.csv', cover)
    summary = []
    for river in ['Cửa Đại', 'Ba Lai', 'Hàm Luông', 'Sông Tiền', 'Cổ Chiên', 'Long Toàn', 'Sông Hậu']:
        c = [x for x in cover if x['river'] == river]
        summary.append({'river': river, 'periods': len(c), 'max_stations_with_value': max((x['stations_with_value'] for x in c), default=0), 'max_research_anchors': max((x['research_anchors_with_coordinates'] for x in c), default=0),
                        'periods_ge2_research': sum(x['research_anchors_with_coordinates'] >= 2 for x in c), 'periods_ge3_research': sum(x['research_anchors_with_coordinates'] >= 3 for x in c),
                        'max_span_km': max((x['span_km'] for x in c), default=0), 'strict_anchors': 0})
    write('anchor_gain_by_branch.csv', summary)
    for r in summary:
        print(r)
    # separate counts asked for
    xman = read(ST / 'vinhlong_20261203/xman_period_max.csv')
    nmt = read(ST / 'siwrp_20261203/nmt_observations.csv')
    cl = read(ST / 'siwrp_20261203/nmt_chloride_2023.csv')
    bt = [r for r in read(ST / 'bentre_archive_20261203/bentre_period_max.csv') if r['salinity_max_permil']]
    uni = read(ROOT / 'data/derived/ec_unified_20261129/ec_unified.csv')
    uni_keys = {(key(r['station']), r['observation_date']) for r in uni}
    dup = sum(1 for r in xman if r['salinity_max_permil'] and (key(r['station_name']), r['period_end']) in uni_keys)
    counts = [
        ('Vĩnh Long: giá trị cực đại kỳ có số', sum(1 for r in xman if r['salinity_max_permil']), 'kỳ: %d' % len({r['period_end'] for r in xman})),
        ('Vĩnh Long: dòng bảng (gồm ô nghỉ đo)', len(xman), ''),
        ('Vĩnh Long: trùng (trạm, ngày kết thúc kỳ) với ec_unified', dup, 'kiểm theo tên trạm và ngày'),
        ('Bến Tre: giá trị cực đại kỳ đọc được', len(bt), 'kỳ: %d' % len({r['period_end'] for r in bt})),
        ('Nam Măng Thít: độ mặn đo (g/L)', len(nmt), 'đợt đo: %d; ngày: %d' % (len({r['observation_date'] for r in nmt}), len({r['observation_date'] for r in nmt}))),
        ('Nam Măng Thít: clorua đo (mg/L), không phải độ mặn', len(cl), 'đợt đo: %d' % len({r['observation_date'] for r in cl})),
        ('Vị trí sông có quan trắc (bản tin, không gồm nội đồng NMT)', len(matrix), ''),
        ('Vị trí có tọa độ công bố liên kết theo tên', sum(1 for m in matrix if m['lat'] != ''), ''),
        ('Trong đó APPROXIMATE (kể cả đạt một phần kiểm tra)', sum(1 for m in matrix if m['status'].startswith('APPROXIMATE')), ''),
        ('CONFLICT', sum(1 for m in matrix if m['status'] == 'CONFLICT'), ''),
        ('Neo STRICT mới', 0, ''),
    ]
    write('separate_counts.csv', [{'item': a, 'value': b, 'note': c} for a, b, c in counts])
    for c in counts:
        print(c)


if __name__ == '__main__':
    main()
