"""Build the research-layer station entity tables from station_entity_config + stable-id candidate pool + GRIT geometry.

Outputs (outputs/data_acquisition_20261203/round5/, git-ignored research assets):
  station_entities.csv, location_candidates.csv, entity_data_series.csv, entity_relations.csv,
  representative_locations.csv, before_after_semantics.csv, before_after_by_branch.csv, owner_review_needed.csv,
  station_entities.json (single source for the gallery)
Does not write to the locked station master / v5 / any database.
"""
from __future__ import annotations

import csv
import json
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import station_entity_model as m  # noqa: E402

R5 = m.R5
GEOM = R5 / 'location_candidate_geometry.csv'
RANK = {'UNRESOLVED_IDENTITY': 0, 'PROBABLE_MATCH': 1, 'CONFIRMED_MATCH': 2}


def load_config():
    """Internal research config (entity decisions + evidence) is NOT versioned; see station_entity_config_example.py."""
    try:
        import station_entity_config as cfg
    except ImportError as e:
        raise SystemExit('station_entity_config.py is missing: copy station_entity_config_example.py to '
                         'station_entity_config.py and fill it with the internal research decisions (not committed).') from e
    return cfg


def load_geometry():
    out = {}
    if GEOM.exists():
        with open(GEOM, encoding='utf-8') as f:
            for r in csv.DictReader(f):
                out[r['candidate_id']] = r
    return out


def fnum(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def build(entities=None, pool=None, series_pool=None, geometry=None):
    entities = load_config().ENTITIES if entities is None else entities
    pool = m.load_pool() if pool is None else pool
    series_pool = m.load_series() if series_pool is None else series_pool
    geometry = load_geometry() if geometry is None else geometry

    seen_members = {}
    ent_rows, cand_rows, series_rows = [], [], []
    for e in entities:
        eid = e['entity_id']
        member_ids = list(e['members'])
        all_ids = ([e['rep']] if e['rep'] else []) + member_ids
        for cid in all_ids:
            if cid not in pool:
                raise KeyError(f'{eid}: candidate {cid} not in pool')
            if cid in seen_members and seen_members[cid] != eid:
                raise ValueError(f'candidate {cid} mapped to two entities: {seen_members[cid]} and {eid}')
            seen_members[cid] = eid
        rep = m.validate_representative(pool, set(all_ids), e['rep'])
        rep_geo = geometry.get(e['rep'], {}) if e['rep'] else {}

        relations = []
        for cid in all_ids:
            c = pool[cid]
            g = geometry.get(cid, {})
            spec = e['members'].get(cid, dict(link='SELF'))
            link = spec['link']
            dist = m.haversine_km(c.lat, c.lon, rep.lat, rep.lon) if rep else None
            reason = spec.get('reason', '')
            if cid == e['rep']:
                relation, link_status = 'SELF', 'REPRESENTATIVE_SOURCE'
                reason = e['rep_reason']
            elif c.quality == 'REJECTED' or link == 'REJECTED':
                relation, link_status = '', 'REJECTED_LOCATION_CANDIDATE'
                reason = (f'Tọa độ bị REJECTED trong v5 ({c.review_state or "n/a"}): giữ provenance, không tạo thực thể, '
                          f'không là neo. Cách đại diện {dist:.2f} km.') if dist is not None else 'REJECTED'
            elif link == 'AUTO':
                shift = None
                if g.get('network_km_to_outlet') and rep_geo.get('network_km_to_outlet'):
                    shift = float(g['network_km_to_outlet']) - float(rep_geo['network_km_to_outlet'])
                same_outlet = (g.get('nearest_outlet') == rep_geo.get('nearest_outlet'))
                relation = m.identity_relation_auto(dist, True, same_outlet, shift)
                link_status = 'MERGED_RESEARCH_LAYER' if relation != 'UNRESOLVED_IDENTITY' else 'UNVERIFIED_CANDIDATE'
                reason = (f'{dist:.3f} km từ đại diện [{m.band_note(dist)}]; cùng tên, '
                          f'{"cùng outlet GRIT" if same_outlet else "khác outlet GRIT"}'
                          + (f'; chainage mạng lệch {shift:+.2f} km' if shift is not None else '')
                          + f'; snap GRIT {g.get("snap_km", "?")} km.')
            elif link in ('CONFIRMED_MATCH', 'PROBABLE_MATCH'):
                relation, link_status = link, 'MERGED_RESEARCH_LAYER'
            else:  # UNRESOLVED_IDENTITY / UNVERIFIED_CANDIDATE
                relation = 'UNRESOLVED_IDENTITY'
                link_status = 'UNVERIFIED_CANDIDATE'
                if dist:
                    reason = f'{reason} [{m.band_note(dist)}; {dist:.2f} km từ đại diện]'.strip()
            role = m.coordinate_role(c, e['rep'])
            cand_rows.append(dict(
                candidate_id=cid, entity_id=eid, source_key=c.source_key, source_station_id=c.source_station_id,
                name_in_source=c.name, lat=c.lat, lon=c.lon, coord_quality=c.quality, v5_review_state=c.review_state,
                coord_role=role, identity_relation_to_representative=relation, link_status=link_status,
                distance_to_representative_km=round(dist, 4) if dist is not None else '',
                network_km_to_outlet=g.get('network_km_to_outlet', ''), snap_km=g.get('snap_km', ''),
                grit_name=g.get('grit_name', ''), parallel_branch_snap_risk=g.get('parallel_branch_snap_risk', ''),
                coord_source=c.coord_source, reason=reason))
            if relation in ('CONFIRMED_MATCH', 'PROBABLE_MATCH', 'CONFIRMED_MATCH') and link_status == 'MERGED_RESEARCH_LAYER':
                relations.append(relation)

        # entity identity status only from merged members; unverified/rejected candidates do not change it
        if 'identity_status' in e:
            identity = e['identity_status']
        elif relations:
            identity = min(relations, key=lambda r: RANK[r])
        else:
            identity = 'SINGLE_CANDIDATE'

        # observation series: explicit series (no coordinate) + v5 scope ids of every member (provenance)
        ser = {}
        for sid in e.get('series', []):
            s = series_pool.get(sid)
            ser[sid] = dict(series_id=sid, entity_id=eid, source=s.source if s else sid.split(':')[0],
                            name=s.name if s else sid, chainage_km_source=s.chainage_km_source if s else '',
                            link_basis='NAME_AND_BRANCH_ONLY (no coordinate)')
        for cid in all_ids:
            c = pool[cid]
            if c.scope_source_ids or c.scope_station_ids:
                key = f'v5scope:{c.scope_source_ids}|{c.scope_station_ids}'
                ser.setdefault(key, dict(series_id=key, entity_id=eid, source=c.scope_source_ids,
                                         name=c.scope_station_ids, chainage_km_source='',
                                         link_basis=f'v5 scope of {cid}'))
        documented_code = rep is not None and rep.source_key == 'nammangthit_siwrp'
        if documented_code:
            code = rep.source_station_id
            ser[f'nmt_siwrp:{code}'] = dict(series_id=f'nmt_siwrp:{code}', entity_id=eid, source='Nam Măng Thít SIWRP bulletins',
                                            name=code, chainage_km_source='', link_basis='doc_code')
        series_rows.extend(ser.values())

        blocks = []
        if e['rep'] is None:
            blocks.append('chưa chọn tọa độ đại diện')
        if identity == 'UNRESOLVED_IDENTITY':
            blocks.append('danh tính thực thể chưa xác minh')
        if e.get('source_allows_anchor') is False or e.get('anchor_block_reason'):
            blocks.append(e.get('anchor_block_reason', 'nguồn không cho phép làm neo sông chính'))
        snap = fnum(rep_geo.get('snap_km')) if e['rep'] else None
        if e['rep'] and (snap is None or snap > m.SNAP_ELIGIBLE_KM):
            blocks.append(f'snap GRIT {snap} km > {m.SNAP_ELIGIBLE_KM} km')
        if rep_geo.get('parallel_branch_snap_risk') == 'True':
            blocks.append('nguy cơ snap sang nhánh song song: ' + rep_geo.get('parallel_with', ''))
        eligible = (not blocks) and m.anchor_eligible(e['kind'], rep, identity, snap, False)
        if eligible:
            precision = ('APPROVED_V5' if rep.review_state == 'OWNER_APPROVED' else
                         ('RESEARCH_APPROXIMATE' if rep.quality == 'APPROXIMATE' or 'Commune' in rep.coord_source
                          else 'RESEARCH_PROVISIONAL'))
        else:
            precision = 'NOT_ELIGIBLE'
        n_rejected = sum(1 for c in cand_rows if c['entity_id'] == eid and c['coord_role'] == 'REJECTED')
        ent_rows.append(dict(
            entity_id=eid, vn_name=e['vn_name'], kind=e['kind'], branch=e['branch'], branch_note=e.get('branch_note', ''), identity_status=identity,
            representative_candidate_id=e['rep'] or '', representative_lat=rep.lat if rep else '',
            representative_lon=rep.lon if rep else '', representative_quality=rep.quality if rep else '',
            representative_v5_review_state=rep.review_state if rep else '',
            n_location_candidates=len(all_ids), n_rejected_candidates=n_rejected,
            n_unverified_candidates=sum(1 for c in cand_rows if c['entity_id'] == eid and c['link_status'] == 'UNVERIFIED_CANDIDATE'),
            n_series=len(ser), anchor_eligible_research=eligible, anchor_precision=precision,
            anchor_block_reasons=' | '.join(blocks), note=e.get('note', ''),
            documented_sampling_locations=1 if documented_code else 0))

    return ent_rows, cand_rows, series_rows


def entity_relations():
    return list(getattr(load_config(), 'RELATIONS', []))


def write_csv(path, rows, fields=None):
    fields = fields or list(rows[0].keys())
    with open(path, 'w', encoding='utf-8', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction='ignore')
        w.writeheader()
        w.writerows(rows)


def main():
    ent, cand, ser = build()
    write_csv(R5 / 'station_entities.csv', ent)
    write_csv(R5 / 'location_candidates.csv', cand)
    write_csv(R5 / 'entity_data_series.csv', ser)
    rels = entity_relations()
    write_csv(R5 / 'entity_relations.csv', rels)
    reps = [dict(entity_id=r['entity_id'], candidate_id=r['representative_candidate_id'], lat=r['representative_lat'],
                 lon=r['representative_lon'], coord_quality=r['representative_quality'],
                 v5_review_state=r['representative_v5_review_state'], anchor_precision=r['anchor_precision'])
            for r in ent if r['representative_candidate_id']]
    write_csv(R5 / 'representative_locations.csv', reps)

    # ----- BEFORE/AFTER with correct semantics (candidates are not stations)
    n_cand = len(cand)
    n_rej = sum(1 for c in cand if c['coord_role'] == 'REJECTED')
    n_unver = sum(1 for c in cand if c['link_status'] == 'UNVERIFIED_CANDIDATE')
    sem = [
        ('name_groups_input', 14, '14 nhóm tên trạm xung đột đợt 4-5 (Chợ Lách tính là 1 nhóm; Măng Thít là 1 nhóm tên)'),
        ('entities_defined', len(ent), 'Thực thể trạm nghiên cứu (kể cả 2 nhóm ứng viên chưa xác minh)'),
        ('entities_identity_resolved', sum(1 for r in ent if r['identity_status'] != 'UNRESOLVED_IDENTITY'), 'identity_status khác UNRESOLVED_IDENTITY'),
        ('entity_groups_unresolved', sum(1 for r in ent if r['identity_status'] == 'UNRESOLVED_IDENTITY'), 'nhóm ứng viên chưa xác minh (Vàm Mơn, Đại Ngãi)'),
        ('source_location_candidates', n_cand, 'Số tọa độ nguồn (KHÔNG phải số trạm)'),
        ('representative_locations', sum(1 for r in ent if r['representative_candidate_id']), 'Thực thể đã chọn tọa độ đại diện'),
        ('rejected_coordinates', n_rej, 'Tọa độ bị loại (giữ provenance, không tạo thực thể)'),
        ('unverified_coordinates_kept_as_candidates', n_unver, 'Ứng viên chưa xác minh giữ cạnh thực thể'),
        ('documented_independent_sampling_locations', sum(r['documented_sampling_locations'] for r in ent), 'Điểm có mã lấy mẫu độc lập được tài liệu nguồn xác nhận'),
        ('entities_with_linked_series_metadata', sum(1 for r in ent if r['n_series'] > 0), 'Thực thể có liên kết chuỗi theo tên/mã (metadata); KHÔNG chứng minh có quan trắc hợp lệ — xem entity_series_verification.csv'),
        ('research_anchor_location_candidates', sum(1 for r in ent if r['anchor_eligible_research'] == True), 'Ứng viên vị trí có thể xem xét dùng trong nghiên cứu; KHÔNG phải neo đồng thời, không phải liên kết tuyến đã xác minh, không phải VERIFIED/STRICT'),  # noqa: E712
        ('anchor_approved_v5', sum(1 for r in ent if r['anchor_precision'] == 'APPROVED_V5'), 'Neo đã được owner duyệt trong v5 (không đổi)'),
    ]
    write_csv(R5 / 'before_after_semantics.csv', [dict(metric=a, value=b, definition=c) for a, b, c in sem])

    by_branch = defaultdict(lambda: defaultdict(int))
    for r in ent:
        b = by_branch[r['branch']]
        b['entities'] += 1
        b['unresolved_groups'] += r['identity_status'] == 'UNRESOLVED_IDENTITY'
        b['representative_locations'] += bool(r['representative_candidate_id'])
        b['anchor_eligible_research'] += r['anchor_eligible_research'] == True  # noqa: E712
    for c in cand:
        b = by_branch[next(r['branch'] for r in ent if r['entity_id'] == c['entity_id'])]
        b['source_location_candidates'] += 1
        b['rejected_coordinates'] += c['coord_role'] == 'REJECTED'
    rows = [dict(branch=k, **{kk: int(vv) for kk, vv in v.items()}) for k, v in sorted(by_branch.items())]
    write_csv(R5 / 'before_after_by_branch.csv', rows,
              ['branch', 'entities', 'unresolved_groups', 'source_location_candidates', 'rejected_coordinates',
               'representative_locations', 'anchor_eligible_research'])

    review = []
    for r in ent:
        why = []
        if r['identity_status'] == 'UNRESOLVED_IDENTITY':
            why.append('nhóm ứng viên: cần tài liệu danh tính/vị trí độc lập để chọn tọa độ; hiện không tính neo')
        if 'nhánh song song' in r['anchor_block_reasons']:
            why.append('nguy cơ snap nhánh song song/ khác nhánh sông')
        if why:
            review.append(dict(entity_id=r['entity_id'], vn_name=r['vn_name'], reason='; '.join(why),
                               candidate_ids=';'.join(c['candidate_id'] for c in cand if c['entity_id'] == r['entity_id'] and c['coord_role'] != 'REJECTED')))
    write_csv(R5 / 'owner_review_needed.csv', review, ['entity_id', 'vn_name', 'reason', 'candidate_ids'])

    out = dict(entities=ent, candidates=cand, series=ser, relations=rels, semantics=[dict(metric=a, value=b, definition=c) for a, b, c in sem],
               by_branch=rows, owner_review=review)
    (R5 / 'station_entities.json').write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding='utf-8')
    print(f'entities={len(ent)} candidates={n_cand} rejected={n_rej} unverified={n_unver} '
          f'anchor_research={sum(1 for r in ent if r["anchor_eligible_research"] == True)} review={len(review)}')  # noqa: E712


if __name__ == '__main__':
    main()
