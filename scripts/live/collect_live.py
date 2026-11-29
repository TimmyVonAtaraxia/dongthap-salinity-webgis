"""Timestamped, immutable source runs and append-only live observations."""
import argparse
import csv
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
LIVE = ROOT / 'data/live'
EC_COLUMNS = ['station','observation_date','observation_time_local','aggregation','ec_mS_m',
              'source_id','source_file','source_row','retrieved_at_utc','first_seen_utc','revised']


def utcnow():
    return datetime.now(timezone.utc)


def stamp(now):
    if now.tzinfo is None:
        raise ValueError('UTC-aware time required')
    return now.astimezone(timezone.utc).isoformat(timespec='microseconds').replace('+00:00','Z')


def read_rows(path):
    if not path.exists():
        return []
    with path.open(encoding='utf-8-sig', newline='') as stream:
        return list(csv.DictReader(stream))


def write_rows(path, rows, columns):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w',encoding='utf-8',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=columns,extrasaction='ignore',lineterminator='\n')
        writer.writeheader(); writer.writerows(rows)


def collect(source: str, since: date, now_utc: datetime) -> Path:
    from scripts.live.sources import fetch_source
    # now_utc scopes the request, never backdates actual retrieval availability.
    folder=LIVE/source/utcnow().strftime('%Y%m%dT%H%M%S%fZ')
    (folder/'raw').mkdir(parents=True,exist_ok=False)
    manifest=dict(source=source,requested_at_utc=stamp(now_utc),retrieved_at_utc=stamp(utcnow()),
                  since=since.isoformat(),files=[],errors=[],normalized_rows=0)
    rows=[]
    try:
        rows,features=fetch_source(source,since,now_utc,folder,manifest)
        retrieved=stamp(utcnow())
        for row in rows:
            row.setdefault('retrieved_at_utc',retrieved)
        for row in features:
            row.setdefault('retrieved_at_utc',retrieved)
        columns=sorted(set().union(*(r.keys() for r in features))) if features else ['retrieved_at_utc']
        write_rows(folder/'features.csv',features,columns)
    except Exception as exc:
        manifest['errors'].append({'error':f'{type(exc).__name__}: {exc}'})
    for row in rows:
        row.setdefault('retrieved_at_utc',stamp(utcnow()))
    write_rows(folder/'normalized.csv',rows,EC_COLUMNS)
    manifest['normalized_rows']=len(rows)
    manifest['completed_at_utc']=stamp(utcnow())
    for path in folder.glob('*.csv'):
        manifest['files'].append(dict(file=path.name,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
    (folder/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return folder


def merge_live(run_dirs: list[Path], store: Path) -> dict:
    existing=read_rows(store)
    incoming=[row for folder in run_dirs for row in read_rows(folder/'normalized.csv')]
    def identity(row):
        return tuple(str(row.get(k,'')) for k in ('station','observation_date','aggregation','ec_mS_m','retrieved_at_utc','source_file','source_row'))
    known={identity(row) for row in existing}
    first={};latest={};added=[]
    # Replay chronologically, retaining transitions (including 100 -> 200 -> 100).
    for row in sorted(existing+incoming,key=lambda r:r['retrieved_at_utc']):
        when=row['retrieved_at_utc']
        if not when.endswith('Z'):
            raise ValueError('retrieved_at_utc must end in Z')
        datetime.fromisoformat(when.replace('Z','+00:00'))
        key=tuple(row[k] for k in ('station','observation_date','aggregation'))
        value=float(row['ec_mS_m'])
        import math
        if not math.isfinite(value) or value<0:
            raise ValueError('Invalid live EC')
        first.setdefault(key,when)
        changed=key not in latest or value!=latest[key]
        revised=key in latest
        latest[key]=value
        if identity(row) in known or not changed:
            continue
        row['revised']=revised
        row['first_seen_utc']=first[key]
        known.add(identity(row))
        added.append(row)
    store.parent.mkdir(parents=True,exist_ok=True)
    with store.open('a',encoding='utf-8',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=EC_COLUMNS,extrasaction='ignore',lineterminator='\n')
        if stream.tell()==0: writer.writeheader()
        writer.writerows(added)
    return {'added':len(added),'total':len(existing)+len(added)}


def replay_runs(live_root,store):
    folders=sorted({p.parent for p in live_root.glob('**/normalized.csv') if (p.parent/'manifest.json').exists()})
    return merge_live(folders,store)


def main():
    from scripts.live.sources import SOURCES
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',choices=SOURCES)
    parser.add_argument('--since',type=date.fromisoformat,default=date(2026,11,1))
    args=parser.parse_args()
    replay_runs(LIVE,LIVE/'ec_live_2026_27.csv')
    folder=collect(args.source,args.since,utcnow())
    result=merge_live([folder],LIVE/'ec_live_2026_27.csv')
    # Separate EC sample store for monthly post-2023 checks.
    mrc_rows=[r for r in read_rows(LIVE/'ec_live_2026_27.csv') if r['source_id']=='mrc'
              and r['observation_date']>'2023-12-31']
    write_rows(LIVE/'mrc_ec_new.csv',mrc_rows,EC_COLUMNS)
    print(json.dumps(dict(run=str(folder.relative_to(ROOT)),**result)))


if __name__=='__main__': main()
