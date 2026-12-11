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
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from backend.services import openmeteo_live, research_forecast
from backend.services.workspace import WorkspaceError

_LIVE_METEO_TTL_OK = 900.0
_LIVE_METEO_TTL_ERR = 60.0
_LIVE_METEO_CACHE: dict[str, tuple[float, dict | None]] = {}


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
    return _load(str(folder),path.stat().st_mtime_ns)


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
def _context(run, input_hash, meteo_hash=''):
    import io
    import pandas as pd
    from scripts.research import train_daily_delivery as training
    from backend.services import station_research
    raw=_verified(run,'input_targets.csv.gz',input_hash)
    table=pd.read_csv(io.BytesIO(raw),compression='gzip',parse_dates=['date'])
    stations=station_research.snapshot()['stations']
    # runs before 10/12/2026 stored no station_ids: their one-hot order is the research catalogue of that time,
    # i.e. every station except the staging-supplement ones
    legacy=sorted(sid for sid,s in stations.items() if not s.get('supplement'))
    meteo=None
    if meteo_hash:
        meteo_raw = training.METEO_CSV.read_bytes()
        if hashlib.sha256(meteo_raw).hexdigest() != meteo_hash:
            raise ValueError('Meteo archive checksum mismatch')
        meteo = training.load_meteo(training.METEO_CSV)
    return training,table,stations,legacy,training.load_tides(),meteo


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
    if meteo is None:
        return None
    max_date = (meteo.get('__meta__') or {}).get('max_date')
    if not max_date or origin_iso <= max_date:
        return meteo
    overlay = _fetch_live_meteo_window()
    if not overlay:
        return meteo
    merged = {k: (dict(v) if isinstance(v, dict) and k != '__meta__' else v) for k, v in meteo.items()}
    for code, days_map in overlay.items():
        slot = merged.setdefault(code, {})
        for ord_day, row in days_map.items():
            if row.get('wind_max') is not None and row.get('onshore') is not None and row.get('msl') is not None:
                slot.setdefault(ord_day, row)
    return merged


@lru_cache(maxsize=12)
def _artifact(run, name, checksum):
    import io
    import joblib
    # Deserialize only a checksum-verified artifact from the local training run.
    return joblib.load(io.BytesIO(_verified(run,name,checksum)))


@lru_cache(maxsize=128)
def _infer(run, manifest_json, origin, kind, family, phase):
    import pandas as pd
    manifest=json.loads(manifest_json)
    meteo_hash=manifest.get('settings',{}).get('meteo_sha256') or ''
    training,table,stations,legacy,tides,meteo=_context(run,manifest['files']['input_targets.csv.gz'],meteo_hash)
    own=table[table.target_type==kind]
    index=training.series_index(own)
    name=f'{phase}_{kind}_{family}.joblib'
    artifact=_artifact(run,name,manifest['files'][name])
    ids=artifact.get('station_ids') or legacy
    use_meteo=bool(artifact.get('meteo_features'))
    if use_meteo and list(artifact['meteo_features'])!=list(training.METEO_FEATURES):
        raise ValueError('Meteo feature schema mismatch')
    columns=training.CORE+(training.METEO_FEATURES if use_meteo else [])+[f'station_{i}' for i in range(len(ids))]
    if artifact['columns']!=columns: raise ValueError('Station feature schema mismatch')
    meteo_ctx=_meteo_for_origin(meteo,origin) if use_meteo else None
    rows=[]
    for unit in sorted(own.station_id.unique()):
        for lead in range(1,8):
            rows.append(dict(station_id=unit,**training.features(unit,pd.Timestamp(origin),lead,index,stations,ids,tides,kind=kind,meteo=meteo_ctx)))
    frame=pd.DataFrame(rows)
    pred=training.predict(artifact,frame,columns)
    if not all(math.isfinite(float(p)) and float(p)>=0 for p in pred):
        raise ValueError('Invalid model prediction')
    return [dict(station_id=r.station_id,h=int(r.h),pred=float(p),own_history_missing=bool(r.own_missing))
            for r,p in zip(frame.itertuples(),pred)]


def reference_values(day, reference_date, kind='h07', family='RF'):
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
    phase='deployment' if origin==today() or retrospective else 'evaluation'
    rows=None
    if phase=='deployment' and not retrospective and data['future'].get('issue_date')==origin.isoformat():
        cached=data['future_index'].get((kind,family,origin.isoformat(),day,lead))
        if cached and all(math.isfinite(float(r['pred'])) and float(r['pred'])>=0 for r in cached):
            rows=[dict(station_id=r['station_id'],pred=float(r['pred']),own_history_missing=bool(r.get('own_history_missing'))) for r in cached]
    if rows is None:
        try:
            all_rows=_infer(data['run'],data['manifest_json'],origin.isoformat(),kind,family,phase)
        except (OSError,ValueError,KeyError) as exc:
            raise WorkspaceError(503,'Không đọc được artifact hoặc đầu vào mô hình đã kiểm checksum.') from exc
        rows=[r for r in all_rows if r['h']==lead]
    nature=('Tái dựng quá khứ bằng mô hình học dữ liệu về sau; không phải dự báo độc lập tại thời điểm đó.' if retrospective else
            'Ước lượng hồi cứu; đầu vào số đo dừng ở ngày tham chiếu, mô hình đánh giá đã được học trước ngày đó.' if phase=='evaluation' else
            'Dự báo tương lai trực tiếp bằng mô hình đã học dữ liệu hiện có; đầu vào số đo dừng ở ngày tham chiếu.')
    return {r['station_id']:r['pred']/.0064 for r in rows},dict(
        status='POSTHOC_RECONSTRUCTION' if retrospective else 'HISTORICAL_SIMULATED_FORECAST' if phase=='evaluation' else 'TRAINED_DIRECT_FORECAST',
        version=manifest['version'],reference_date=origin.isoformat(),reference_dates=[origin.isoformat()],
        actual_lead_days=lead,artifact_phase=phase,computed_at=datetime.now(ZoneInfo('Asia/Ho_Chi_Minh')).isoformat(),
        nature=nature,training=summary(kind,family,lead),
        missing_history_stations=sum(r['own_history_missing'] for r in rows),
        stations_without_recent_history=[r['station_id'] for r in rows if r['own_history_missing']],operational_use=False)


def values(day,kind='h07',family='RF',h=7,reference_date=None):
    if reference_date is not None:
        return reference_values(day,reference_date,kind,family)
    data=bundle(); today=datetime.now(ZoneInfo('Asia/Ho_Chi_Minh')).date().isoformat()
    future=day>today
    rows=[]
    if data:
        if future and data['future']['issue_date']==today:
            rows=[r for r in data['future']['records'] if (r['target_type'],r['family'],r['valid_date'])==(kind,family,day)]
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
