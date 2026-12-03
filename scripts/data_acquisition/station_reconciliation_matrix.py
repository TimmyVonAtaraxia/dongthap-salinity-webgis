"""WP5: Station Reconciliation Matrix across every station/location table collected so far.

Only reads already-staged files (no new downloads). Rows are NOT merged just because names match:
each source row stays its own row; a `canonical_group` column links rows that plausibly refer to the
same physical place by normalized name, but the coordinate/chainage fields are kept per-source so a
conflict stays visible. Derived chainage is kept in its own column, never promoted over a source's own
value, and `verification_status` is never raised above PROVISIONAL by this script - verification is a
human/owner decision informed by this table, not an automated one.
"""
import csv
import math
import unicodedata
import re
from pathlib import Path


def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))

ROOT = Path(__file__).resolve().parents[2]
ST = ROOT / 'data/staging'
OUT = ROOT / 'outputs/data_acquisition_20261203/round5'

COLUMNS = ['canonical_group', 'source', 'name_as_in_source', 'alias_or_doc_code', 'river_branch_as_in_source', 'lat', 'lon', 'position_kind',
           'chainage_km_source', 'chainage_km_grit', 'spatial_discrepancy_km', 'active_period', 'verification_status', 'evidence', 'conflict_note', 'usability']


def norm(name):
    s = unicodedata.normalize('NFD', name.lower())
    s = ''.join(c for c in s if not unicodedata.combining(c)).replace('đ', 'd')
    return re.sub(r'[^a-z0-9]', '', s)


def read(path, **kw):
    return list(csv.DictReader(Path(path).open(encoding='utf-8-sig'), **kw))


def main():
    rows = []

    # 1. Zenodo 23497554 (34 stations, coordinates given, CC BY 4.0)
    for r in read(ST / 'research_20261203r5/zenodo_23497554/stations.csv'):
        rows.append({'source': 'Zenodo 23497554', 'name_as_in_source': r['station'], 'river_branch_as_in_source': r['river_system'], 'lat': r['lat'], 'lon': r['lon'],
                     'position_kind': 'station', 'active_period': '2016-12 to 2025-05 (dry seasons; most years are model-filled, not observed)',
                     'verification_status': 'PROVISIONAL', 'evidence': 'data/staging/research_20261203r5/zenodo_23497554/stations.csv',
                     'conflict_note': 'coordinate approximate' if r['approximate_position'] == 'True' else '',
                     'usability': 'observed values withheld by publisher; coordinate reference only'})

    # 2. SIWRR app (65 stations, no coordinates shown in app, classification from round 5)
    for r in read(OUT / 'siwrr_app_station_classification.csv'):
        rows.append({'source': 'SIWRR app (Thủy Lợi ĐBSCL V2)', 'name_as_in_source': r['station_name'], 'river_branch_as_in_source': '',
                     'position_kind': 'station (country: %s)' % r['country'], 'verification_status': 'PROVISIONAL',
                     'evidence': 'outputs/data_acquisition_20261203/round5/siwrr_app_station_classification.csv', 'conflict_note': r['note'],
                     'usability': 'app river filter has 13 named rivers but does not show a station\'s river on its own detail page (round 5 finding)'})

    # 3. XMAN bulletin positions (43 locations, distance from mouth, no coordinates)
    xman_seen = set()
    for r in read(ST / 'vinhlong_20261203/xman_period_max.csv'):
        key = (norm(r['station_name']), r['river'])
        if key in xman_seen:
            continue
        xman_seen.add(key)
        rows.append({'source': 'Vĩnh Long XMAN bulletin', 'name_as_in_source': r['station_name'], 'alias_or_doc_code': r.get('station_name_doc', ''),
                     'river_branch_as_in_source': r['river'], 'position_kind': 'bulletin position (no GPS)', 'chainage_km_source': r['distance_km_doc'],
                     'active_period': 'dry-season bulletins 2026', 'verification_status': 'PROVISIONAL',
                     'evidence': 'data/staging/vinhlong_20261203/xman_period_max.csv', 'usability': 'period-max candidate anchor; 0/43 have verified coordinates'})

    # 4. QĐ 1508/QĐ-UBND Trà Vinh, Appendix 4 (36 stations, river named, no coordinates)
    for r in read(ST / 'direct_20261203/qd1508_salinity_stations.csv'):
        rows.append({'source': 'QĐ 1508/QĐ-UBND Trà Vinh, PL4', 'name_as_in_source': r['name'], 'river_branch_as_in_source': r['river_in_appendix'],
                     'position_kind': r['place_text'], 'active_period': r['frequency'], 'verification_status': 'PROVISIONAL',
                     'evidence': 'data/staging/direct_20261203/qd1508_salinity_stations.csv (nguồn: %s, trang %s)' % (r['source'], r['source_page']),
                     'conflict_note': '', 'usability': 'coordinates not in the appendix; name/river only'})

    # 5. Bến Tre station-year panel (GitHub, 19 stations, coordinates)
    for r in read(OUT / 'bentre_panel_coordinates.csv'):
        rows.append({'source': 'Bến Tre station-year panel (GitHub)', 'name_as_in_source': r['stationName'], 'river_branch_as_in_source': r['River'],
                     'lat': r['latitude'], 'lon': r['longitude'], 'position_kind': 'station', 'active_period': '2005-2022',
                     'verification_status': 'PROVISIONAL', 'evidence': 'outputs/data_acquisition_20261203/round5/bentre_panel_coordinates.csv',
                     'usability': 'derived/aggregated panel, not the raw station record (round 4 finding)'})

    # 6. Nam Măng Thít (13 points, approximate coordinates derived from one named point)
    for r in read(ST / 'nammangthit_20261203/stations.csv'):
        rows.append({'source': 'Nam Măng Thít bulletins (SIWRP)', 'name_as_in_source': r['name'], 'alias_or_doc_code': r['doc_code'],
                     'river_branch_as_in_source': 'Măng Thít' if r['position_kind'] == 'river_mang_thit' else 'kênh/cống nội đồng',
                     'lat': r['lat_wgs84_approx'], 'lon': r['lon_wgs84_approx'], 'position_kind': r['position_kind'],
                     'verification_status': 'PROVISIONAL', 'conflict_note': r['coordinate_status'],
                     'evidence': 'data/staging/nammangthit_20261203/stations.csv',
                     'usability': 'main_river_anchor_eligible=%s' % r['main_river_anchor_eligible']})

    # 7. GFZ Sơn Đốc, Zenodo 23497554's own "Sơn Đốc" row, and the WebGIS station master's Sơn Đốc row (Zenodo 20003854-derived):
    # three published coordinates for one name. Distance is computed here (haversine), never hand-copied between write-ups.
    # Coordinates are read from the staged source files (never typed into this script).
    import json
    z23 = {r['station']: r for r in read(ST / 'research_20261203r5/zenodo_23497554/stations.csv')}['Sơn Đốc']
    son_doc_zenodo23497554 = (float(z23['lat']), float(z23['lon']))
    gfz_meta = json.loads((ST / 'sondoc_20261203/sondoc_profile.json').read_text(encoding='utf-8'))['coordinates_published']
    son_doc_gfz = (float(gfz_meta['lat']), float(gfz_meta['lon']))
    v5_son_doc = [r for r in read(ROOT / 'data/metadata/stations/station_location_v5_20261201/station_location_v5.csv')
                  if r['canonical_station'] == 'SON_DOC']
    son_doc_v5 = (float(v5_son_doc[0]['lat']), float(v5_son_doc[0]['lon']))
    d_gfz_z23 = haversine_km(*son_doc_gfz, *son_doc_zenodo23497554)
    d_gfz_v5 = haversine_km(*son_doc_gfz, *son_doc_v5)
    d_z23_v5 = haversine_km(*son_doc_zenodo23497554, *son_doc_v5)
    rows.append({'source': 'GFZ Sơn Đốc (DOI 10.5880/GFZ.4.4.2024.004)', 'name_as_in_source': 'Sơn Đốc', 'river_branch_as_in_source': 'Hàm Luông',
                 'lat': str(son_doc_gfz[0]), 'lon': str(son_doc_gfz[1]), 'position_kind': 'station', 'active_period': '1996-2016 (no overlap with 2021-2026 live data)',
                 'verification_status': 'PROVISIONAL', 'evidence': 'data/staging/sondoc_20261203/, data/research/source_discovery/new_data_search_20261029/gfz_apel_2024/',
                 'conflict_note': 'CONFLICT: %.2f km from Zenodo 23497554 "Sơn Đốc"; %.2f km from WebGIS station_location_v5 "SON_DOC" (Zenodo 20003854)' % (d_gfz_z23, d_gfz_v5),
                 'usability': 'CC BY 4.0, open'})
    print('Sơn Đốc pairwise distances (km): GFZ-Zenodo23497554=%.4f  GFZ-v5=%.4f  Zenodo23497554-v5=%.4f' % (d_gfz_z23, d_gfz_v5, d_z23_v5))

    # 8. BDJ static stations (89, 2 on a named river branch used elsewhere here)
    import pandas as pd  # local import: only this block needs the CSV engine
    bdj = pd.read_csv(ROOT / 'data/staging/research_20261203r5/bdj_e105314/file_919210.bin', sep=';')
    for station, g in bdj.groupby('Station'):
        g0 = g.iloc[0]
        rows.append({'source': 'BDJ e105314 (Zenodo 10043286)', 'name_as_in_source': 'Station %s' % station, 'river_branch_as_in_source': g0.Waterbody,
                     'lat': g0.Latitude, 'lon': g0.Longitude, 'position_kind': g0.Position, 'chainage_km_source': g0.Dist2mouth,
                     'active_period': '2018-12 to 2019-12 (single campaigns, not a continuous record)', 'verification_status': 'PROVISIONAL',
                     'evidence': 'data/staging/research_20261203r5/bdj_e105314/file_919210.bin', 'usability': 'CC0; campaign survey, not a fixed monitoring station'})

    # 9. WebGIS station master v5 (read-only; locked research asset, never edited by this script)
    for r in read(ROOT / 'data/metadata/stations/station_location_v5_20261201/station_location_v5.csv'):
        rows.append({'source': 'WebGIS station_location_v5 (locked)', 'name_as_in_source': r['canonical_station'], 'alias_or_doc_code': r['location_id'],
                     'lat': r['lat'], 'lon': r['lon'], 'position_kind': r['location_kind'], 'verification_status': r['review_state'] or 'PROVISIONAL',
                     'evidence': 'data/metadata/stations/station_location_v5_20261201/station_location_v5.csv (%s)' % r['location_id'],
                     'conflict_note': 'coordinate_quality=%s; link_status=%s' % (r['coordinate_quality'], r['link_status']),
                     'usability': 'research_use=%s; display_allowed=%s; anchor_eligibility=%s' % (r['research_use'], r['display_allowed'], r['anchor_eligibility'])})

    for r in rows:
        for c in COLUMNS:
            r.setdefault(c, '')
        r['canonical_group'] = norm(r['name_as_in_source'].split('(')[0].split(',')[0])

    out_path = OUT / 'station_reconciliation_matrix.csv'
    with out_path.open('w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        w.writeheader()
        w.writerows({c: r.get(c, '') for c in COLUMNS} for r in rows)

    groups = {}
    for r in rows:
        groups.setdefault(r['canonical_group'], set()).add(r['source'])
    shared = {g: s for g, s in groups.items() if len(s) > 1}
    print('total rows:', len(rows), '| sources:', len({r['source'] for r in rows}), '| canonical groups:', len(groups), '| groups seen in >1 source:', len(shared))
    for name in ('sondoc', 'binhdai', 'myhoa', 'huongmy'):
        hit = [r for r in rows if r['canonical_group'] == name]
        if hit:
            print('--', name, '--')
            for r in hit:
                print('  ', r['source'], '|', r['name_as_in_source'], '|', r.get('lat'), r.get('lon'), '|', r.get('conflict_note'))


if __name__ == '__main__':
    main()
