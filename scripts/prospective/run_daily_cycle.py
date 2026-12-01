"""One real-time attempt per local day, with a verifiable append-only issue chain."""
import csv
from datetime import date,datetime,timedelta,timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from zoneinfo import ZoneInfo

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from fastapi import HTTPException
from backend.services import daily_forecast
from scripts.live.collect_live import LIVE,collect,merge_live,replay_runs,read_rows,stamp,utcnow,write_rows,EC_COLUMNS
from scripts.live.features import build_live_features

PROTOCOL=ROOT/'data/holdout/prospective_2026_27_protocol.json'
PROTOCOL_V2=ROOT/'data/holdout/prospective_2026_27_protocol_v2.json'
LOG=ROOT/'data/prospective/daily_issue_log.csv'
LOCK=LOG.parent/'cycle.lock'
RUNS_DIR=LOG.parent/'runs'
ANCHORS=LOG.parent/'log_anchors.csv'
# The scheduled task runs with ExecutionTimeLimit = 1 hour (scripts/prospective/register_task.ps1), so a lock
# older than 2 hours cannot belong to a live cycle: it is orphaned (killed process, power loss).
STALE_LOCK_HOURS=2
COLUMNS=['issue_id','protocol_id','issued_at_utc','issue_date','station','h','target_date','status','model','ec_mS_m',
         'persistence_ec_mS_m','ec_age_days','fallback_reason','features_json','feature_sources_json','model_sha256',
         'prev_row_sha256','row_sha256']


def protocol_path(issue_date=None):
    day=issue_date or local_day(utcnow()).isoformat()
    return PROTOCOL_V2 if day >= '2026-12-01' else PROTOCOL


def protocol(issue_date=None):
    path=protocol_path(issue_date)
    p=json.loads(path.read_text(encoding='utf-8'))
    committed=subprocess.check_output(['git','show','HEAD:'+path.relative_to(ROOT).as_posix()],cwd=ROOT)
    if committed!=path.read_bytes(): raise ValueError('Protocol must be committed before issuing')
    registry=(ROOT/p['registry_path']).read_bytes()
    if hashlib.sha256(registry).hexdigest()!=p['registry_sha256']: raise ValueError('Frozen registry changed')
    for station,entry in json.loads(registry)['models'].items():
        for key in ('model','manifest'):
            if hashlib.sha256((ROOT/entry[key+'_path']).read_bytes()).hexdigest()!=p[key+'_sha256'][station]:
                raise ValueError('Frozen artifact changed')
    return p


def local_day(now):
    if now.tzinfo is None: raise ValueError('Timezone-aware time required')
    return now.astimezone(ZoneInfo('Asia/Ho_Chi_Minh')).date()


def validate_issue_date(issue_date,now):
    if date.fromisoformat(issue_date)!=local_day(now): raise ValueError('No backfilled/future issues permitted')


def row_hash(row):
    return hashlib.sha256(json.dumps({k:row.get(k,'') for k in COLUMNS if k!='row_sha256'},sort_keys=True,
                                    ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def verify_log(path=LOG):
    previous='';rows=read_rows(Path(path));keys=set()
    for row in rows:
        if row['prev_row_sha256']!=previous or row_hash(row)!=row['row_sha256']: raise ValueError('Issue log hash chain broken')
        key=(row['protocol_id'],row['issue_date'],row['station'],row['h'])
        if key in keys: raise ValueError('Duplicate issue key')
        keys.add(key);previous=row['row_sha256']
    return rows


def append_issue(path,row):
    rows=verify_log(path)
    return append_verified(path,row,rows)


def append_verified(path,row,rows):
    path=Path(path)
    normalized={key:str(row[key]) if row.get(key) is not None else '' for key in COLUMNS}
    key=tuple(normalized[k] for k in ('protocol_id','issue_date','station','h'))
    if any(tuple(r[k] for k in ('protocol_id','issue_date','station','h'))==key for r in rows): return False
    normalized['prev_row_sha256']=rows[-1]['row_sha256'] if rows else ''
    normalized['row_sha256']=row_hash(normalized)
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('a',encoding='utf-8',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=COLUMNS,lineterminator='\n')
        if stream.tell()==0: writer.writeheader()
        writer.writerow(normalized)
        stream.flush()
        import os
        os.fsync(stream.fileno())
    rows.append(normalized)
    return True


def record_missed(path,now):
    p=json.loads(protocol_path(local_day(now).isoformat()).read_text(encoding='utf-8'))
    rows=verify_log(path)
    day=date.fromisoformat(p['season'][0])
    stop=min(local_day(now),date.fromisoformat(p['season'][1])+timedelta(days=1))
    known={(r['protocol_id'],r['issue_date'],r['station'],int(r['h'])) for r in rows}
    while day<stop:
        p=json.loads(protocol_path(day.isoformat()).read_text(encoding='utf-8'))
        for station in p['stations']:
            for h in p['horizons']:
                if (p['protocol_id'],day.isoformat(),station,h) in known: continue
                append_verified(path,dict(issue_id=f'{p["protocol_id"]}:{day}:{station}:{h}',protocol_id=p['protocol_id'],
                                      issued_at_utc=stamp(now),issue_date=day.isoformat(),station=station,h=h,
                                      target_date=(day+timedelta(days=h)).isoformat(),status='MISSED_ISSUE'),rows)
        day+=timedelta(days=1)


def make_issue(station,h,now):
    day=local_day(now).isoformat(); validate_issue_date(day,now)
    p=json.loads(protocol_path(day).read_text(encoding='utf-8'))
    features,sources=build_live_features(station,day,h,now)
    row=dict(issue_id=f'{p["protocol_id"]}:{day}:{station}:{h}',protocol_id=p['protocol_id'],issued_at_utc=stamp(now),
             issue_date=day,station=station,h=h,target_date=(local_day(now)+timedelta(days=h)).isoformat(),
             ec_age_days=features.get('ec_age_days'),persistence_ec_mS_m=features.get('ec_last_published'),
             features_json=json.dumps(features,sort_keys=True,allow_nan=False),
             feature_sources_json=json.dumps(sources,sort_keys=True,ensure_ascii=False,allow_nan=False),
             model_sha256=p['model_sha256'][station])
    try:
        result=daily_forecast.predict(station,day,h,as_of_utc=now)
        row.update(status='ISSUED',model=result['model'],ec_mS_m=result['ec_mS_m'],fallback_reason=result['fallback_reason'])
    except HTTPException as exc:
        if exc.status_code!=422: raise
        row.update(status='REJECTED_STALE' if isinstance(exc.detail,str) and 'đã cũ' in exc.detail else 'REJECTED_MISSING',
                   fallback_reason=json.dumps(exc.detail,ensure_ascii=False))
    return row


def run_event(stage, **fields):
    """Append one STAGE event for the scheduled wrapper (INC-20261201-SCHEDULER-01); no effect outside it.

    TLCN_EVENTS_PATH and TLCN_RUN_ID are set by run_cycle.ps1. The line is flushed and synced to disk at once,
    so the stages reached survive an abrupt end. A failure to write the event never changes the cycle."""
    import os
    path=os.environ.get('TLCN_EVENTS_PATH')
    if not path: return
    record={'event':'STAGE','stage':stage,'run_id':os.environ.get('TLCN_RUN_ID',''),'pid':os.getpid(),
            'at_utc':stamp(utcnow()),**fields}
    try:
        with open(path,'a',encoding='utf-8',newline='\n') as stream:
            stream.write(json.dumps(record,ensure_ascii=False,sort_keys=True,default=str)+'\n')
            stream.flush(); os.fsync(stream.fileno())
    except OSError:
        pass


class CycleLocked(RuntimeError):
    """Another cycle holds a lock younger than STALE_LOCK_HOURS; nothing is issued or written to the log."""


def log_event(runs_dir,event,**fields):
    runs_dir=Path(runs_dir); runs_dir.mkdir(parents=True,exist_ok=True)
    record={'event':event,'at_utc':stamp(utcnow()),**fields}
    with (runs_dir/'lock_events.jsonl').open('a',encoding='utf-8',newline='\n') as stream:
        stream.write(json.dumps(record,ensure_ascii=False,sort_keys=True)+'\n')


def _compact(moment):
    return moment.astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ')


def acquire_lock(lock_path,now_utc,runs_dir):
    """Create the cycle lock, recovering an orphaned one.

    A lock at least STALE_LOCK_HOURS old is orphaned: the scheduled task is limited to 1 hour of run time, so
    no live cycle can still own it. Such a lock is moved (never deleted) to runs_dir/stale_locks/, the event is
    logged to runs_dir/lock_events.jsonl and the lock is taken again exactly once. A younger lock raises
    CycleLocked after logging LOCK_HELD. The lock age comes from its JSON acquired_at_utc, else the file mtime.
    """
    import os
    lock_path=Path(lock_path); runs_dir=Path(runs_dir)
    lock_path.parent.mkdir(parents=True,exist_ok=True)
    payload=json.dumps({'acquired_at_utc':stamp(now_utc),'pid':os.getpid()})
    for attempt in (0,1):
        try:
            with lock_path.open('x',encoding='utf-8') as stream: stream.write(payload)
            return lock_path
        except FileExistsError:
            if attempt: raise
        content=lock_path.read_text(encoding='utf-8',errors='replace')
        try: acquired=datetime.fromisoformat(json.loads(content)['acquired_at_utc'].replace('Z','+00:00'))
        except (ValueError,KeyError,TypeError,AttributeError):
            acquired=datetime.fromtimestamp(lock_path.stat().st_mtime,timezone.utc)
        age_hours=(now_utc-acquired).total_seconds()/3600
        if age_hours<STALE_LOCK_HOURS:
            log_event(runs_dir,'LOCK_HELD',lock_acquired_at_utc=stamp(acquired),age_hours=round(age_hours,3),lock_content=content)
            raise CycleLocked(f'cycle.lock held since {stamp(acquired)}')
        stale=runs_dir/'stale_locks'; stale.mkdir(parents=True,exist_ok=True)
        target=stale/f'cycle.lock.{_compact(acquired)}.{_compact(now_utc)}'
        lock_path.replace(target)
        log_event(runs_dir,'STALE_LOCK_RECOVERED',lock_acquired_at_utc=stamp(acquired),age_hours=round(age_hours,3),
                  lock_content=content,moved_to=str(target))


def run_daily_cycle(now_utc: datetime) -> dict:
    p=protocol(local_day(now_utc).isoformat())
    validate_issue_date(local_day(now_utc).isoformat(),utcnow())
    acquire_lock(LOCK,utcnow(),RUNS_DIR)
    run_event('LOCK_ACQUIRED')
    try:
        return cycle_body(now_utc)
    finally:
        LOCK.unlink(missing_ok=True)
        run_event('LOCK_RELEASED')


def cycle_body(now_utc):
    """Unchanged cycle steps; runs only while the lock is held."""
    from scripts.live.sources import SOURCES
    from scripts.prospective.score_issues import score_issues
    from scripts.prospective.anchor_log import AnchorMismatch, verify_anchors, write_anchor
    verify_log(LOG); run_event('LOG_VERIFIED')
    if ANCHORS.exists():  # first cycle after deployment: no anchor yet, only write one at the end
        try: verify_anchors(LOG,ANCHORS)
        except AnchorMismatch as exc:
            log_event(RUNS_DIR,'ANCHOR_MISMATCH',errors=exc.errors)
            raise
    run_event('ANCHORS_VERIFIED')
    replay_runs(LIVE,LIVE/'ec_live_2026_27.csv'); run_event('LIVE_REPLAYED')
    runs=[]
    for source in SOURCES:
        folder=collect(source,local_day(now_utc)-timedelta(days=30),utcnow())
        merge_live([folder],LIVE/'ec_live_2026_27.csv');runs.append(str(folder.relative_to(ROOT)))
        run_event('SOURCE_COLLECTED',folder=str(folder.relative_to(ROOT)))
    write_rows(LIVE/'mrc_ec_new.csv',[r for r in read_rows(LIVE/'ec_live_2026_27.csv') if r['source_id']=='mrc' and r['observation_date']>'2023-12-31'],EC_COLUMNS)
    now=utcnow();p=protocol(local_day(now).isoformat());record_missed(LOG,now)
    existing={(r['protocol_id'],r['issue_date'],r['station'],int(r['h'])) for r in verify_log(LOG)}
    count=0
    for station in p['stations']:
        for h in p['horizons']:
            if (p['protocol_id'],local_day(now).isoformat(),station,h) not in existing:
                count+=append_issue(LOG,make_issue(station,h,utcnow()))
    run_event('ISSUES_APPENDED',new_attempts=count)
    scores=score_issues(); run_event('SCORED',scores=len(scores))
    anchored=write_anchor(LOG,LIVE/'ec_live_2026_27.csv',ANCHORS,utcnow()); run_event('ANCHOR_CHECKED',anchor_written=anchored)
    return {'new_attempts':count,'scores':len(scores),'runs':runs,'anchor_written':anchored}


if __name__=='__main__':
    run_event('PY_START')
    try:
        result=run_daily_cycle(utcnow())
        print(json.dumps(result,ensure_ascii=False)); run_event('PY_END',result=result)
    except CycleLocked:
        print(json.dumps({'status':'LOCK_HELD'})); run_event('PY_END',result={'status':'LOCK_HELD'})
    except BaseException as error:
        run_event('PY_ERROR',error=f'{type(error).__name__}: {error}')
        raise
