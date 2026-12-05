"""One row per catalogue station (identity, codes, coordinate, branch, period, types, rows, capabilities, rights, web functions).

Also counts what the map actually draws: markers, anchors, interpolation pieces. Read only; output in round5 (ignored).
"""
import json
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from backend.services import station_research as research  # noqa: E402

R5 = ROOT / 'outputs/data_acquisition_20261203/round5'
SYSTEM_NOTE = {'E': 'neo nội suy', 'F': 'dự báo'}


def main():
    data = research.snapshot()
    rows = []
    for s in sorted(data['stations'].values(), key=lambda x: (x['river_system'] or 'zz', x['chainage_km'] or 1e9, x['name'])):
        loc = s['location'] or {}
        cap = s['capabilities']
        public = s['public_rows']
        functions = ['danh mục', 'lịch sử' + ('' if public else ' (nội bộ)')]
        if loc:
            functions.append('marker')
        if cap['E']:
            functions.append('neo Expanded')
        if cap['F']:
            functions.append('dự báo ' + '/'.join(s['forecast']))
        rows.append(dict(station_id=s['station_id'], name=s['name'], is_entity=s['is_entity'], source_codes=';'.join(s['source_codes']),
                         lat=loc.get('lat'), lon=loc.get('lon'), coordinate_quality=loc.get('coordinate_quality', ''), province=loc.get('province', ''),
                         boundary_km=loc.get('boundary_km'), branch=s['branch'], branch_link=s['branch_link'] or ('SOURCE_OR_ENTITY' if s['branch'] else ''),
                         chainage_km=s['chainage_km'], first=s['first'], last=s['last'], days=s['days'], rows=s['rows'], public_rows=public,
                         statistics=';'.join(sorted({x['statistic'] for x in s['series']})), rights=';'.join(sorted({x['rights_status'] for x in s['series']})),
                         can_show_marker=bool(loc), can_anchor=cap['E'], has_forecast=cap['F'], gate_ready=cap['G'],
                         not_anchor_because=';'.join(s['expanded']['reasons']), web_functions='; '.join(functions)))
    d = pd.DataFrame(rows)
    d.to_csv(R5 / 'station_reconciliation_74.csv', index=False, encoding='utf-8')
    inside = d[d.province.isin(['INSIDE', 'NEAR'])]
    day = research.expanded_frame('2025-03-01', 'daily_max_2peaks', 'linear', 'all', True)
    counts = dict(
        catalogue=len(d), markers=int(d.can_show_marker.sum()), without_coordinate=int((~d.can_show_marker).sum()), anchors_eligible=int(d.can_anchor.sum()),
        history_public_stations=int((d.public_rows > 0).sum()), forecast_stations=int(d.has_forecast.sum()),
        dong_thap=dict(markers_inside=int((d.province == 'INSIDE').sum()), markers_near=int((d.province == 'NEAR').sum()), anchors=int(inside.can_anchor.sum()),
                       forecast=int(inside.has_forecast.sum()), marker_only=int((~inside.can_anchor & ~inside.has_forecast).sum())),
        example_day=dict(date='2025-03-01', observed_with_marker=sum(1 for r in day['daily_station_observations'] if r['coordinate']),
                         anchors=day['n_anchors'], linked_pairs=sum(len(r['anchor_spacing_km']) for r in day['routes']),
                         pieces=len(day['strict_segments']), supported_km=day['supported_length_km'], off_path=[x for r in day['routes'] for x in r['not_same_path']]),
        exclusion_reasons=d[~d.can_anchor].not_anchor_because.str.split(';').str[0].value_counts().to_dict(),
        province_rule=data['catalog']['province_rule'])
    (R5 / 'station_reconciliation_counts.json').write_text(json.dumps(counts, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(counts, ensure_ascii=False, indent=1))
    print(d[d.province.isin(['INSIDE', 'NEAR'])][['name', 'province', 'boundary_km', 'can_anchor', 'has_forecast', 'not_anchor_because']].to_string(index=False))


if __name__ == '__main__':
    main()
