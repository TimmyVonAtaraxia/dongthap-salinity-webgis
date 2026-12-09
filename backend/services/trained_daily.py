"""Serve stored predictions and reference-date inference; never fit models in HTTP requests."""
import csv
from datetime import date, datetime, timedelta
import gzip
import hashlib
import json
import math
from collections import defaultdict
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from backend.services import research_forecast
from backend.services.workspace import WorkspaceError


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
        historical=list(csv.DictReader(gzip.decompress(payload['historical.csv.gz']).decode('utf-8').splitlines()))
        metrics=list(csv.DictReader(payload['metrics.csv'].decode('utf-8').splitlines()))
        index={}
        for r in historical:
            index.setdefault((r['target_type'],r['family'],int(r['h']),r['target_date']),[]).append(r)
        paired=defaultdict(lambda:defaultdict(lambda:[0,0.,0.]))
        for artifact in manifest['artifacts']:
            name=f"evaluation_{artifact['kind']}_{artifact['family']}.csv.gz"
            raw=(run/name).read_bytes()
            if hashlib.sha256(raw).hexdigest()!=manifest['files'][name]: raise ValueError('Evaluation checksum mismatch')
            for r in csv.DictReader(gzip.decompress(raw).decode('utf-8').splitlines()):
                if r['scenario']!='NATURAL' or not r['persistence']: continue
                old=float(r['persistence'])
                if not math.isfinite(old): continue
                values=paired[(artifact['kind'],artifact['family'],int(r['h']))][r['station_id']]
                values[0]+=1; values[1]+=abs(float(r['pred'])-float(r['y'])); values[2]+=abs(old-float(r['y']))
        paired_scores={key:dict(n=sum(v[0] for v in stations.values()),stations=len(stations),
            model_macro_MAE=sum(v[1]/v[0] for v in stations.values())/len(stations),
            persistence_macro_MAE=sum(v[2]/v[0] for v in stations.values())/len(stations)) for key,stations in paired.items()}
        return dict(manifest=manifest,run=str(run),future=json.loads(payload['future.json']),index=index,metrics=metrics,paired=paired_scores)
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
    return dict(status='TRAINED_AND_EVALUATED',version=data['manifest']['version'],kind=kind,family=family,h=h,
        created_at=data['manifest']['settings']['created_at'],scores=scores,
        artifact=next((dict(kind=a['kind'],family=a['family'],fit_rows=a['fit_rows']) for a in data['manifest']['artifacts'] if a['kind']==kind and a['family']==family),None),
        paired_test=data['paired'].get((kind,family,h)),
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
def _context(run, input_hash):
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
    return training,table,stations,legacy,training.load_tides()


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
    training,table,stations,legacy,tides=_context(run,manifest['files']['input_targets.csv.gz'])
    own=table[table.target_type==kind]
    index=training.series_index(own)
    name=f'{phase}_{kind}_{family}.joblib'
    artifact=_artifact(run,name,manifest['files'][name])
    ids=artifact.get('station_ids') or legacy
    columns=training.CORE+[f'station_{i}' for i in range(len(ids))]
    if artifact['columns']!=columns: raise ValueError('Station feature schema mismatch')
    rows=[]
    for unit in sorted(own.station_id.unique()):
        for lead in range(1,8):
            rows.append(dict(station_id=unit,**training.features(unit,pd.Timestamp(origin),lead,index,stations,ids,tides,kind=kind)))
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
    try:
        all_rows=_infer(data['run'],json.dumps(manifest,sort_keys=True),origin.isoformat(),kind,family,phase)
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
