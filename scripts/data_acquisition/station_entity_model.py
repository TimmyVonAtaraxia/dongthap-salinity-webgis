"""Station entity vs location-candidate model (research layer, read-only on locked assets).

Concepts kept separate (owner policy 03/12/2026):
  * station entity       - one observing station (what we count as a station)
  * location candidate   - one coordinate from one source; MANY candidates per entity is normal
  * representative loc.  - the candidate chosen to stand for the entity at research scale
  * sampling location    - a point a document confirms as a real, independent sampling point
  * identity relation    - CONFIRMED_MATCH | PROBABLE_MATCH | DIFFERENT_ENTITIES | UNRESOLVED_IDENTITY
  * coordinate quality   - VERIFIED | APPROXIMATE | PENDING | REJECTED   (reuses v5 coordinate_quality)
  * coordinate role      - REPRESENTATIVE | ALTERNATIVE | REJECTED | HISTORICAL

Hard rules enforced in code (and by tests/test_station_entity_resolution.py):
  * a REJECTED coordinate never creates an entity and never becomes an anchor;
  * PENDING / unverified coordinates never create an entity by themselves;
  * DIFFERENT_ENTITIES requires explicit evidence (distinct documented codes, station vs gate object);
    distance bands are heuristics and can only yield CONFIRMED/PROBABLE/UNRESOLVED;
  * representative must be a non-rejected member of the entity; its quality is never upgraded;
  * every mapping is keyed by stable candidate_id, never by list index.
"""
from __future__ import annotations

import csv
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
R5 = ROOT / 'outputs/data_acquisition_20261203/round5'
V5 = ROOT / 'data/metadata/stations/station_location_v5_20261201/station_location_v5.csv'
ZEN_STATIONS = ROOT / 'data/staging/research_20261203r5/zenodo_23497554/stations.csv'
NMT_STATIONS = ROOT / 'data/staging/nammangthit_20261203/stations.csv'
MATRIX = R5 / 'station_reconciliation_matrix.csv'

SNAP_ELIGIBLE_KM = 2.0  # same screening threshold as the locked v5 policy; heuristic only


# ----------------------------------------------------------------------------- geometry
def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


# ----------------------------------------------------------------------------- data classes
@dataclass(frozen=True)
class Candidate:
    candidate_id: str            # stable: '<source_key>:<source_station_id>'
    source_key: str
    source_station_id: str
    name: str
    lat: float
    lon: float
    quality: str                 # VERIFIED | APPROXIMATE | PENDING | REJECTED | UNKNOWN
    review_state: str = ''
    coord_source: str = ''
    scope_source_ids: str = ''
    scope_station_ids: str = ''


@dataclass
class Series:
    series_id: str
    entity_hint: str
    source: str
    name: str
    chainage_km_source: str = ''
    link_basis: str = 'NAME_ONLY'   # series without coordinates: linked by name+branch, never by coordinate


# ----------------------------------------------------------------------------- identity heuristics
def identity_relation_auto(dist_km, same_name, branch_compatible, chainage_fit_km=None):
    """Distance bands are HEURISTICS. They can confirm/propose a match or leave identity unresolved.
    They never emit DIFFERENT_ENTITIES: that needs explicit evidence (see ExplicitSeparation)."""
    if not (same_name and branch_compatible):
        return 'UNRESOLVED_IDENTITY'
    if dist_km <= 0.5:
        return 'CONFIRMED_MATCH'
    if dist_km <= 2.0:
        return 'PROBABLE_MATCH'
    if dist_km <= 5.0:
        if chainage_fit_km is not None and abs(chainage_fit_km) <= 3.0:
            return 'PROBABLE_MATCH'
        return 'UNRESOLVED_IDENTITY'
    return 'UNRESOLVED_IDENTITY'


def band_note(dist_km):
    if dist_km <= 0.5:
        return '0-500m: ưu tiên hợp nhất nếu danh tính tương thích'
    if dist_km <= 2.0:
        return '500m-2km: xem xét cùng thực thể nếu tên, nhánh, bối cảnh phù hợp'
    if dist_km <= 5.0:
        return '2-5km: kiểm tra thêm metadata, chainage, độ nhạy không gian'
    if dist_km <= 10.0:
        return '5-10km: kiểm tra khả năng sai tọa độ, vị trí lịch sử hoặc khác quy ước định vị'
    return '>10km: rà soát kỹ danh tính'


def coordinate_role(candidate, representative_id, historical_ids=()):
    if candidate.quality == 'REJECTED':
        return 'REJECTED'
    if candidate.candidate_id in historical_ids:
        return 'HISTORICAL'
    if candidate.candidate_id == representative_id:
        return 'REPRESENTATIVE'
    return 'ALTERNATIVE'


def validate_representative(candidates_by_id, member_ids, representative_id):
    """Representative must be a member, must not be REJECTED. Returns the candidate (quality untouched)."""
    if representative_id is None:
        return None
    if representative_id not in member_ids:
        raise ValueError(f'representative {representative_id} is not a member of the entity')
    cand = candidates_by_id[representative_id]
    if cand.quality == 'REJECTED':
        raise ValueError(f'representative {representative_id} is REJECTED')
    return cand


def anchor_eligible(entity_kind, representative, identity_status, snap_km, is_canal=False):
    """Research-layer eligibility only. Never implies VERIFIED, never implies operational use."""
    if entity_kind != 'station' or representative is None or is_canal:
        return False
    if identity_status == 'UNRESOLVED_IDENTITY':
        return False
    if representative.quality == 'REJECTED':
        return False
    if snap_km is None or snap_km > SNAP_ELIGIBLE_KM:
        return False
    return True


# ----------------------------------------------------------------------------- pool loading
def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def load_pool():
    """All candidates with coordinates, keyed by stable id, from v5 / Zenodo 23497554 / GFZ / NMT."""
    pool = {}
    with open(V5, encoding='utf-8-sig') as f:
        for r in csv.DictReader(f):
            lat, lon = _f(r['lat']), _f(r['lon'])
            if lat is None or lon is None:
                continue
            cid = 'v5:' + r['location_id']
            pool[cid] = Candidate(cid, 'station_location_v5', r['location_id'], r['canonical_station'], lat, lon,
                                  r['coordinate_quality'] or 'UNKNOWN', r['review_state'], '',
                                  r.get('scope_source_ids', ''), r.get('scope_station_ids', ''))
    with open(ZEN_STATIONS, encoding='utf-8-sig') as f:
        for r in csv.DictReader(f):
            lat, lon = _f(r['lat']), _f(r['lon'])
            if lat is None or lon is None:
                continue
            cid = 'zen23497554:' + r['station']
            q = 'APPROXIMATE' if str(r['approximate_position']).lower() == 'true' else 'PENDING'
            pool[cid] = Candidate(cid, 'zenodo_23497554', r['station'], r['station'], lat, lon, q, '',
                                  r['coord_source'])
    with open(NMT_STATIONS, encoding='utf-8-sig') as f:
        for r in csv.DictReader(f):
            lat, lon = _f(r['lat_wgs84_approx']), _f(r['lon_wgs84_approx'])
            if lat is None or lon is None:
                continue
            cid = 'nmt:' + r['doc_code']
            pool[cid] = Candidate(cid, 'nammangthit_siwrp', r['doc_code'], r['name'], lat, lon, 'APPROXIMATE', '',
                                  r['coordinate_status'])
    # GFZ Son Doc: coordinate published in the dataset description, recorded in the staged profile
    gfz_profile = ROOT / 'data/staging/sondoc_20261203/sondoc_profile.json'
    if gfz_profile.exists():
        meta = json.loads(gfz_profile.read_text(encoding='utf-8'))['coordinates_published']
        pool['gfz:SON_DOC'] = Candidate('gfz:SON_DOC', 'gfz_4_4_2024_004', 'SON_DOC', 'Sơn Đốc', float(meta['lat']),
                                        float(meta['lon']), 'PENDING', '', 'GFZ data description (DOI 10.5880/GFZ.4.4.2024.004)')
    return pool


def load_series():
    """Observation series that have NO coordinates (XMAN bulletin, SIWRR app) from the matrix, by stable id."""
    out = {}
    with open(MATRIX, encoding='utf-8-sig') as f:
        for r in csv.DictReader(f):
            if r['lat'] and r['lon']:
                continue
            src = r['source']
            if not (src.startswith('Vĩnh Long XMAN') or src.startswith('SIWRR app')):
                continue
            key = ('xman_vl' if src.startswith('Vĩnh Long') else 'siwrr_app') + ':' + r['name_as_in_source']
            out[key] = Series(key, r['canonical_group'], src, r['name_as_in_source'], r.get('chainage_km_source', ''))
    return out


# ----------------------------------------------------------------------------- sampling locations
def group_sampling_locations(points, merge_km=0.5):
    """points: dicts with lat, lon, side (RIVER/FIELD/None), code (documented sampling code or None).
    Locations merge only when side AND documented code are equal and they lie within merge_km; two different sides of
    the same gate or two documented sampling codes are never merged, however close they are."""
    groups = []
    for p in points:
        for g in groups:
            if g['side'] == p.get('side') and g['code'] == p.get('code') and \
                    haversine_km(g['lat'], g['lon'], p['lat'], p['lon']) <= merge_km:
                g['members'].append(p)
                break
        else:
            groups.append(dict(side=p.get('side'), code=p.get('code'), lat=p['lat'], lon=p['lon'], members=[p]))
    return groups
