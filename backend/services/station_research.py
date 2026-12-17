"""Read-only research station catalogue, history and the Expanded interpolation layer.

Data come from the versioned, checksummed snapshot built by scripts/research/build_station_research_snapshot.py; no
database and no QA schema is read. Rights are enforced here: rows whose licence does not allow redistribution are
returned only when `internal` is true. STRICT and RESEARCH (spatial_simulation / daily_anchors) are not affected.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import math
import os
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from backend.paths import DATA_ROOT
from backend.domain import publication
from backend.services import research_forecast
from backend.services.spatial_simulation import _validate_thresholds
from backend.services.workspace import WorkspaceError

ROOT = DATA_ROOT
DEFAULT_DIR = ROOT / 'data/derived/station_research_v2_20261204'
CANONICAL_DIR = ROOT / 'data/derived/station_research_canonical'
CANONICAL_VERSION = 'STATION_RESEARCH_CANONICAL_20261210'
DEFAULT_SUPPLEMENT_DIR = ROOT / 'data/derived/ec_unified_20261210'
# Owner-approved coordinates for catalogue stations the locked snapshot has none for (APPROXIMATE, 10/12/2026).
# Rows still PENDING_OWNER_REVIEW in these files are ignored.
COORDINATE_OVERLAY_DIR = ROOT / 'data/metadata/stations/station_coordinate_candidates_20261210'
# Display-only streaks along the nearest OSM waterway for stations off the Tiền chainage (scripts/spatial/build_station_streaks.py).
STATION_STREAKS = ROOT / 'data/spatial/river_network/station_streaks_20261210/streaks.geojson'
DEFAULT_COORDINATE_OVERLAYS = tuple(COORDINATE_OVERLAY_DIR / name for name in ('candidates.csv', 'candidates_batch2.csv', 'candidates_batch3.csv'))

# Short display labels with diacritics for stations whose catalogue name is a long unaccented code; station_id stays the key.
# Full names and source spellings are kept in `source_name`. Check list: owner-supplied table of 10/12/2026.
DISPLAY_NAMES = {
    'BEN_PHA_TAN_PHU_XA_HOA_NGHIA_HUYEN_CHO_LACH_BEN_TRE': 'Bến phà Tân Phú',
    'HOA_NGHIA_BEN_PHA_TAN_PHU_72KM_CACH_SONG_TIEN_2KM': 'Hòa Nghĩa – Bến phà Tân Phú',
    'UBND_XA_XUAN_DONG_XA_XUAN_DONG_HUYEN_CHO_GAO': 'UBND xã Xuân Đông',
    'CONG_SO_1_XA_BINH_PHUC_NHUT_HUYEN_CHO_GAO': 'Cống số 1 Bình Phục Nhứt',
    'VAM_CAI_BE_THI_TRAN_CAI_BE_HUYEN_CAI_BE': 'Vàm Cái Bè',
    'VAM_TRA_TAN_XA_LONG_TRUNG_HUYEN_CAI_LAY': 'Vàm Trà Tân',
    'CAU_NOI_XA_BINH_DONG_THANH_PHO_GO_CONG': 'Cầu Nổi (Bình Đông, TP Gò Công)',
    'PHA_TAM_BINH_XA_TAM_BINH_HUYEN_CAI_LAY': 'Phà Tam Bình',
    'RACH_GAM_XA_KIM_SON_HUYEN_CHAU_THANH': 'Rạch Gầm',
    'VAM_BA_RAI_XA_HOI_XUAN_HUYEN_CAI_LAY': 'Vàm Ba Rài',
    'CAU_NOI_XA_BINH_DONG_THI_XA_GO_CONG': 'Cầu Nổi (Bình Đông, TX Gò Công)',
}
TYPES = {'at_07h': ('fixed_time_07h',), 'tidal_peak_am': ('tidal_peak_am',), 'tidal_peak_pm': ('tidal_peak_pm',),
         'daily_max_2peaks': ('tidal_peak_am', 'tidal_peak_pm'), 'max_to_morning': ('max_to_morning',), 'period_max': ('period_max',)}
METHODS = {'linear': 'Tuyến tính giữa hai neo kề nhau', 'log_linear': 'Log-tuyến tính (log10(g/L + 0,1)) giữa hai neo kề nhau',
           'nearest': 'Láng giềng gần nhất theo khoảng cách sông', 'river_idw': 'IDW theo khoảng cách sông, bậc 2',
           'euclid_idw': 'IDW theo khoảng cách chim bay, bậc 2'}
SUBSETS = ('all', 'benchmark')
LOG_C_G_L, TO_G_L, IDW_P, STEP_KM = 0.1, 0.0064, 2.0, 1.0
POLICY_LABEL = ('EXPANDED · lớp nghiên cứu: dùng cả tọa độ VERIFIED, APPROXIMATE, PENDING và liên kết sông tạm; '
                'chủ dự án duyệt cho nghiên cứu, không phải xác minh')


def _dir():
    configured = os.environ.get('WEBGIS_STATION_RESEARCH_DIR')
    if configured:
        return Path(configured)
    return CANONICAL_DIR if (CANONICAL_DIR / 'manifest.json').is_file() else DEFAULT_DIR


@lru_cache(maxsize=4)
def _load(folder, mtime):
    folder = Path(folder)
    try:
        manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
        raw = {}
        for name, digest in manifest['files'].items():
            data = (folder / name).read_bytes()
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f'checksum mismatch: {name}')
            raw[name] = data
        out = {name.split('.')[0]: json.loads(raw[name]) for name in raw if name.endswith('.json')}
        obs_reader = csv.reader(gzip.decompress(raw['observations.csv.gz']).decode('utf-8').splitlines())
        obs_header = next(obs_reader, None)
        rows = [dict(zip(obs_header, row)) for row in obs_reader] if obs_header else []
    except (OSError, KeyError, ValueError) as exc:
        raise WorkspaceError(503, dict(code='STATION_RESEARCH_SNAPSHOT_UNAVAILABLE', fallback='NONE', message=type(exc).__name__)) from exc
    by_unit = defaultdict(list)
    for row in rows:
        if not row.get('supplement') and row['source_dataset'] in publication.DATASET_OVERRIDES:
            row.update(rights_class='PUBLIC', rights_status=publication.DATASET_OVERRIDES[row['source_dataset']])
        by_unit[row['unit']].append(row)
    out['by_unit'] = dict(by_unit)
    out['stations'] = {s['station_id']: s for s in out['catalog']['stations']}
    for sid, label in DISPLAY_NAMES.items():
        if sid in out['stations']:
            out['stations'][sid]['source_name'] = out['stations'][sid]['name']
            out['stations'][sid]['name'] = label
    for unit, station in out['stations'].items():
        station['public_rows'] = sum(publication.observation_is_public(r) for r in by_unit.get(unit, []))
        for series in station.get('series', []):
            series['display_public']=publication.observation_is_public(series)
            if not series.get('supplement') and series['source_dataset'] in publication.DATASET_OVERRIDES:
                series.update(rights_class='PUBLIC', rights_status=publication.DATASET_OVERRIDES[series['source_dataset']])
    for series in out.get('series', []):
        if series['id'] in publication.SERIES_OVERRIDES:
            series.update(rights_class='PUBLIC', rights_status=publication.SERIES_OVERRIDES[series['id']])
    out['manifest'] = manifest
    if manifest.get('version') == CANONICAL_VERSION:
        out['supplement_manifest'] = manifest.get('supplement_manifest')
        if manifest.get('coordinate_overlay') is not None:
            out['coordinate_overlay'] = manifest['coordinate_overlay']
        base_meta = out.pop('base_meta', {})
        base_by_unit = {}
        for unit, unit_rows in by_unit.items():
            kept = [r for r in unit_rows if not r.get('supplement')]
            if kept:
                base_by_unit[unit] = kept
        base_stations = {}
        for sid in base_meta.get('base_station_ids', ()):
            raw_station = base_meta['base_stations'][sid]
            s = json.loads(json.dumps(raw_station))
            if sid in DISPLAY_NAMES:
                s['source_name'] = s['name']
                s['name'] = DISPLAY_NAMES[sid]
            s['public_rows'] = sum(publication.observation_is_public(r) for r in base_by_unit.get(sid, []))
            for series in s.get('series', []):
                series['display_public'] = publication.observation_is_public(series)
                if series['source_dataset'] in publication.DATASET_OVERRIDES:
                    series.update(rights_class='PUBLIC', rights_status=publication.DATASET_OVERRIDES[series['source_dataset']])
            base_stations[sid] = s
        base_catalog = dict(out['catalog'], version=base_meta.get('base_version', out['catalog']['version']),
                            stations=list(base_stations.values()))
        base_view = {k: v for k, v in out.items() if k not in ('supplement_manifest', 'coordinate_overlay')}
        base_view.update(catalog=base_catalog, stations=base_stations, by_unit=base_by_unit)
        out['_base_view'] = base_view
    return out


def _supplement_dir():
    value = os.environ.get('WEBGIS_STAGING_SUPPLEMENT_DIR')
    if value == '':
        return None   # explicitly disabled
    if value:
        return Path(value)
    # A custom snapshot (tests, other builds) gets no supplement unless named;
    # an explicit path to the default snapshot still reads the canonical warehouse.
    configured = os.environ.get('WEBGIS_STATION_RESEARCH_DIR')
    return None if configured and Path(configured).resolve() != DEFAULT_DIR.resolve() else DEFAULT_SUPPLEMENT_DIR


@lru_cache(maxsize=4)
def _load_supplement(folder, mtime):
    """Internal-only new observations from the canonical native-unit warehouse. Checksummed.

    Rows keep their own source_dataset and statistic, carry `supplement='1'`, and are never interpolation anchors.
    A missing folder means no supplement; a checksum mismatch is an error (no silent partial load).
    """
    folder = Path(folder)
    manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
    raw = {}
    for name, digest in manifest['files'].items():
        data = (folder / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise WorkspaceError(503, dict(code='STAGING_SUPPLEMENT_CHECKSUM', fallback='NONE', message=name))
        raw[name] = data
    if manifest.get('version') == 'ec_unified_20261210':
        rows = [r for r in csv.DictReader(raw['ec_unified.csv'].decode('utf-8').splitlines())
                if r['record_origin'] != 'base_snapshot']
        # Preserve non-salinity app context (water level and pH) from the existing
        # checksummed sidecar. The canonical warehouse itself contains salinity/EC only.
        legacy = ROOT / 'data/derived/staging_supplement_20261210'
        legacy_manifest = json.loads((legacy / 'manifest.json').read_text(encoding='utf-8'))
        payload = (legacy / 'observations.csv').read_bytes()
        if hashlib.sha256(payload).hexdigest() != legacy_manifest['files']['observations.csv']:
            raise WorkspaceError(503, dict(code='STAGING_SUPPLEMENT_CHECKSUM', fallback='NONE'))
        rows.extend(r for r in csv.DictReader(payload.decode('utf-8').splitlines()) if r['parameter'] != 'salinity')
    else:  # custom legacy supplement used by existing research snapshots and tests
        rows = list(csv.DictReader(raw['observations.csv'].decode('utf-8').splitlines()))
    for row in rows:
        row['supplement'] = '1'
        row['rights_class'] = 'INTERNAL'
    return dict(rows=rows, stations=json.loads(raw['stations.json']), manifest=manifest)


def _merge_supplement(base, supplement):
    out = dict(base)
    by_unit = {unit: list(rows) for unit, rows in base['by_unit'].items()}
    stations = {sid: dict(s) for sid, s in base['stations'].items()}
    added = defaultdict(list)
    for row in supplement['rows']:
        added[row['unit']].append(row)
    for station in supplement['stations']:
        stations.setdefault(station['station_id'], dict(station))
    for unit, rows in added.items():
        if unit not in stations:
            continue
        by_unit.setdefault(unit, []).extend(rows)
        s = stations[unit]
        if not s.get('supplement'):
            series = list(s.get('series') or [])
            grouped = defaultdict(list)
            for r in rows:
                grouped[(r['source_dataset'], r['statistic'], r['parameter_family'])].append(r['day'])
            for (ds, stat, fam), days in sorted(grouped.items()):
                series.append(dict(source_dataset=ds, parameter_family=fam, statistic=stat, rights_status='internal only',
                                   rights_class='INTERNAL', rows=len(days), first=min(days), last=max(days), days=len(set(days)),
                                   display_public=False, supplement=True))
            all_days = {r['day'] for r in by_unit[unit]}
            s.update(series=series, rows=len(by_unit[unit]), days=len(all_days), first=min(all_days), last=max(all_days),
                     supplement_rows=len(rows))
    out.update(by_unit=by_unit, stations=stations, supplement_manifest=supplement['manifest'])
    return out


def _overlay_paths():
    value = os.environ.get('WEBGIS_COORDINATE_OVERLAY')
    if value == '':
        return ()   # explicitly disabled
    if value:
        return tuple(Path(v) for v in value.split(os.pathsep))
    configured = os.environ.get('WEBGIS_STATION_RESEARCH_DIR')
    return () if configured and Path(configured).resolve() != DEFAULT_DIR.resolve() else DEFAULT_COORDINATE_OVERLAYS


def _apply_coordinate_overlay(data, paths):
    """Place catalogue stations that have no snapshot coordinate at an owner-approved point.

    Only rows with review_state OWNER_APPROVED are used, and a snapshot coordinate is never replaced. The point is for
    the catalogue and the station markers only: interpolation anchors, chainage and Expanded eligibility come from the
    locked snapshot (base_snapshot) and do not change.

    DISPLAY_ONLY points (a market, commune centre or office, not the measuring point) go to `display_location`, never
    to `location`, so every distance, chainage, nearest-cell or "has a position" computation that reads `location`
    leaves them out. Only the map draws them, with their own marker.
    """
    rows = [r for path in paths for r in csv.DictReader(Path(path).read_text(encoding='utf-8').splitlines())]
    stations = dict(data['stations'])
    applied = []
    for r in rows:
        station = stations.get(r['station_id'])
        if r['review_state'] != 'OWNER_APPROVED' or station is None or station.get('location') or station.get('display_location'):
            continue
        station = dict(station)
        key = 'display_location' if r['coordinate_quality'] == 'DISPLAY_ONLY' else 'location'
        station[key] = dict(candidate_id=r['candidate_id'], lat=float(r['lat']), lon=float(r['lon']),
                                   coordinate_quality=r['coordinate_quality'], location_kind=r['evidence'],
                                   original_review_state=r['review_state'], link_status='NONE', source=r['source'],
                                   basis=('vị trí chỉ để hiển thị (chợ, tâm xã hoặc văn phòng), không phải điểm đo; không dùng tính khoảng cách' if key == 'display_location'
                                          else 'tọa độ ứng viên chủ dự án duyệt 10/12/2026; không phải mốc nội suy'),
                                   province=r['province'], boundary_km=float(r['boundary_km']), overlay=True)
        expanded = dict(station.get('expanded') or {})
        reasons = [x for x in expanded.get('reasons', []) if x != 'NO_COORDINATE']
        expanded.update(eligible=False, reasons=reasons + ['DISPLAY_ONLY_POSITION' if key == 'display_location' else 'COORDINATE_NOT_IN_SNAPSHOT'])
        station['expanded'] = expanded
        stations[r['station_id']] = station
        applied.append(r['station_id'])
    return dict(data, stations=stations, coordinate_overlay=dict(files=[Path(p).name for p in paths], stations=sorted(applied)))


@lru_cache(maxsize=4)
def _combined(folder, mtime, supplement_folder, supplement_mtime, overlay='', overlay_mtime=0):
    data = _load(folder, mtime)
    if supplement_folder:
        data = _merge_supplement(data, _load_supplement(supplement_folder, supplement_mtime))
    return _apply_coordinate_overlay(data, overlay.split('|')) if overlay else data


def _base_key():
    folder = _dir()
    try:
        mtime = max(p.stat().st_mtime_ns for p in folder.iterdir())
    except (OSError, ValueError) as exc:
        raise WorkspaceError(503, dict(code='STATION_RESEARCH_SNAPSHOT_UNAVAILABLE', fallback='NONE', message=type(exc).__name__)) from exc
    return folder, mtime


def base_snapshot():
    """Checksummed research snapshot only. Models, interpolation and map layers use this, never the staging supplement."""
    folder, mtime = _base_key()
    data = _load(str(folder), mtime)
    return data.get('_base_view', data)


def snapshot():
    """Canonical pre-compiled research bundle, or legacy base + supplement + overlay when overridden."""
    folder, mtime = _base_key()
    data = _load(str(folder), mtime)
    if (
        data['manifest'].get('version') == CANONICAL_VERSION
        and os.environ.get('WEBGIS_STAGING_SUPPLEMENT_DIR') is None
        and os.environ.get('WEBGIS_COORDINATE_OVERLAY') is None
    ):
        return data
    if data['manifest'].get('version') == CANONICAL_VERSION:
        folder = DEFAULT_DIR
        mtime = max(p.stat().st_mtime_ns for p in folder.iterdir())
    sup = _supplement_dir()
    sup_mtime = 0
    if sup is not None and (sup / 'manifest.json').is_file():
        sup_mtime = max(p.stat().st_mtime_ns for p in sup.iterdir())
    else:
        sup = None
    overlays = [p for p in _overlay_paths() if p.is_file()]
    overlay_mtime = max((p.stat().st_mtime_ns for p in overlays), default=0)
    return _combined(str(folder), mtime, str(sup) if sup else '', sup_mtime,
                     '|'.join(str(p) for p in overlays), overlay_mtime)


# ------------------------------------------------------------------ catalogue and history
@lru_cache(maxsize=2)
def _streaks(path=STATION_STREAKS):
    if not path.is_file():
        return {}
    features = json.loads(path.read_text(encoding='utf-8'))['features']
    return {f['properties']['station']: dict(coordinates=f['geometry']['coordinates'], station_fraction=f['properties']['station_fraction'],
                                             waterway=f['properties']['waterway'], waterway_name=f['properties']['name'])
            for f in features}


INTRADAY_2H_STATIONS = frozenset(('VAM_KENH', 'HOA_BINH', 'AN_DINH'))


def _readiness_sets() -> tuple[frozenset[str], frozenset[str]]:
    rf_direct_ids: frozenset[str] = frozenset()
    try:
        from backend.services import trained_daily
        td = trained_daily.bundle()
        if td:
            rf_direct_ids = frozenset(
                r['station_id'] for r in td['future'].get('records', [])
                if r.get('family') == 'RF' and r.get('target_type') in ('h07', 'peak2')
            )
    except Exception:
        pass
    return rf_direct_ids, INTRADAY_2H_STATIONS


def station_readiness_flags(station: dict, rf_ids: frozenset[str], intraday_ids: frozenset[str]) -> dict:
    sid = station['station_id']
    has_rf = sid in rf_ids
    has_intraday_2h = sid in intraday_ids
    last_day = str(station.get('last') or '')
    days = int(station.get('days') or 0)
    branch = station.get('branch') or ''
    ready = has_intraday_2h or (
        not station.get('supplement')
        and has_rf
        and days >= 200
        and (last_day >= '2026-08-01' or (branch == 'Sông Tiền' and last_day >= '2026-07-01' and days >= 500))
    )
    return {'has_rf': has_rf, 'has_intraday_2h': has_intraday_2h, 'presentation_ready': ready}


def catalog(internal):
    from backend.services.station_page import live_station_meta  # station_page imports this module
    data = snapshot()
    stations = []
    streaks = _streaks()
    rf_ids, intraday_ids = _readiness_sets()
    for s in data['stations'].values():
        item = dict(s)
        # A streak is drawn only around a station with an approved `location` and no Tiền chainage, coloured with that
        # station's own value; it never carries a value between stations.
        if item.get('location') and item.get('chainage_km') is None and item['station_id'] in streaks:
            item['streak'] = streaks[item['station_id']]
        item['history_access'] = 'PUBLIC' if s['public_rows'] == s['rows'] else ('PARTLY_PUBLIC' if s['public_rows'] else 'INTERNAL')
        # newest measured day includes the live store, as the station page already does
        live_last = live_station_meta(item['station_id'])[1]
        if live_last and live_last > str(item.get('last') or ''):
            item['last'] = live_last
        item.update(station_readiness_flags(item, rf_ids, intraday_ids))
        stations.append(item)
    systems = {k: dict(label=v['label'], anchors=v['anchors']) for k, v in data['systems'].items()}
    return dict(version=data['catalog']['version'], stations=stations, systems=systems, citations=data['catalog']['citations'],
                excluded_datasets=data['catalog']['excluded_datasets'], internal_access=internal, methods=METHODS,
                source_chainage=data['catalog'].get('source_chainage'), province_rule=data['catalog'].get('province_rule'))


def _number(text):
    try:
        value = float(text)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def history(station_id, internal, source=None, parameter=None, statistic=None, date_from=None, date_to=None, depth_m=None,
            quality=None, offset=0, limit=500):
    data = snapshot()
    if station_id not in data['stations']:
        raise WorkspaceError(404, 'Không có trạm này trong danh mục nghiên cứu.')
    rows = data['by_unit'].get(station_id, [])
    matches = [r for r in rows
               if (not source or r['source_dataset'] == source) and (not parameter or r['parameter'] == parameter)
               and (not statistic or r['statistic'] == statistic) and (not date_from or r['day'] >= date_from)
               and (not date_to or r['day'] <= date_to) and (depth_m is None or _number(r['depth_m']) == depth_m)
               and (not quality or r['quality_flag'] == quality)]
    allowed = matches if internal else [r for r in matches if publication.observation_is_public(r)]
    allowed = sorted(allowed, key=lambda r: (r['day'], r['observation_time_local'], r['statistic']))
    keys = ('day', 'observation_time_local', 'period_start', 'period_end', 'statistic', 'parameter', 'parameter_family', 'value_native', 'unit_native',
            'value_ec_mS_m_in_ec_unified', 'depth_m', 'source_dataset', 'source_station_id', 'quality_flag', 'rights_status')
    items = [{k: (_number(r[k]) if k in ('value_native', 'value_ec_mS_m_in_ec_unified', 'depth_m') else r[k]) for k in keys} for r in allowed[offset:offset + limit]]
    provenance = ('source_app', 'source_file', 'source_ref', 'evidence_ref', 'captured_at_local', 'extraction_method', 'time_precision',
                  'region_scope', 'mapping_status', 'duplicate_class', 'comparable_statistics', 'comparable_value', 'value_note')
    for item, r in zip(items, allowed[offset:offset + limit]):
        # EC column: measured EC or EC converted from salinity g/L (÷ 0.0064); never shown as the same thing
        item['ec_kind'] = r.get('ec_kind') or ('MEASURED_EC' if r['parameter'] == 'EC' else 'CONVERTED_FROM_SALINITY' if r['parameter'] == 'salinity' else None)
        if r.get('supplement'):   # staging supplement keeps its app/bulletin provenance on every row
            item.update({k: r.get(k) or None for k in (*provenance, 'source_references', 'sample_count', 'coverage_hours')},
                        ec_mS_m=_number(r.get('ec_mS_m')), salinity_g_L=_number(r.get('salinity_g_L')), supplement=True)
    facets = {name: sorted({r[column] for r in (rows if internal else [x for x in rows if publication.observation_is_public(x)])})
              for name, column in (('sources', 'source_dataset'), ('statistics', 'statistic'), ('parameters', 'parameter'), ('qualities', 'quality_flag'))}
    return dict(station_id=station_id, total=len(allowed), offset=offset, items=items, withheld_rows=len(matches) - len(allowed),
                withheld_reason=None if len(matches) == len(allowed) else 'Nguồn chưa có quyền công bố; chỉ xem trong phạm vi nghiên cứu nội bộ.',
                facets=facets, citations={k: v for k, v in data['catalog']['citations'].items() if any(i['source_dataset'] == k for i in items)})


def sources():
    """Per source of the research catalogue: what exists and who may see its values. Metadata and counts only."""
    data = snapshot()
    found = {}
    for unit, rows in data['by_unit'].items():
        for r in rows:
            item = found.setdefault(r['source_dataset'], dict(source_dataset=r['source_dataset'], rows=0, stations=set(), first=r['day'], last=r['day'],
                                                              statistics=set(), rights_status=r['rights_status'], public=publication.observation_is_public(r)))
            item['rows'] += 1
            item['stations'].add(unit)
            item['statistics'].add(r['statistic'])
            item['first'], item['last'] = min(item['first'], r['day']), max(item['last'], r['day'])
    items = [dict(v, stations=len(v['stations']), statistics=sorted(v['statistics'])) for v in found.values()]
    return dict(items=sorted(items, key=lambda v: v['source_dataset']), citations=data['catalog']['citations'])


def surveys():
    return dict(items=snapshot()['surveys'], note='Điểm khảo sát theo đợt, không phải trạm quan trắc cố định.')


def points():
    return dict(items=snapshot()['points'], note='Vị trí trạm đo, vị trí đại diện, ô mô hình và tái phân tích được ghi theo cột kind; không kèm giá trị.')


def benchmark():
    return snapshot()['benchmark']


def app_evaluation(station_id, internal):
    """Historical out-of-training predictions; never observations or serving forecasts."""
    if not internal:
        raise WorkspaceError(403, 'Chỉ nhân viên được xem đánh giá từ dữ liệu app nội bộ.')
    folder = ROOT / 'outputs/daily_research/app_salinity_20261210'
    try:
        manifest = json.loads((folder / 'manifest.json').read_text(encoding='utf-8'))
        for name in ('predictions.csv', 'metrics.csv', 'selection.json'):
            if hashlib.sha256((folder / name).read_bytes()).hexdigest() != manifest['files'][name]:
                raise ValueError('checksum mismatch: ' + name)
        with (folder / 'predictions.csv').open(encoding='utf-8', newline='') as stream:
            predictions = [r for r in csv.DictReader(stream) if r['station'] == station_id]
        with (folder / 'metrics.csv').open(encoding='utf-8', newline='') as stream:
            metrics = [r for r in csv.DictReader(stream) if r['station'] == station_id and r['split'] == 'test']
    except (OSError, ValueError, KeyError) as exc:
        raise WorkspaceError(503, dict(code='APP_EVALUATION_UNAVAILABLE', fallback='NONE')) from exc
    return dict(station_id=station_id, predictions=predictions, metrics=metrics,
                kind='HISTORICAL_PREDICTION', evaluation_scope='OUT_OF_TRAINING_TEST',
                note='Dự đoán hồi cứu ngoài tập học; observed là quan trắc app riêng, không phải giá trị mô hình.')


# ------------------------------------------------------------------ time series (Son Doc drivers and representative points)
def series_catalog(internal):
    items = [dict({k: v for k, v in s.items() if k != 'file'}, accessible=internal or s['rights_class'] == 'PUBLIC') for s in snapshot().get('series', [])]
    return dict(items=items, note='Mỗi chuỗi giữ tần suất gốc; giờ địa phương UTC+7 trừ khi ghi khác.')


def series_data(series_id, internal, date_from=None, date_to=None, max_points=6000):
    data = snapshot()
    meta = next((s for s in data.get('series', []) if s['id'] == series_id), None)
    if meta is None:
        raise WorkspaceError(404, 'Không có chuỗi này.')
    head = {k: v for k, v in meta.items() if k != 'file'}
    if meta['rights_class'] != 'PUBLIC' and not internal:
        return dict(head, points=[], withheld=True, reason='Nguồn chưa có quyền công bố; chỉ xem trong phạm vi nghiên cứu nội bộ.')
    # Re-check the bytes actually read: the snapshot cache is keyed by mtime, and a rewrite inside one
    # file-clock tick (~15.6 ms on Windows) keeps the old key, so the check in _load alone is not enough.
    raw = (_dir() / meta['file']).read_bytes()
    digest = data.get('manifest', {}).get('files', {}).get(meta['file'])
    if digest is None or hashlib.sha256(raw).hexdigest() != digest:
        raise WorkspaceError(503, dict(code='STATION_RESEARCH_SERIES_CHECKSUM', fallback='NONE', message=series_id))
    text = gzip.decompress(raw).decode('utf-8').splitlines()[1:]
    points = []
    for line in text:
        stamp, value = line.split(',')
        day = stamp[:10]
        if (not date_from or day >= date_from) and (not date_to or day <= date_to):
            points.append([stamp, float(value)])
    resolution = meta['resolution']
    if len(points) > max_points and resolution == 'hourly':
        days = defaultdict(list)
        for stamp, value in points:
            days[stamp[:10]].append(value)
        points = [[day, round(sum(v) / len(v), 4)] for day, v in sorted(days.items())]
        resolution = 'daily_mean'
    return dict(head, resolution=resolution, points=points, withheld=False)


# ------------------------------------------------------------------ Expanded layer
def _check(observation_type, subset, method='linear'):
    if observation_type not in TYPES:
        raise WorkspaceError(422, f'observation_type must be one of {sorted(TYPES)}.')
    if subset not in SUBSETS:
        raise WorkspaceError(422, f'subset must be one of {list(SUBSETS)}.')
    if method not in METHODS:
        raise WorkspaceError(422, f'method must be one of {sorted(METHODS)}.')


def _row_ec(row, observation_type):
    ec = _number(row.get('value_ec_mS_m_in_ec_unified'))
    # GFZ's existing two-hourly 07h sample may be shown as an explicitly estimated EC,
    # using the same documented conversion as bulletin salinity. No other hour is substituted.
    exact07 = (observation_type == 'at_07h' and row.get('statistic') == 'instantaneous_2hourly'
               and row.get('source_dataset') == 'gfz_4_4_2024_004'
               and row.get('observation_time_local') in ('07:00', '07:00:00'))
    if exact07 and ec is None and row.get('unit_native') == 'g/L':
        native = _number(row.get('value_native'))
        ec = native / TO_G_L if native is not None and native >= 0 else None
    return ec, 'fixed_time_07h' if exact07 else row.get('statistic')


def _daily_values(data, observation_type):
    """{day: {station: (ec, public)}}: one value per station and day; the two-peak maximum needs both peaks."""
    wanted = TYPES[observation_type]
    result = defaultdict(dict)
    for unit, rows in data['by_unit'].items():
        per_day = defaultdict(lambda: defaultdict(list))
        public = defaultdict(lambda: True)
        for r in rows:
            if r.get('supplement'):
                continue   # staging supplement is display-only: never an interpolation anchor
            ec, statistic = _row_ec(r, observation_type)
            if statistic in wanted and ec is not None:
                per_day[r['day']][statistic].append(ec)
                public[r['day']] &= publication.observation_is_public(r)
        for day, found in per_day.items():
            if len(found) == len(wanted):
                means = [sum(v) / len(v) for v in found.values()]
                result[day][unit] = (max(means), public[day])
    return result


LIVE_SOURCE = 'tiengiang_live_2026_27'
LIVE_SOURCE_LABEL = 'Bản tin mặn Tiền Giang'
STALE_AFTER_HOURS = 36


def _with_live(data):
    """Snapshot plus the scraped bulletin readings (data/live), for the map only.

    Research, evaluation and model code keep reading the frozen snapshot. A snapshot reading wins over a
    live one for the same station, day and statistic.
    """
    from backend.services import station_page  # station_page imports this module

    by_unit, changed = dict(data['by_unit']), False
    for unit in data['stations']:
        live = station_page._live_salinity_rows(unit)
        if not live:
            continue
        held = {(r['day'], r.get('statistic')) for r in by_unit.get(unit, [])
                if not r.get('supplement') and _number(r.get('value_ec_mS_m_in_ec_unified')) is not None}
        fresh = [dict(r, parameter_family='SALINITY') for r in live if (r['day'], r['statistic']) not in held]
        if fresh:
            by_unit[unit], changed = [*by_unit.get(unit, []), *fresh], True
    if not changed:
        return data
    citations = {**data['catalog'].get('citations', {}), LIVE_SOURCE: LIVE_SOURCE_LABEL}
    return dict(data, by_unit=by_unit, catalog=dict(data['catalog'], citations=citations))


def data_freshness(now=None):
    """Newest scraped 07h reading, how many stations reported it, and whether collection has stopped."""
    from backend.services import scrape_scheduler, station_page

    data = base_snapshot()
    latest, stations = '', set()
    collected_timestamps: list[str] = []
    for unit in data['stations']:
        for r in station_page._live_salinity_rows(unit):
            ret = r.get('retrieved_at_utc')
            if ret:
                collected_timestamps.append(ret)
            if r['statistic'] != 'fixed_time_07h' or r['day'] < latest:
                continue
            if r['day'] > latest:
                latest, stations = r['day'], set()
            stations.add(unit)
    sched = scrape_scheduler.scheduler_status()
    last_run = sched.get('last_run')
    collected_at_utc = max(collected_timestamps) if collected_timestamps else (
        last_run.get('finished_at_utc') if last_run and last_run.get('status') == 'SUCCESS' else None
    )
    if not latest:
        return dict(
            date=None, time=None, stations=0, source=LIVE_SOURCE_LABEL,
            hours_since=None, stale=True,
            collected_at_utc=collected_at_utc,
            next_run_at_vn=sched.get('next_run_at_vn'),
            last_run_status=last_run.get('status') if last_run else None,
        )
    now = now or datetime.now(timezone(timedelta(hours=7)))
    hours = (now - datetime.fromisoformat(f'{latest}T07:00:00+07:00')).total_seconds() / 3600
    return dict(
        date=latest, time='07:00', stations=len(stations), source=LIVE_SOURCE_LABEL,
        hours_since=round(hours, 1), stale=hours > STALE_AFTER_HOURS,
        collected_at_utc=collected_at_utc,
        next_run_at_vn=sched.get('next_run_at_vn'),
        last_run_status=last_run.get('status') if last_run else None,
    )


def _is_anchor(station, subset):
    e = station['expanded']
    return e['eligible'] and (subset == 'all' or e['in_benchmark'])


def _anchor_count(data, day_values, subset):
    counts = defaultdict(int)
    for unit in day_values:
        s = data['stations'].get(unit)
        if s and _is_anchor(s, subset):
            counts[s['river_system']] += 1
    return max(counts.values(), default=0)


def expanded_dates(observation_type='daily_max_2peaks', subset='all'):
    _check(observation_type, subset)
    data = base_snapshot()
    values = _daily_values(data, observation_type)
    items = sorted(values)
    public = {d: {u: v for u, v in values[d].items() if v[1]} for d in items}
    return dict(items=items, anchor_counts={d: _anchor_count(data, values[d], subset) for d in items},
                public_anchor_counts={d: _anchor_count(data, public[d], subset) for d in items},
                observed_station_counts={d: len(values[d]) for d in items}, observation_type=observation_type, anchor_policy='EXPANDED', subset=subset)


def _haversine(a, b):
    p1, p2 = math.radians(a[1]), math.radians(b[1])
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(b[0] - a[0]) / 2) ** 2
    return 6371.0088 * 2 * math.asin(min(1.0, math.sqrt(h)))


def _idw(distances, values):
    exact = [v for d, v in zip(distances, values) if d < 1e-9]
    if exact:
        return sum(exact) / len(exact)
    weights = [d ** -IDW_P for d in distances]
    return sum(w * v for w, v in zip(weights, values)) / sum(weights)


def estimate(method, x, xy, left, right, anchors):
    """EC (mS/m) at chainage x / coordinate xy between the adjacent anchors left and right."""
    if method == 'nearest':
        return (left if x - left['chainage_km'] <= right['chainage_km'] - x else right)['ec_mS_m']
    if method == 'river_idw':
        return _idw([abs(x - a['chainage_km']) for a in anchors], [a['ec_mS_m'] for a in anchors])
    if method == 'euclid_idw':
        return _idw([_haversine(xy, a['coordinate']) for a in anchors], [a['ec_mS_m'] for a in anchors])
    f = (x - left['chainage_km']) / (right['chainage_km'] - left['chainage_km'])
    va, vb = left['ec_mS_m'], right['ec_mS_m']
    if method == 'linear':
        return va + f * (vb - va)
    a, b = (math.log10(v * TO_G_L + LOG_C_G_L) for v in (va, vb))
    return max(0.0, (10 ** (a + f * (b - a)) - LOG_C_G_L) / TO_G_L)


def _pieces(geometry):
    """(fraction, [p0, p1]) pieces of about STEP_KM along a path."""
    legs = [_haversine(a, b) for a, b in zip(geometry, geometry[1:])]
    total = sum(legs) or 1e-9
    n = max(1, math.ceil(total / STEP_KM))

    def at(distance):
        run = 0.0
        for (a, b), leg in zip(zip(geometry, geometry[1:]), legs):
            if run + leg >= distance and leg > 0:
                t = (distance - run) / leg
                return [a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])]
            run += leg
        return list(geometry[-1])

    cuts = [total * i / n for i in range(n + 1)]
    run, verts = 0.0, [0.0]
    for leg in legs:
        run += leg
        verts.append(run)
    for start, end in zip(cuts, cuts[1:]):
        inner = [list(p) for p, d in zip(geometry, verts) if start < d < end]
        yield (start + end) / 2 / total, [[round(c, 6) for c in p] for p in [at(start), *inner, at(end)]]


def expanded_frame(day, observation_type='daily_max_2peaks', method='linear', subset='all', internal=False,
                   open_below_ec=120.0, close_above_ec=150.0, values=None, data=None):
    """values: optional {station: (ec, public, basis)} replacing the observations of that day (basis OBSERVED or MODEL)."""
    try:
        if date.fromisoformat(day).isoformat() != day:
            raise ValueError
    except (TypeError, ValueError) as exc:
        raise WorkspaceError(422, 'date must be YYYY-MM-DD with a valid calendar date.') from exc
    _check(observation_type, subset, method)
    _validate_thresholds(open_below_ec, close_above_ec)
    data = data or base_snapshot()
    if values is None:
        values = {u: (ec, public, 'OBSERVED') for u, (ec, public) in _daily_values(data, observation_type).get(day, {}).items()}
    day_values = values
    withheld = not internal and any(not v[1] for v in day_values.values())
    observations, by_system = [], defaultdict(list)
    for unit, (ec, public, basis) in sorted(day_values.items()):
        s = data['stations'].get(unit)
        if not s:
            continue
        loc = s['location']
        anchor = _is_anchor(s, subset)
        shown = ec if internal or public else None
        record = dict(station=unit, name=s['name'], value_basis=basis, observation_date=day, observation_type=observation_type, ec_mS_m=shown, value_withheld=shown is None,
                      coordinate=[loc['lon'], loc['lat']] if loc else None, coordinate_quality=loc['coordinate_quality'] if loc else None,
                      policy_tier='EXPANDED' if anchor else None, is_anchor=anchor, river_system=s['river_system'], chainage_km=s['chainage_km'],
                      anchor_exclusion_reason=None if anchor else (s['expanded']['reasons'][0] if s['expanded']['reasons'] else 'NOT_IN_BENCHMARK_SUBSET'),
                      converted_from_g_l=True, source_ids=[], source_rows=[])
        source_rows = [r for r in data['by_unit'].get(unit, []) if r['day'] == day and not r.get('supplement')
                       and _row_ec(r, observation_type)[1] in TYPES[observation_type]
                       and _row_ec(r, observation_type)[0] is not None] if basis == 'OBSERVED' else []
        record.update(source_ids=sorted({r['source_dataset'] for r in source_rows}),
                      source_labels=sorted({str(data['catalog'].get('citations', {}).get(r['source_dataset'], r['source_dataset'])) for r in source_rows}),
                      converted_from_g_l=any(r.get('parameter_family', '').startswith('SALINITY') for r in source_rows) if source_rows else basis == 'MODEL',
                      observation_time_local='07:00' if observation_type == 'at_07h' else None)
        observations.append(record)
        if anchor:
            by_system[s['river_system']].append(dict(station=unit, chainage_km=s['chainage_km'], ec_mS_m=ec, public=public, coordinate=record['coordinate'],
                                                     coordinate_quality=record['coordinate_quality'], in_benchmark=s['expanded']['in_benchmark'],
                                                     braid_parallel=s['expanded']['braid_parallel'], basis=basis))
    routes, features, supported = [], [], 0.0
    for system, info in data['systems'].items():
        anchors = sorted(by_system.get(system, []), key=lambda a: a['chainage_km'])
        withheld_anchors = []
        # anonymous callers: when at least two anchors come from publishable sources, estimate from those alone;
        # restricted values then take no part in any number. Otherwise keep the positions and withhold every value.
        if not internal and sum(a['public'] for a in anchors) >= 2:
            withheld_anchors = [a['station'] for a in anchors if not a['public']]
            anchors = [a for a in anchors if a['public']]
        pairs = {(p['a'], p['b']): p for p in info['pairs']}
        gaps, linked = [], set()
        usable = all(a['public'] for a in anchors) or internal
        ref = lambda a: dict(station=a['station'], name=data['stations'][a['station']]['name'], chainage_km=a['chainage_km'], ec_mS_m=a['ec_mS_m'] if internal or a['public'] else None,
                             coordinate_quality=a['coordinate_quality'], in_benchmark=a['in_benchmark'], value_basis=a['basis'], route_membership='BRAID_PARALLEL' if a['braid_parallel'] else 'MAIN')
        # follow the river: from each anchor go to the next one upstream that lies on the same path; an anchor on a
        # side channel is skipped (reported) instead of cutting the chain
        chain, index_from = [], 0
        while index_from < len(anchors) - 1:
            left = anchors[index_from]
            for index_to in range(index_from + 1, len(anchors)):
                right = anchors[index_to]
                pair = pairs.get((left['station'], right['station'])) or pairs.get((right['station'], left['station']))
                if pair:
                    chain.append((left, right, pair))
                    index_from = index_to
                    break
            else:
                index_from += 1
        for left, right, pair in chain:
            linked |= {left['station'], right['station']}
            geometry = pair['geometry'] if pair['a'] == left['station'] else pair['geometry'][::-1]
            spacing = right['chainage_km'] - left['chainage_km']
            gaps.append(round(spacing, 3))
            supported += spacing
            gap_class = 'LE10' if spacing <= 10 else ('10_20' if spacing <= 20 else 'GT20')
            for index, (fraction, piece) in enumerate(_pieces(geometry)):
                x = left['chainage_km'] + fraction * spacing
                middle = piece[len(piece) // 2]
                value = round(estimate(method, x, middle, left, right, anchors), 4) if usable else None
                features.append(dict(type='Feature', id=f'{system}_{left["station"]}_{right["station"]}_{index:03d}',
                                     geometry=dict(type='LineString', coordinates=piece),
                                     properties=dict(status='INTERPOLATED' if usable else 'WITHHELD', research_expanded=True, ec_mS_m=value,
                                                     start_ec_mS_m=value, end_ec_mS_m=value, system=system, system_label=info['label'], chainage_km=round(x, 2),
                                                     left_anchor=ref(left), right_anchor=ref(right), anchor_spacing_km=round(spacing, 2), gap_class=gap_class,
                                                     interpolation_method=method, observation_type=observation_type, anchor_policy='EXPANDED',
                                                     value_basis=left['basis'] if left['basis'] == right['basis'] else 'MIXED')))
        if anchors:
            routes.append(dict(route_id=system, label=info['label'], n_anchors=len(anchors), anchors=[ref(a) for a in anchors], anchor_spacing_km=gaps,
                               not_same_path=[a['station'] for a in anchors if a['station'] not in linked] if len(anchors) > 1 else [],
                               loso_possible=len(linked) >= 3, withheld_anchors=withheld_anchors,
                               status='INTERPOLATION_AVAILABLE' if gaps else 'INSUFFICIENT_ANCHORS'))
    return dict(mode='DAILY_STRICT', research_expanded=True, simulation_layer=True, tier='research', observation_date=day, year_month=day[:7],
                observation_type=observation_type, anchor_policy='EXPANDED', subset=subset, policy_label=POLICY_LABEL, layer_fully_verified=False,
                interpolation_method=method, interpolation_method_label=METHODS[method], max_anchor_spacing_km=None, label_rule='LEGACY',
                data_source=dict(kind='RESEARCH_SNAPSHOT', version=data['manifest']['version']), routes=routes, strict_segments=features,
                daily_station_observations=observations, n_anchors=max((r['n_anchors'] for r in routes), default=0), values_withheld=withheld,
                supported_length_km=round(supported, 3), river_segments=[], gates=[], boundary_conditions=[], isohaline_boundaries=[],
                thresholds=dict(open_below_ec_ms_m=open_below_ec, close_at_or_above_ec_ms_m=close_above_ec), gate_decision_eligible=False, actuator_command=None)


# ------------------------------------------------------------------ rights for the existing STRICT/RESEARCH daily layer
def withhold_daily_frame(frame):
    """Remove every observed or derived value of the bulletin-based daily layer for callers without internal access."""
    frame = json.loads(json.dumps(frame, default=str))
    for row in frame.get('daily_station_observations', []):
        row.update(ec_mS_m=None, value_withheld=True)
        for key in ('source_rows', 'observation_time_local', 'value_aggregation', 'peak_times'):
            row.pop(key, None)
    for route in frame.get('routes', []):
        for anchor in route.get('anchors', []):
            anchor['ec_mS_m'] = None
    for feature in frame.get('strict_segments', []):
        p = feature['properties']
        if p.get('ec_mS_m') is not None:
            p['status'] = 'WITHHELD'
        p.update(ec_mS_m=None, start_ec_mS_m=None, end_ec_mS_m=None)
        for key in ('left_anchor', 'right_anchor'):
            if p.get(key):
                p[key] = dict(p[key], ec_mS_m=None)
        for evaluation in (p.get('route_evaluations') or {}).values():
            evaluation['ec_mS_m'] = None
            for key in ('left_anchor', 'right_anchor'):
                if evaluation.get(key):
                    evaluation[key] = dict(evaluation[key], ec_mS_m=None)
    gates = []
    for gate in frame.get('gates', []):
        if gate.get('simulated_outside_ec_mS_m') is not None:
            gate = {k: v for k, v in gate.items() if k not in ('left_anchor', 'right_anchor', 'simulated_outside_salinity_g_l', 'advisory', 'gate_advisory')}
            gate.update(simulated_outside_ec_mS_m=None, ec_status='NO_ESTIMATE', ec_status_reason='VALUES_WITHHELD',
                        ec_status_reason_vi='Giá trị từ nguồn chưa có quyền công bố', simulated_gate_state=None)
        gates.append(gate)
    if 'gates' in frame:
        frame['gates'] = gates
    frame['values_withheld'] = True
    return frame


# ------------------------------------------------------------------ observed + model anchors on one day
# Model values are stored out-of-sample predictions; nothing is fitted here and no in-sample value exists in the file.
MODEL_TARGET = {'at_07h': 'h07', 'daily_max_2peaks': 'peak2', 'max_to_morning': 'morning'}
BASES = ('observed', 'model', 'combined')
CONFIGS = ('M1', 'M2', 'M3', 'M4', 'M5')


def model_values(observation_type, config, model, h):
    """{day: {station: ec mS/m}} for one fixed configuration. No per-station selection."""
    target = MODEL_TARGET.get(observation_type)
    if target is None:
        return {}
    variant = 'S1' if target == 'morning' else 'all'
    return _model_index(research_forecast._delivery_series, target, variant, config, model, str(h))


def _model_index(loader, target, variant, config, model, h):
    result = defaultdict(dict)
    # Stored out-of-sample predictions first; hindcast rows exist only for station-days without an observation.
    rows = [r for r in loader() if r['variant'] == variant] + research_forecast.hindcast_rows()
    for r in rows:
        if (r['target_type'], r['config'], r['model'], r['h']) == (target, config, model, h):
            ec = _number(r['pred'])
            if ec is not None:
                result[r['target_date']][r['station_id']] = max(0.0, ec) / TO_G_L
    return result


def day_values(observed, modeled, basis):
    """Observed wins in the combined view. Model values stay staff-only (derived from restricted bulletin labels)."""
    out = {}
    if basis != 'observed':
        out = {u: (ec, False, 'MODEL') for u, ec in modeled.items()}
    if basis != 'model':
        out.update({u: (ec, public, 'OBSERVED') for u, (ec, public) in observed.items()})
    return out


def map_dates(observation_type='daily_max_2peaks', config='M1', model='RF', h=1, basis='combined', reference_date=None):
    from backend.services import calendar_forecast
    _check(observation_type, 'all')
    data = _with_live(base_snapshot())
    if basis == 'delivery':
        from backend.services import trained_daily
        if reference_date is None:
            future_days=calendar_forecast.dates()
            today_iso=calendar_forecast.today().isoformat()
            observed_dates=sorted(_daily_values(data,observation_type))
            return dict(items=sorted(set(trained_daily.days(MODEL_TARGET.get(observation_type),model))|{today_iso}|set(future_days)),
                        min_date=observed_dates[0] if observed_dates else '1996-01-01',max_date=future_days[-1],
                        default_date=today_iso,anchor_counts={})
        origin,items=trained_daily.forecast_window(reference_date)
        return dict(items=items,reference_date=origin.isoformat(),max_reference_date=trained_daily.today().isoformat(),
                    anchor_counts={},model_station_counts={},observed_station_counts={},default_date=items[0])
    observed = _daily_values(data, observation_type)
    modeled = model_values(observation_type, config, model, h)
    future_days = calendar_forecast.dates()
    candidate = calendar_forecast.read()
    for row in (candidate or {}).get('records', []):
        if (row['target_type'], row['feature_config'], row['model_name']) == (MODEL_TARGET.get(observation_type), config, model):
            modeled.setdefault(row['valid_date'], {})[row['station_id']] = row['predicted_value'] / TO_G_L
    items = sorted(set(observed) | set(modeled) | set(future_days))
    counts = {d: _anchor_count(data, set(observed.get(d, {})) | set(modeled.get(d, {})), 'all') for d in items}
    return dict(items=items, anchor_counts=counts, observed_station_counts={d: len(observed.get(d, {})) for d in items},
                model_station_counts={d: len(modeled.get(d, {})) for d in items}, future_dates=future_days,
                default_date=future_days[-1])


def fill_model_points(frame, modeled, data, internal=False, measured=(), skip=()):
    """Estimate missing catalogue points from two model anchors; derived points never become new anchors."""
    from backend.domain.forecast_bracket import bracket
    stations=data['stations']
    pairs={frozenset((p['a'],p['b'])) for system in data['systems'].values() for p in system['pairs']}
    anchors={u for u in modeled if u in stations and _is_anchor(stations[u],'all')}
    derived=[]
    for unit,s in stations.items():
        if unit in modeled or unit in skip or not _is_anchor(s,'all') or s['chainage_km'] is None: continue
        choice=bracket(unit,anchors,stations,pairs)
        if choice is None: continue
        gap,a,b,fraction=choice
        public=internal or publication.PUBLIC_DAILY_MODEL_VALUES
        ec=modeled[a]+fraction*(modeled[b]-modeled[a])
        loc=s['location']
        derived.append(dict(station=unit,name=s['name'],ec_mS_m=ec if public else None,value_withheld=not public,
            value_basis='INTERPOLATED_FORECAST',is_anchor=False,anchor_exclusion_reason='DERIVED_POINT_NOT_ANCHOR',
            observation_date=frame['observation_date'],observation_type=frame['observation_type'],
            coordinate=[loc['lon'],loc['lat']],coordinate_quality=loc['coordinate_quality'],
            chainage_km=s['chainage_km'],river_system=s['river_system'],converted_from_g_l=True,
            interpolation_anchors=[a,b],anchor_spacing_km=round(gap,3),source_ids=[],
            source_labels=[f'Ước lượng từ {"hai trạm" if a in measured or b in measured else "dự báo hai trạm"}: {stations[a]["name"]} – {stations[b]["name"]}'],
            experimental=True))
    frame['daily_station_observations'].extend(derived)
    frame['counts']['interpolated_stations']=len(derived)
    frame['counts']['shown_values']+=sum(r['ec_mS_m'] is not None for r in derived)


def map_frame(day, observation_type='daily_max_2peaks', basis='combined', config='M1', model='RF', h=1, method='linear',
              internal=False, open_below_ec=120.0, close_above_ec=150.0, reference_date=None):
    _check(observation_type, 'all', method)
    if basis not in (*BASES, 'delivery') or config not in CONFIGS or model not in ('RF', 'MLP') or h not in (range(1,8) if basis=='delivery' else (1, 3, 7)):
        raise WorkspaceError(422, 'basis, config, model or h is not supported.')
    from backend.services import calendar_forecast
    try:
        selected_day = date.fromisoformat(day)
    except ValueError as exc:
        raise WorkspaceError(422, 'Ngày không hợp lệ.') from exc
    is_future = selected_day > calendar_forecast.today()
    if is_future and day not in calendar_forecast.dates():
        raise WorkspaceError(422, 'Chỉ hỗ trợ dự báo trong 7 ngày tới.')
    asked_reference = reference_date
    if basis == 'delivery':
        if observation_type not in MODEL_TARGET:
            raise WorkspaceError(422,'Mô hình ngày chỉ hỗ trợ lúc 07h, max hai đỉnh và cao nhất tính tới sáng.')
        from backend.services import trained_daily
        if reference_date is None:
            if is_future:
                reference_date = calendar_forecast.today().isoformat()
            elif selected_day == calendar_forecast.today():
                reference_date = (selected_day - timedelta(days=1)).isoformat()
            else:
                reference_date = (selected_day - timedelta(days=7)).isoformat()
        if reference_date is not None:
            origin,window=trained_daily.forecast_window(reference_date)
            if day not in window:
                raise WorkspaceError(422,'Ngày dự báo phải nằm từ T+1 đến T+7 so với ngày làm mốc.')
            h=window.index(day)+1
        else:
            h=7  # compatibility for previously saved target-date links
        active_bundle = trained_daily.bundle()
        config = ((active_bundle or {}).get('manifest') or {}).get('version') or 'DIRECT_DAILY_V2'
    data = _with_live(base_snapshot())
    observed = _daily_values(data, observation_type).get(day, {})
    note = None
    forecast = None
    try:
        if basis == 'delivery':
            from backend.services import trained_daily
            extra_kw = {}
            if reference_date is not None:
                extra_kw['reference_date'] = reference_date
            if asked_reference is None and observed:
                obs_g_l = {
                    u: ec * TO_G_L for u, (ec, pub) in observed.items()
                    if (internal or pub) and ec is not None
                }
                if obs_g_l:
                    extra_kw['observed_g_l'] = obs_g_l
            modeled, forecast = trained_daily.values(day, MODEL_TARGET.get(observation_type), model, h, **extra_kw)
        elif is_future and basis == 'observed':
            modeled, forecast = {}, dict(status='NOT_ISSUED', nature='Đang chọn số đo; chuyển sang Dự báo / bổ khuyết để xem ngày tương lai.', actual_lead_days=(selected_day - calendar_forecast.today()).days, reference_dates=[])
        elif is_future:
            modeled, forecast = calendar_forecast.values(day, MODEL_TARGET.get(observation_type), model, config)
        else:
            modeled = model_values(observation_type, config, model, h).get(day, {})
    except WorkspaceError:
        if basis=='delivery': raise
        modeled, note = {}, 'Chưa đọc được kết quả mô hình đã lưu; chỉ hiển thị thực đo.'
    # delivery: a day with a reading shows the reading, the forecast only fills the rest. With an explicit
    # reference date the caller asks what was forecast as of that date, so later readings are left out.
    shown_basis = basis if basis != 'delivery' else ('combined' if asked_reference is None else 'model')
    values = day_values(observed, modeled, shown_basis)
    if basis=='delivery' and publication.PUBLIC_DAILY_MODEL_VALUES:
        values={u:(ec,True if kind=='MODEL' else public,kind) for u,(ec,public,kind) in values.items()}
    frame = expanded_frame(day, observation_type, method, 'all', internal, open_below_ec, close_above_ec, values=values, data=data)
    anchors = [u for u in values if u in data['stations'] and _is_anchor(data['stations'][u], 'all')]
    stations = data['stations']
    both = [dict(station=u, name=stations[u]['name'], observed_ec_mS_m=observed[u][0] if internal or observed[u][1] else None,
                 model_ec_mS_m=modeled[u] if internal or (basis=='delivery' and publication.PUBLIC_DAILY_MODEL_VALUES) else None) for u in sorted(set(observed) & set(modeled)) if u in stations]
    frame.update(
        forecast=forecast, delivery_kind='FUTURE_FORECAST' if is_future else ('HISTORICAL_RECONSTRUCTION' if basis != 'observed' and any(v[2] == 'MODEL' for v in values.values()) else 'OBSERVED'),
        value_basis=basis, model=dict(config=config, family=model, horizon=h,
                                      nature=forecast['nature'] if forecast else 'Tái dựng hồi cứu từ dự báo ngoài tập học đã lưu; không phải dự báo đã phát hành tại ngày đó.'),
        model_available=bool(modeled), model_note=note, comparisons=both,
        counts=dict(stations_with_position=sum(bool(s['location']) for s in stations.values()),
                    observed_stations=sum(u in stations for u in observed), model_stations=sum(u in stations for u in modeled),
                    observed_anchors=sum(values[u][2] == 'OBSERVED' for u in anchors),
                    model_anchors=sum(values[u][2] == 'MODEL' for u in anchors), total_anchors=len(anchors),
                    shown_values=sum(r['ec_mS_m'] is not None for r in frame['daily_station_observations'])))
    if basis=='delivery':
        frame['model']['horizon']=int(forecast['actual_lead_days']) if forecast else 7
        frame['training']=forecast.get('training') if forecast else None
        frame['reference_date']=reference_date or (forecast.get('reference_dates') or [None])[0]
        frame['coverage_notes']=['Tân Châu – Mỹ Thuận: chỉ có mẫu EC theo tháng, chưa có nhãn ngày và liên kết trạm–sông phù hợp để dự báo / nội suy ngày. Tuyến nền màu xám chỉ để định vị.']
        decisions=((forecast or {}).get('gate') or {}).get('stations') or {}
        for row in frame['daily_station_observations']:
            if row['value_basis']=='OBSERVED':
                row['value_source']='OBSERVED'
                continue
            decision=decisions.get(row['station'])
            row['value_source']=(decision or {}).get('source') or ('MODEL' if row['station'] in modeled else None)
            row['gate_reason']=(decision or {}).get('reason')
            if row['value_source'] == 'PERSISTENCE':
                row['source_labels'] = ['Giữ số đo cuối của trạm (persistence): mô hình chưa vượt persistence ở trạm và tầm này']
            elif row['value_source'] == 'SPATIAL':
                row['source_labels'] = ['Truyền không gian 3 cửa trên mạng kênh (chưa có số đo gần đây tại trạm)']
            else:
                row['source_labels'] = [f'Mô hình {model} {config} đã huấn luyện mới và kiểm định theo thời gian']
            row['own_history_missing']=row['station'] in (forecast or {}).get('stations_without_recent_history',[])
            row['historical_gap_estimate']=selected_day<=calendar_forecast.today() and row['station'] not in observed
        for piece in frame['strict_segments']:
            if piece['properties']['anchor_spacing_km']>20:
                piece['properties'].update(status='INSUFFICIENT_SPATIAL_SUPPORT',ec_mS_m=None,start_ec_mS_m=None,end_ec_mS_m=None)
        frame['max_anchor_spacing_km']=20
        frame['supported_length_km']=round(sum(gap for route in frame['routes'] for gap in route['anchor_spacing_km'] if gap<=20),3)
        # a measured station keeps its reading; neighbours are estimated from what this caller may see
        fill_model_points(frame,{u:v[0] for u,v in values.items() if internal or v[1]},data,internal,
                          measured={u for u,v in values.items() if v[2]=='OBSERVED'},skip=set(values))
        frame['unavailable_station_reasons']={
            'MYTHUAN':'Mỹ Thuận chỉ có EC mẫu tháng; ngoài miền hai trạm dự báo ngày bao quanh. Khoảng cách GRIT: 34,4 km tới Cầu Phú Phong, 27,1 km tới Chợ Lách. Chưa tạo dự báo 07h tại đây.',
            'TANCHAU':'Trạm có mẫu EC theo tháng; chưa có mô hình ngày hoặc hai trạm dự báo ngày bao quanh.'}
    return frame


def compare(station_id, observation_type='daily_max_2peaks', config='M1', model='RF', h=1, internal=False):
    """One station over time: observed readings, stored out-of-sample predictions on observed days, and hindcast
    values on days without an observation. The three are never merged into one series."""
    _check(observation_type, 'all')
    if config not in CONFIGS or model not in ('RF', 'MLP') or h not in (1, 3, 7):
        raise WorkspaceError(422, 'config, model or h is not supported.')
    data = base_snapshot()
    if station_id not in data['stations']:
        raise WorkspaceError(404, 'Không có trạm này trong danh mục nghiên cứu.')
    target = MODEL_TARGET.get(observation_type)
    variant = 'S1' if target == 'morning' else 'all'

    def pick(rows, needs_variant):
        return {r['target_date']: round(max(0.0, float(r['pred'])), 4) for r in rows
                if r['station_id'] == station_id and (r['target_type'], r['config'], r['model'], r['h']) ==
                (target, config, model, str(h)) and (not needs_variant or r['variant'] == variant)}

    stored = pick(research_forecast._delivery_series(), True) if target else {}
    hindcast = pick(research_forecast.hindcast_rows(), False) if target else {}
    days = _daily_values(data, observation_type)
    window = sorted(set(stored) | set(hindcast))
    first, last = (window[0], window[-1]) if window else ('', '')
    observed, withheld = {}, 0
    for day, values in days.items():
        if station_id in values and first <= day <= last:
            ec, public = values[station_id]
            if internal or public:
                observed[day] = round(ec * TO_G_L, 4)
            else:
                withheld += 1
    series = lambda mapping: [[d, v] for d, v in sorted(mapping.items())]
    return dict(station_id=station_id, name=data['stations'][station_id]['name'], observation_type=observation_type,
                config=config, model=model, horizon=h, unit='g/L', first=first, last=last,
                observed=series(observed), model_on_observed_days=series(stored) if internal else [],
                hindcast_on_missing_days=series(hindcast) if internal else [], withheld_observations=withheld,
                counts=dict(observed=len(observed) + withheld, model_on_observed_days=len(stored),
                            hindcast_on_missing_days=len(hindcast)),
                note='Tái dựng hồi cứu, không phải dự báo đã phát hành. Giá trị mô hình chỉ cho nội bộ.')
