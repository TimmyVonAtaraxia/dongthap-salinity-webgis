"""Serve stored predictions and reference-date inference; never fit models in HTTP requests."""
import csv
from datetime import date, datetime, timedelta
import gzip
import hashlib
import json
import math
import os
import time
import urllib.parse
import urllib.request
from collections import OrderedDict, defaultdict
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from backend.paths import DATA_ROOT
from backend.services import openmeteo_live, research_forecast
from backend.services.workspace import WorkspaceError

_LIVE_METEO_TTL_OK = 900.0
_LIVE_METEO_TTL_ERR = 60.0
_LIVE_METEO_CACHE: dict[str, tuple[float, dict | None]] = {}
LIVE_EC_FILE = DATA_ROOT / 'data/live/ec_live_2026_27.csv'
_LIVE_EC_SOURCES = frozenset(('tiengiang', 'tiengiang_manual', ''))


def _parse_csv_rows(text):
    reader = csv.reader(text.splitlines())
    header = next(reader, None)
    if not header:
        return []
    return [dict(zip(header, row)) for row in reader]


@lru_cache(maxsize=12)
def _paired_for(run, manifest_json, kind, family):
    manifest = json.loads(manifest_json)
    name = f'evaluation_{kind}_{family}.csv.gz'
    checksum = manifest.get('files', {}).get(name)
    if not checksum:
        return {}
    raw = (Path(run) / name).read_bytes()
    if hashlib.sha256(raw).hexdigest() != checksum:
        raise ValueError('Evaluation checksum mismatch')
    reader = csv.reader(gzip.decompress(raw).decode('utf-8').splitlines())
    header = next(reader, None)
    if not header:
        return {}
    col = {k: i for i, k in enumerate(header)}
    i_scen, i_pers = col['scenario'], col['persistence']
    i_h, i_sid, i_pred, i_y = col['h'], col['station_id'], col['pred'], col['y']
    paired = defaultdict(lambda: defaultdict(lambda: [0, 0., 0.]))
    for row in reader:
        if row[i_scen] != 'NATURAL' or not row[i_pers]:
            continue
        old = float(row[i_pers])
        if not math.isfinite(old):
            continue
        values = paired[int(row[i_h])][row[i_sid]]
        y_val = float(row[i_y])
        values[0] += 1
        values[1] += abs(float(row[i_pred]) - y_val)
        values[2] += abs(old - y_val)
    return {
        lead: dict(
            n=sum(v[0] for v in stations.values()),
            stations=len(stations),
            model_macro_MAE=sum(v[1] / v[0] for v in stations.values()) / len(stations),
            persistence_macro_MAE=sum(v[2] / v[0] for v in stations.values()) / len(stations),
        )
        for lead, stations in paired.items()
    }


# Same rule family as the daily V2 serving registry: >= 5 % lower MAE and no more missed >= 4 g/L (625 mS/m) events
# than persistence, per station x horizon, on the paired NATURAL test. The test is also used to choose, so the
# served skill is optimistic; the rule only stops a model that is worse than the naive baseline from being shown.
GATE_MIN_N = 30
GATE_MAE_RATIO = 0.95
GATE_ALERT_G_L = 4.0
GATE_RULE = ('Dùng mô hình khi n ghép cặp ≥ 30, MAE ≤ 0,95 × MAE persistence và số bỏ sót ≥ 4 g/L không vượt persistence '
             '(theo trạm × tầm, tập kiểm tra NATURAL); ngược lại hiển thị số đo cuối của trạm. Chọn trên tập kiểm tra nên lạc quan.')


@lru_cache(maxsize=12)
def _gate_table(run, manifest_json, kind, family):
    manifest = json.loads(manifest_json)
    name = f'evaluation_{kind}_{family}.csv.gz'
    checksum = manifest.get('files', {}).get(name)
    if not checksum:
        return {}
    raw = (Path(run) / name).read_bytes()
    if hashlib.sha256(raw).hexdigest() != checksum:
        raise ValueError('Evaluation checksum mismatch')
    acc = defaultdict(lambda: [0, 0., 0., 0, 0])
    for row in _parse_csv_rows(gzip.decompress(raw).decode('utf-8')):
        if row['scenario'] != 'NATURAL' or not row['persistence']:
            continue
        pers, y, pred = float(row['persistence']), float(row['y']), float(row['pred'])
        if not (math.isfinite(pers) and math.isfinite(y) and math.isfinite(pred)):
            continue
        a = acc[(int(row['h']), row['station_id'])]
        a[0] += 1; a[1] += abs(pred - y); a[2] += abs(pers - y)
        a[3] += int(y >= GATE_ALERT_G_L and pred < GATE_ALERT_G_L); a[4] += int(y >= GATE_ALERT_G_L and pers < GATE_ALERT_G_L)
    out = {}
    for key, (n, err_m, err_p, miss_m, miss_p) in acc.items():
        mae_m, mae_p = err_m / n, err_p / n
        if n < GATE_MIN_N:
            reason = 'TOO_FEW_TEST_PAIRS'
        elif mae_m > GATE_MAE_RATIO * mae_p:
            reason = 'NOT_BETTER_THAN_PERSISTENCE'
        elif miss_m > miss_p:
            reason = 'MORE_MISSED_ALERTS'
        else:
            reason = 'PASSED'
        out[key] = dict(use_model=reason == 'PASSED', reason=reason, n=n, model_MAE=round(mae_m, 4),
                        persistence_MAE=round(mae_p, 4), model_missed_4=miss_m, persistence_missed_4=miss_p)
    return out


@lru_cache(maxsize=2)
def _load(folder, mtime):
    folder=Path(folder)
    try:
        pointer=json.loads((folder/'latest_trained_daily.json').read_text(encoding='utf-8'))
        if not pointer['run_id'].isalnum(): raise ValueError('Invalid run ID')
        run=folder/'trained_daily'/pointer['run_id']
        raw=(run/'manifest.json').read_bytes()
        if hashlib.sha256(raw).hexdigest()!=pointer['sha256']: raise ValueError('Manifest checksum mismatch')
        manifest=json.loads(raw); payload={}
        for name in ('future.json','historical.csv.gz','metrics.csv'):
            raw=(run/name).read_bytes()
            if hashlib.sha256(raw).hexdigest()!=manifest['files'][name]: raise ValueError('Payload checksum mismatch')
            payload[name]=raw
        historical=_parse_csv_rows(gzip.decompress(payload['historical.csv.gz']).decode('utf-8'))
        metrics=_parse_csv_rows(payload['metrics.csv'].decode('utf-8'))
        index={}
        for r in historical:
            index.setdefault((r['target_type'],r['family'],int(r['h']),r['target_date']),[]).append(r)
        future_data=json.loads(payload['future.json'])
        future_index={}
        for r in future_data.get('records',[]):
            future_index.setdefault((r['target_type'],r['family'],r['origin'],r['valid_date'],int(r['h'])),[]).append(r)
        return dict(manifest=manifest,manifest_json=json.dumps(manifest,sort_keys=True),run=str(run),future=future_data,future_index=future_index,index=index,metrics=metrics)
    except (OSError,ValueError,KeyError) as exc:
        raise WorkspaceError(503,'Không đọc được gói mô hình mới đã huấn luyện và kiểm tra checksum.') from exc


def bundle():
    folder=research_forecast._delivery_dir(); path=folder/'latest_trained_daily.json'
    if not path.exists(): return None
    data=_load(str(folder),path.stat().st_mtime_ns)
    _check_warehouse(data['manifest'].get('settings',{}))
    return data


def _check_warehouse(settings):
    """The serving station snapshot must be the warehouse the run was trained on; otherwise refuse, never guess."""
    expected=settings.get('warehouse_observations_sha256')
    if not expected:
        return   # runs before 11/12/2026 recorded no warehouse checksum
    from backend.services import station_research
    served=station_research.snapshot()['manifest']
    if (served.get('files') or {}).get('observations.csv.gz')!=expected:
        raise WorkspaceError(503,f"Kho trạm đang phục vụ ({served.get('version')}) khác kho đã huấn luyện "
            f"({settings.get('warehouse_version')}). Chạy scripts/processing/build_canonical_snapshot.py rồi khởi động lại.")


def summary(kind='h07',family='RF',h=7):
    if kind not in ('h07','peak2','morning'):
        return dict(status='NOT_SUPPORTED',message='Gói mô hình ngày chỉ học h07, Peak2 và Morning Max.')
    data=bundle()
    if not data: return dict(status='NOT_TRAINED',message='Đang chuẩn bị gói huấn luyện mới.')
    items=[r for r in data['metrics'] if (r['kind'],r['family'],int(r['h']))==(kind,family,h)]
    scores=[]
    for split in ('validation','test'):
        for scenario in ('NATURAL','MASKED_HISTORY'):
            rows=[r for r in items if r['split']==split and r['scenario']==scenario]
            if not rows: continue
            n=sum(int(r['n']) for r in rows)
            paired=[r for r in rows if r['persistence_MAE'] and int(r['persistence_n'])]
            scores.append(dict(split=split,scenario=scenario,n=n,stations=len(rows),
                station_macro_MAE=sum(float(r['MAE']) for r in rows)/len(rows),
                persistence_macro_MAE=sum(float(r['persistence_MAE']) for r in paired)/len(paired) if paired else None,
                missed_4=sum(int(r['missed_4']) for r in rows),false_4=sum(int(r['false_4']) for r in rows)))
    try:
        paired_test=_paired_for(data['run'],data['manifest_json'],kind,family).get(h)
    except (OSError,ValueError,KeyError) as exc:
        raise WorkspaceError(503,'Không đọc được kết quả đánh giá mô hình đã kiểm checksum.') from exc
    return dict(status='TRAINED_AND_EVALUATED',version=data['manifest']['version'],kind=kind,family=family,h=h,
        created_at=data['manifest']['settings']['created_at'],scores=scores,
        artifact=next((dict(kind=a['kind'],family=a['family'],fit_rows=a['fit_rows']) for a in data['manifest']['artifacts'] if a['kind']==kind and a['family']==family),None),
        paired_test=paired_test,
        operational_use=False,publication_status='INTERNAL',
        message='RF/MLP đã huấn luyện mới, tách thời gian để thử nghiệm; quá khứ dùng mô hình đánh giá, tương lai dùng mô hình huấn luyện lại với dữ liệu hiện có. Thiếu lịch sử đã được học và thử riêng.')


def days(kind='h07',family='RF',h=7):
    data=bundle()
    if not data: return []
    historical={day for typ,model,lead,day in data['index'] if (typ,model,lead)==(kind,family,h)}
    today=datetime.now(ZoneInfo('Asia/Ho_Chi_Minh')).date().isoformat()
    if data['future']['issue_date']==today:
        historical.update(r['valid_date'] for r in data['future']['records'] if r['target_type']==kind and r['family']==family)
    return sorted(historical)


def today():
    return datetime.now(ZoneInfo('Asia/Ho_Chi_Minh')).date()


def forecast_window(reference_date=None):
    try:
        origin=date.fromisoformat(reference_date) if reference_date else today()
    except (ValueError, TypeError) as exc:
        raise WorkspaceError(422,'Ngày làm mốc không hợp lệ.') from exc
    if origin > today():
        raise WorkspaceError(422,'Ngày làm mốc phải là hôm nay hoặc một ngày trong quá khứ.')
    return origin, [(origin+timedelta(days=h)).isoformat() for h in range(1,8)]


def _verified(run, name, checksum):
    raw=(Path(run)/name).read_bytes()
    if hashlib.sha256(raw).hexdigest()!=checksum:
        raise ValueError('Artifact checksum mismatch')
    return raw


@lru_cache(maxsize=2)
def _context(run, input_hash, meteo_hash='', version='DIRECT_DAILY_V2'):
    import io
    import pandas as pd
    if version == 'DIRECT_DAILY_V3':
        from scripts.research import train_daily_delivery_v3 as training
    else:
        from scripts.research import train_daily_delivery as training
    from backend.services import station_research
    raw=_verified(run,'input_targets.csv.gz',input_hash)
    table=pd.read_csv(io.BytesIO(raw),compression='gzip',parse_dates=['date'])
    stations=station_research.snapshot()['stations']
    # runs before 10/12/2026 stored no station_ids: their one-hot order is the research catalogue of that time,
    # i.e. every station except the staging-supplement ones
    legacy=sorted(sid for sid,s in stations.items() if not s.get('supplement'))
    meteo=None
    # the training script names repository files; the server reads the same files from its PostgreSQL copy
    meteo_csv = DATA_ROOT / training.METEO_CSV.relative_to(training.ROOT)
    if meteo_hash:
        meteo_raw = meteo_csv.read_bytes()
        if hashlib.sha256(meteo_raw).hexdigest() != meteo_hash:
            raise ValueError('Meteo archive checksum mismatch')
        meteo = training.load_meteo(meteo_csv)
    return training,table,stations,legacy,training.load_tides(DATA_ROOT / 'data/external/fes2022b_mouths_20261129/hourly_tide.csv'),meteo


@lru_cache(maxsize=2)
def _v3_spatial_context_cached(stamp: int):
    del stamp
    from backend.services import canal_salinity, station_research
    from scripts.research import train_daily_delivery_v3 as v3
    return v3.build_spatial_context(station_research.snapshot()['stations'], canal_salinity.load_graph())


def _v3_spatial_context():
    from backend.services import canal_salinity
    path = canal_salinity.GRAPH / 'graph.npz'
    stamp = path.stat().st_mtime_ns if path.is_file() else 0
    return _v3_spatial_context_cached(stamp)


def _fetch_live_meteo_window():
    if os.getenv('WEBGIS_OPENMETEO_LIVE', '1').lower() in ('0', 'false', 'no'):
        return None
    cache_key = today().isoformat()
    now = time.monotonic()
    cached = _LIVE_METEO_CACHE.get(cache_key)
    if cached is not None and now < cached[0]:
        return cached[1]
    from scripts.etl_meteo.config import DEFAULT_STATIONS

    lats = ','.join(f'{st.lat:.6f}' for st in DEFAULT_STATIONS)
    lons = ','.join(f'{st.lon:.6f}' for st in DEFAULT_STATIONS)
    params = urllib.parse.urlencode({
        'latitude': lats,
        'longitude': lons,
        'past_days': '7',
        'forecast_days': '1',
        'timezone': 'Asia/Ho_Chi_Minh',
        'wind_speed_unit': 'ms',
        'daily': 'precipitation_sum,temperature_2m_mean,pressure_msl_mean,wind_speed_10m_max,wind_speed_10m_mean,wind_direction_10m_dominant,et0_fao_evapotranspiration',
    })
    req = urllib.request.Request(
        f'https://api.open-meteo.com/v1/forecast?{params}',
        headers={'User-Agent': 'webgis-dongthap/1.0'},
    )
    try:
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            payload = json.loads(resp.read().decode('utf-8'))
    except (OSError, ValueError, KeyError):
        _LIVE_METEO_CACHE[cache_key] = (now + _LIVE_METEO_TTL_ERR, None)
        return None

    items = payload if isinstance(payload, list) else [payload]
    if len(items) != len(DEFAULT_STATIONS):
        _LIVE_METEO_CACHE[cache_key] = (now + _LIVE_METEO_TTL_ERR, None)
        return None

    def _val(daily, key, idx):
        arr = daily.get(key) or []
        return openmeteo_live._finite(arr[idx]) if idx < len(arr) else None

    overlay = {}
    for st, entry in zip(DEFAULT_STATIONS, items):
        daily = (entry or {}).get('daily') or {}
        times = daily.get('time') or []
        st_map = overlay.setdefault(st.station_code, {})
        for idx, day_str in enumerate(times):
            try:
                ord_day = date.fromisoformat(day_str).toordinal()
            except ValueError:
                continue
            w_mean = _val(daily, 'wind_speed_10m_mean', idx)
            w_dir = _val(daily, 'wind_direction_10m_dominant', idx)
            st_map[ord_day] = {
                'precip': _val(daily, 'precipitation_sum', idx),
                'temp': _val(daily, 'temperature_2m_mean', idx),
                'msl': _val(daily, 'pressure_msl_mean', idx),
                'wind_max': _val(daily, 'wind_speed_10m_max', idx),
                'onshore': openmeteo_live.project_onshore(w_mean, w_dir, axis_deg=st.onshore_axis_deg),
                'et0': _val(daily, 'et0_fao_evapotranspiration', idx),
            }
    _LIVE_METEO_CACHE[cache_key] = (now + _LIVE_METEO_TTL_OK, overlay)
    return overlay


def _meteo_for_origin(meteo, origin_iso):
    """Meteorology for one origin and where it came from: ARCHIVE, LIVE:<hash> or MISSING (live fetch failed)."""
    if meteo is None:
        return None, 'NOT_USED'
    max_date = (meteo.get('__meta__') or {}).get('max_date')
    if not max_date or origin_iso <= max_date:
        return meteo, 'ARCHIVE'
    overlay = _fetch_live_meteo_window()
    if not overlay:
        return meteo, 'MISSING'
    merged = {k: (dict(v) if isinstance(v, dict) and k != '__meta__' else v) for k, v in meteo.items()}
    for code, days_map in overlay.items():
        slot = merged.setdefault(code, {})
        for ord_day, row in days_map.items():
            if row.get('wind_max') is not None and row.get('onshore') is not None and row.get('msl') is not None:
                slot.setdefault(ord_day, row)
    token = hashlib.sha256(json.dumps(overlay, sort_keys=True).encode('utf-8')).hexdigest()[:16]
    return merged, f'LIVE:{token}'


@lru_cache(maxsize=12)
def _artifact(run, name, checksum):
    import io
    import joblib
    # Deserialize only a checksum-verified artifact from the local training run.
    return joblib.load(io.BytesIO(_verified(run,name,checksum)))


_INFER_CACHE = OrderedDict()
_INFER_CACHE_MAX = 128


def _live_ec_path() -> Path:
    return Path(os.environ.get('WEBGIS_EC_LIVE_FILE') or LIVE_EC_FILE)


@lru_cache(maxsize=4)
def _load_live_targets(path_str: str, mtime_ns: int, size: int) -> tuple[tuple[tuple[str, str, str, float], ...], str | None]:
    del mtime_ns, size
    latest_by_key: dict[tuple[str, str, str], float] = {}
    with Path(path_str).open(encoding='utf-8-sig', newline='') as stream:
        for row in csv.DictReader(stream):
            src = (row.get('source_id') or '').strip()
            if src not in _LIVE_EC_SOURCES:
                continue
            station = (row.get('station') or '').strip()
            day = (row.get('observation_date') or '').strip()
            agg = (row.get('aggregation') or '').strip()
            if not station or not day or not agg:
                continue
            try:
                date.fromisoformat(day)
                ec = float(row.get('ec_mS_m'))
            except (TypeError, ValueError):
                continue
            if not math.isfinite(ec) or ec < 0:
                continue
            latest_by_key[(station, day, agg)] = ec

    grouped: dict[tuple[str, str], dict[str, float]] = defaultdict(dict)
    for (station, day, agg), ec in latest_by_key.items():
        grouped[(station, day)][agg] = ec

    targets: list[tuple[str, str, str, float]] = []
    latest_date: str | None = None
    for (station, day), vals in sorted(grouped.items()):
        if 'spot_07h' in vals or 'fixed_time_07h' in vals:
            ec07 = vals['spot_07h'] if 'spot_07h' in vals else vals['fixed_time_07h']
            targets.append((station, 'h07', day, ec07 * 0.0064))
        if 'tidal_peak_am' in vals and 'tidal_peak_pm' in vals:
            targets.append((station, 'peak2', day, max(vals['tidal_peak_am'], vals['tidal_peak_pm']) * 0.0064))
        if 'max_to_morning' in vals:
            targets.append((station, 'morning', day, vals['max_to_morning'] * 0.0064))
        if latest_date is None or day > latest_date:
            latest_date = day
    return tuple(targets), latest_date


def _live_overlay(kind: str, origin: str, frozen_max_iso: str, known_units: set[str]):
    if frozen_max_iso and origin <= frozen_max_iso:
        return (), 'NONE'
    path = _live_ec_path()
    if not path.is_file():
        return (), 'NONE'
    try:
        st = path.stat()
    except OSError:
        return (), 'NONE'
    rows, _ = _load_live_targets(str(path), st.st_mtime_ns, st.st_size)
    filtered = tuple(
        r for r in rows
        if r[1] == kind and r[0] in known_units and (not frozen_max_iso or r[2] > frozen_max_iso) and r[2] <= origin
    )
    return filtered, f'{st.st_mtime_ns}:{st.st_size}'


def _infer(run, manifest_json, origin, kind, family, phase):
    """Rows for every station and h=1..7 plus the meteorology source used.

    The cache key includes the meteorology source and live observation stamp, and a result built while the live
    fetch failed (or with any station lacking meteorology) is never cached, so a transient network error cannot
    pin degraded inputs."""
    import pandas as pd
    manifest=json.loads(manifest_json)
    version=manifest.get('version') or 'DIRECT_DAILY_V2'
    meteo_hash=manifest.get('settings',{}).get('meteo_sha256') or ''
    training,table,stations,legacy,tides,meteo=_context(run,manifest['files']['input_targets.csv.gz'],meteo_hash,version)
    name=f'{phase}_{kind}_{family}.joblib'
    artifact=_artifact(run,name,manifest['files'][name])
    is_v3=(version=='DIRECT_DAILY_V3') or (artifact.get('version')=='DIRECT_DAILY_V3')
    use_meteo=bool(artifact.get('meteo_features'))
    if use_meteo and list(artifact['meteo_features'])!=list(training.METEO_FEATURES):
        raise ValueError('Meteo feature schema mismatch')
    if is_v3:
        columns=list(training.CORE_V3)+(list(training.METEO_FEATURES) if use_meteo else [])
    else:
        ids=artifact.get('station_ids') or legacy
        columns=training.CORE+(training.METEO_FEATURES if use_meteo else [])+[f'station_{i}' for i in range(len(ids))]
    if artifact['columns']!=columns: raise ValueError('Station feature schema mismatch')
    own=table[table.target_type==kind]
    frozen_max_iso=own['date'].max().date().isoformat() if not own.empty else ''
    known_units=set(own['station_id'].unique())
    overlay_rows,live_token=_live_overlay(kind,origin,frozen_max_iso,known_units)
    meteo_ctx,source=_meteo_for_origin(meteo,origin) if use_meteo else (None,'NOT_USED')
    spatial_ctx=_v3_spatial_context() if is_v3 else None
    key=(run,hashlib.sha256(manifest_json.encode('utf-8')).hexdigest(),origin,kind,family,phase,source,live_token)
    if key in _INFER_CACHE:
        _INFER_CACHE.move_to_end(key)
        return _INFER_CACHE[key]
    if overlay_rows:
        extra=pd.DataFrame([dict(station_id=s,target_type=t,date=d,value=v) for s,t,d,v in overlay_rows])
        extra['date']=pd.to_datetime(extra['date']).astype(own['date'].dtype)
        own=pd.concat([own,extra],ignore_index=True).drop_duplicates(['station_id','target_type','date'],keep='last')
    index=training.series_index(own)
    all_units=sorted(own.station_id.unique())
    if is_v3:
        active=training.active_stations_at(index,pd.Timestamp(origin).date().toordinal())
        active_rows=[]
        inactive_units=[u for u in all_units if u not in active]
        for unit in all_units:
            if unit not in active: continue
            for lead in range(1,8):
                active_rows.append(dict(station_id=unit,**training.features_v3(
                    unit,pd.Timestamp(origin),lead,index,stations,tides,spatial_ctx,
                    kind=kind,meteo=meteo_ctx,active_at_origin=active)))
        out=[]
        by_lead={h:{} for h in range(1,8)}
        if active_rows:
            frame=pd.DataFrame(active_rows)
            pred=training.predict_v3(artifact,frame,columns)
            if not all(math.isfinite(float(p)) and float(p)>=0 for p in pred):
                raise ValueError('Invalid model prediction')
            for r,p in zip(frame.itertuples(),pred):
                m_miss=(source=='MISSING') or (bool(getattr(r,'meteo_missing',0)) if use_meteo else False)
                out.append(dict(station_id=r.station_id,h=int(r.h),pred=float(p),own_history_missing=False,
                                persistence=float(r.latest),meteo_missing=m_miss))
                by_lead[int(r.h)][r.station_id]=float(r.latest) if m_miss else float(p)
        if inactive_units:
            for lead in range(1,8):
                prop=training.propagate_spatial_v3(spatial_ctx,by_lead[lead],inactive_units)
                for unit in inactive_units:
                    val=prop.get(unit)
                    out.append(dict(station_id=unit,h=lead,pred=None if val is None else float(val),
                                    own_history_missing=True,persistence=None,
                                    meteo_missing=(source=='MISSING')))
        out.sort(key=lambda r:(r['station_id'],r['h']))
    else:
        rows=[]
        for unit in all_units:
            for lead in range(1,8):
                rows.append(dict(station_id=unit,**training.features(unit,pd.Timestamp(origin),lead,index,stations,ids,tides,kind=kind,meteo=meteo_ctx)))
        frame=pd.DataFrame(rows)
        pred=training.predict(artifact,frame,columns)
        if not all(math.isfinite(float(p)) and float(p)>=0 for p in pred):
            raise ValueError('Invalid model prediction')
        out=[dict(station_id=r.station_id,h=int(r.h),pred=float(p),own_history_missing=bool(r.own_missing),
                  persistence=None if r.own_missing else float(r.latest),
                  meteo_missing=bool(getattr(r,'meteo_missing',0)) if use_meteo else False)
             for r,p in zip(frame.itertuples(),pred)]
    result=dict(rows=out,meteo_source=source,uses_meteo=use_meteo,
                live_overlay_rows=len(overlay_rows),
                live_latest_date=max((r[2] for r in overlay_rows), default=None))
    if source!='MISSING' and not any(r['meteo_missing'] for r in out):
        _INFER_CACHE[key]=result
        while len(_INFER_CACHE)>_INFER_CACHE_MAX:
            _INFER_CACHE.popitem(last=False)
    return result


def _apply_gate(rows, lead, gate, *, v3_spatial_ctx=None, observed_g_l=None):
    """Serve the model only where it beat persistence on the paired test; otherwise the latest own value."""
    values, decisions = {}, {}
    if v3_spatial_ctx is None:
        for r in rows:
            sid, pers = r['station_id'], r['persistence']
            if r['meteo_missing']:
                source, reason = ('PERSISTENCE', 'METEO_MISSING') if pers is not None else (None, 'METEO_MISSING_NO_BASELINE')
            elif pers is None:
                source, reason = 'MODEL', 'NO_RECENT_OWN_HISTORY'
            else:
                g = gate.get((lead, sid))
                source, reason = ('MODEL', 'PASSED') if g and g['use_model'] else ('PERSISTENCE', g['reason'] if g else 'NOT_EVALUATED')
            decisions[sid] = dict(source=source, reason=reason, **({k: gate[(lead, sid)][k] for k in ('n', 'model_MAE', 'persistence_MAE', 'model_missed_4', 'persistence_missed_4')} if (lead, sid) in gate else {}))
            if source == 'MODEL':
                values[sid] = r['pred'] / .0064
            elif source == 'PERSISTENCE':
                values[sid] = pers / .0064
        return values, dict(rule=GATE_RULE, stations=decisions,
                            model_stations=sorted(s for s, d in decisions.items() if d['source'] == 'MODEL'),
                            persistence_stations=sorted(s for s, d in decisions.items() if d['source'] == 'PERSISTENCE'),
                            omitted_stations=sorted(s for s, d in decisions.items() if d['source'] is None))

    from scripts.research.train_daily_delivery_v3 import EXCLUDED_SPATIAL_STATIONS, propagate_spatial_v3
    boundary_g_l = {}
    inactive_rows = []
    for r in rows:
        sid, pers = r['station_id'], r['persistence']
        if pers is None:
            inactive_rows.append(r)
            continue
        if r['meteo_missing']:
            source, reason = 'PERSISTENCE', 'METEO_MISSING'
        else:
            g = gate.get((lead, sid))
            source, reason = ('MODEL', 'PASSED') if g and g['use_model'] else ('PERSISTENCE', g['reason'] if g else 'NOT_EVALUATED')
        decisions[sid] = dict(source=source, reason=reason, **({k: gate[(lead, sid)][k] for k in ('n', 'model_MAE', 'persistence_MAE', 'model_missed_4', 'persistence_missed_4')} if (lead, sid) in gate else {}))
        val_g_l = float(r['pred']) if source == 'MODEL' else float(pers)
        values[sid] = val_g_l / .0064
        if sid not in EXCLUDED_SPATIAL_STATIONS:
            boundary_g_l[sid] = val_g_l
    if observed_g_l:
        clean_obs = {
            sid: float(val)
            for sid, val in observed_g_l.items()
            if sid not in EXCLUDED_SPATIAL_STATIONS
            and sid in v3_spatial_ctx['snapped']
            and val is not None
            and math.isfinite(float(val))
        }
        if len(clean_obs) >= 4:
            boundary_g_l = clean_obs
        else:
            boundary_g_l.update(clean_obs)
    prop = propagate_spatial_v3(v3_spatial_ctx, boundary_g_l, [r['station_id'] for r in inactive_rows])
    for r in inactive_rows:
        sid = r['station_id']
        val = prop.get(sid)
        if val is not None and math.isfinite(val):
            decisions[sid] = dict(source='SPATIAL', reason='SPATIAL_PROPAGATION')
            values[sid] = float(val) / .0064
        else:
            decisions[sid] = dict(source=None, reason='NO_RECENT_OWN_HISTORY_NO_SPATIAL_SUPPORT')
    return values, dict(
        rule=GATE_RULE, stations=decisions,
        model_stations=sorted(s for s, d in decisions.items() if d['source'] == 'MODEL'),
        persistence_stations=sorted(s for s, d in decisions.items() if d['source'] == 'PERSISTENCE'),
        spatial_stations=sorted(s for s, d in decisions.items() if d['source'] == 'SPATIAL'),
        omitted_stations=sorted(s for s, d in decisions.items() if d['source'] is None),
    )


def reference_values(day, reference_date, kind='h07', family='RF', *, observed_g_l=None):
    origin,window=forecast_window(reference_date)
    if day not in window:
        raise WorkspaceError(422,'Ngày dự báo phải nằm từ T+1 đến T+7 so với ngày làm mốc.')
    if kind not in ('h07','peak2','morning') or family not in ('RF','MLP'):
        raise WorkspaceError(422,'Loại nhãn hoặc mô hình không được hỗ trợ.')
    data=bundle()
    if not data: raise WorkspaceError(503,'Chưa có gói mô hình đã huấn luyện.')
    manifest=data['manifest']; lead=window.index(day)+1
    # Evaluation fit predates these origins. Earlier dates require a clearly disclosed post-hoc reconstruction.
    retrospective=origin<date.fromisoformat(manifest['settings']['train_end'][kind])
    is_live_window=(day>=today().isoformat()) and (origin>=today()-timedelta(days=2))
    phase='deployment' if origin==today() or is_live_window or retrospective else 'evaluation'
    try:
        inferred=_infer(data['run'],data['manifest_json'],origin.isoformat(),kind,family,phase)
        gate=_gate_table(data['run'],data['manifest_json'],kind,family)
    except (OSError,ValueError,KeyError) as exc:
        raise WorkspaceError(503,'Không đọc được artifact hoặc đầu vào mô hình đã kiểm checksum.') from exc
    rows=[r for r in inferred['rows'] if r['h']==lead]
    v3_ctx=_v3_spatial_context() if manifest.get('version')=='DIRECT_DAILY_V3' else None
    values,gate_info=_apply_gate(rows,lead,gate,v3_spatial_ctx=v3_ctx,observed_g_l=observed_g_l)
    nature=('Tái dựng quá khứ bằng mô hình học dữ liệu về sau; không phải dự báo độc lập tại thời điểm đó.' if retrospective else
            'Ước lượng hồi cứu; đầu vào số đo dừng ở ngày tham chiếu, mô hình đánh giá đã được học trước ngày đó.' if phase=='evaluation' else
            'Dự báo tương lai trực tiếp bằng mô hình đã học dữ liệu hiện có; đầu vào số đo dừng ở ngày tham chiếu.')
    nature+=' Trạm × tầm mà mô hình chưa vượt persistence trên tập kiểm tra ghép cặp hiển thị số đo cuối (persistence).'
    if manifest.get('version')=='DIRECT_DAILY_V3':
        nature+=' Trạm chưa có số đo gần đây được truyền không gian theo mạng kênh 3 cửa biển.'
    return values,dict(
        status='POSTHOC_RECONSTRUCTION' if retrospective else 'HISTORICAL_SIMULATED_FORECAST' if phase=='evaluation' else 'TRAINED_DIRECT_FORECAST',
        version=manifest['version'],reference_date=origin.isoformat(),reference_dates=[origin.isoformat()],
        actual_lead_days=lead,artifact_phase=phase,computed_at=datetime.now(ZoneInfo('Asia/Ho_Chi_Minh')).isoformat(),
        nature=nature,training=summary(kind,family,lead),gate=gate_info,
        meteo_source=inferred['meteo_source'].split(':')[0],
        meteo_missing_stations=sorted(r['station_id'] for r in rows if r['meteo_missing']),
        live_overlay_rows=inferred.get('live_overlay_rows', 0),
        live_latest_date=inferred.get('live_latest_date'),
        missing_history_stations=sum(r['own_history_missing'] for r in rows),
        stations_without_recent_history=[r['station_id'] for r in rows if r['own_history_missing']],operational_use=False)


def values(day,kind='h07',family='RF',h=7,reference_date=None,*,observed_g_l=None):
    if reference_date is not None:
        return reference_values(day,reference_date,kind,family,observed_g_l=observed_g_l)
    data=bundle(); today_iso=datetime.now(ZoneInfo('Asia/Ho_Chi_Minh')).date().isoformat()
    future=day>today_iso
    rows=[]
    if data:
        if future and data['future']['issue_date']==today_iso:
            # same persistence gate as a reference-date request; never serve the raw stored records
            if day in forecast_window(today_iso)[1]:
                return reference_values(day,today_iso,kind,family,observed_g_l=observed_g_l)
        elif not future:
            rows=data['index'].get((kind,family,h,day),[])
    metadata=dict(status='TRAINED_DIRECT_FORECAST' if rows and future else 'TRAINED_HISTORICAL_ESTIMATE' if rows else 'NOT_AVAILABLE',
        version=(data or {}).get('manifest',{}).get('version'),
        actual_lead_days=rows[0]['h'] if rows else h, computed_at=(data or {}).get('future',{}).get('computed_at'),
        reference_dates=sorted({r['origin'] for r in rows}),
        nature='Mô hình RF/MLP mới: dự báo trực tiếp theo ngày đích, không lặp D+1. Quá khứ là ước tính hồi cứu ngoài tập học.',
        training=summary(kind,family,h) if data else None,
        missing_history_stations=sum(bool(r.get('own_history_missing')) for r in rows))
    return {r['station_id']:float(r['pred'])/.0064 for r in rows},metadata
