"""Canonical Gate Mapping (research layer, read-only on existing gate assets).

Reads data/metadata/gates/gate_link_review_20261201/gate_link_candidates.csv (+ owner_decision_20261201.csv for status
only). Does not edit DSS, gate_river_link_reviewed.csv, or any locked mapping. Rules:
  * gate = structure entity, never merged with an observing station only because names are similar;
  * a DB gate and a catalogue gate become ONE canonical_gate_id only when the existing review proposes PROPOSE_SAME;
    source coordinates are always kept; when the two coordinates disagree by > 2 km no representative is chosen;
  * river-side / field-side sampling is never merged into one series: the documented side is carried verbatim;
  * hydraulic gate-river link stays as the existing proposal (PENDING unless the file already proposes otherwise).
"""
import csv
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / 'data/metadata/gates/gate_link_review_20261201/gate_link_candidates.csv'
OWN = ROOT / 'data/metadata/gates/gate_link_review_20261201/owner_decision_20261201.csv'
OUT = ROOT / 'outputs/data_acquisition_20261203/round5/canonical_gate_mapping.csv'

RELATION = {'PROPOSE_SAME': 'PROBABLE_MATCH', 'PROPOSE_DIFFERENT': 'DIFFERENT_ENTITIES',
            'INSUFFICIENT_EVIDENCE': 'UNRESOLVED_IDENTITY'}


def f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def main():
    rows = list(csv.DictReader(open(SRC, encoding='utf-8-sig')))
    owner = {r['row_id']: r for r in csv.DictReader(open(OWN, encoding='utf-8-sig'))}
    out = []
    paired_catalog = {r['gate_code_catalog'] for r in rows if r['row_type'] == 'DB_PAIR' and r['gate_code_catalog']}
    for r in rows:
        if r['row_type'] == 'DB_PAIR':
            rel = RELATION.get(r['identity_status_proposed'], 'UNRESOLVED_IDENTITY')
            dist = f(r['geometric_distance_km'])
            conflict = r['coordinate_status_proposed'] == 'CONFLICT' or (dist is not None and dist > 2.0)
            canon = ('CG_' + r['gate_code_catalog']) if rel in ('PROBABLE_MATCH',) and r['gate_code_catalog'] else None
            out.append(dict(
                canonical_gate_id=canon or '',
                member_gate_codes=';'.join(x for x in (r['gate_code_db'], r['gate_code_catalog']) if x),
                gate_code_db=r['gate_code_db'], gate_code_catalog=r['gate_code_catalog'],
                gate_name_db=r['gate_name_db'], gate_name_catalog=r['gate_name_catalog'],
                identity_relation=rel, coordinate_status=r['coordinate_status_proposed'],
                coordinate_conflict=conflict,
                representative_location=('NOT_CHOSEN (conflict > 2 km, keep both source coordinates)' if conflict
                                         else 'AS_SUPPLIED (giữ cả hai tọa độ nguồn)'),
                source_coord_lon=r['lon'], source_coord_lat=r['lat'], source_coord_source=r['coordinate_source'],
                documented_measured_side=r['documented_measured_side'],
                gate_river_link_status=r['link_status_proposed'], river_branch=r['river_branch'],
                evidence=r['identity_evidence'][:400], owner_decision=owner.get(r['row_id'], {}).get('identity_decision', ''),
                source_row_id=r['row_id']))
        else:
            if r['gate_code_catalog'] in paired_catalog:
                continue  # already represented by its DB pair row
            out.append(dict(
                canonical_gate_id='CG_' + r['gate_code_catalog'], member_gate_codes=r['gate_code_catalog'],
                gate_code_db='', gate_code_catalog=r['gate_code_catalog'], gate_name_db='',
                gate_name_catalog=r['gate_name_catalog'], identity_relation='SINGLE_SOURCE',
                coordinate_status=r['coordinate_status_proposed'], coordinate_conflict=False,
                representative_location='AS_SUPPLIED', source_coord_lon=r['lon'], source_coord_lat=r['lat'],
                source_coord_source=r['coordinate_source'], documented_measured_side=r['documented_measured_side'],
                gate_river_link_status=r['link_status_proposed'], river_branch=r['river_branch'],
                evidence='', owner_decision='', source_row_id=r['row_id']))
    with open(OUT, 'w', encoding='utf-8', newline='') as fh:
        w = csv.DictWriter(fh, fieldnames=list(out[0].keys()))
        w.writeheader()
        w.writerows(out)
    c = Counter(r['identity_relation'] for r in out)
    print(f'wrote {OUT}: {len(out)} rows, relations={dict(c)}, coordinate_conflicts={sum(r["coordinate_conflict"] for r in out)}')


if __name__ == '__main__':
    main()
