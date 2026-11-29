"""Score V2 against independently first-seen AM/PM peaks; retain V1 semantics."""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from scripts.live.collect_live import read_rows,write_rows,utcnow

SCORE_COLUMNS=['issue_id','station','h','target_date','observed_ec_mS_m','observed_first_seen_utc','eligible',
               'abs_error','persistence_abs_error','miss_ge_625','false_alarm_ge_625',
               'protocol_id','label_status','am_ec_mS_m','pm_ec_mS_m','am_first_seen_utc','pm_first_seen_utc',
               'label_complete_at_utc','label_deadline_utc']

def instant(token): return datetime.fromisoformat(token.replace('Z','+00:00'))


def v2_labels(rows,now_utc,targets=()):
    if now_utc.tzinfo is None: raise ValueError('Timezone-aware scoring time required')
    peaks={key:{} for key in targets}
    for row in sorted(rows,key=lambda r:instant(r['retrieved_at_utc'])):
        if row['aggregation'] not in ('tidal_peak_am','tidal_peak_pm'): continue
        if instant(row['retrieved_at_utc'])>now_utc: continue
        key=row['station'],row['observation_date']
        # Per-peak first value, independent of arrival of the other peak/revisions.
        peaks.setdefault(key,{}).setdefault(row['aggregation'],row)
    labels={}
    for key,part in peaks.items():
        deadline=datetime.combine(date.fromisoformat(key[1])+timedelta(days=4),time(),ZoneInfo('Asia/Ho_Chi_Minh'))
        am,pm=(part.get(k) for k in ('tidal_peak_am','tidal_peak_pm'))
        firsts=[row.get('first_seen_utc') or row['retrieved_at_utc'] for row in (am,pm) if row]
        complete_at=max(firsts,key=instant) if am and pm else None
        complete=complete_at is not None and instant(complete_at)<deadline
        status='COMPLETE' if complete else 'PARTIAL' if now_utc>=deadline else 'PENDING'
        values=[float(row['ec_mS_m']) for row in (am,pm) if row]
        from datetime import timezone
        labels[key]=dict(observed_ec_mS_m=max(values) if values else None,
                         observed_first_seen_utc=min(firsts,key=instant) if firsts else None,
                         label_status=status,am_ec_mS_m=float(am['ec_mS_m']) if am else None,
                         pm_ec_mS_m=float(pm['ec_mS_m']) if pm else None,
                         am_first_seen_utc=(am.get('first_seen_utc') or am['retrieved_at_utc']) if am else None,
                         pm_first_seen_utc=(pm.get('first_seen_utc') or pm['retrieved_at_utc']) if pm else None,
                         label_complete_at_utc=complete_at,
                         label_deadline_utc=deadline.astimezone(timezone.utc).isoformat().replace('+00:00','Z'))
    return labels


def score_issues(issue_log=None,live_store=None,output=None,now_utc=None):
    from scripts.prospective.run_daily_cycle import verify_log
    issue_log=Path(issue_log or ROOT/'data/prospective/daily_issue_log.csv')
    live_store=Path(live_store or ROOT/'data/live/ec_live_2026_27.csv')
    output=Path(output or ROOT/'data/prospective/scores.csv')
    now_utc=now_utc or utcnow()
    issues=verify_log(issue_log)
    live=read_rows(live_store)
    paired=v2_labels(live,now_utc,[(i['station'],i['target_date']) for i in issues if i['protocol_id'].endswith('_V2') and i['status']=='ISSUED'])
    labels={}
    for row in sorted(live,key=lambda r:instant(r['retrieved_at_utc'])):
        if row['aggregation'] not in ('tidal_peak_am','tidal_peak_pm') or row.get('revised','').lower()=='true': continue
        key=(row['station'],row['observation_date'])
        when=row['retrieved_at_utc']
        if key not in labels: labels[key]=[float(row['ec_mS_m']),when]
        elif instant(when)==instant(labels[key][1]): labels[key][0]=max(labels[key][0],float(row['ec_mS_m']))
    protocol=json.loads((ROOT/'data/holdout/prospective_2026_27_protocol.json').read_text(encoding='utf-8'))
    protocol_v2=json.loads((ROOT/'data/holdout/prospective_2026_27_protocol_v2.json').read_text(encoding='utf-8'))
    scores=[]
    for issue in issues:
        key=issue['station'],issue['target_date']
        if issue['status']!='ISSUED': continue
        if issue['protocol_id']==protocol_v2['protocol_id']:
            p=protocol_v2;label=paired[key]
            observed,first=label['observed_ec_mS_m'],label['observed_first_seen_utc']
            complete=label['label_status']=='COMPLETE'
        elif issue['protocol_id']==protocol['protocol_id'] and key in labels:
            p=protocol;observed,first=labels[key];label={'label_status':'LEGACY_SNAPSHOT'};complete=True
        else: continue
        eligible=bool(complete and first and instant(issue['issued_at_utc'])<instant(first)
                      and p['season'][0]<=issue['issue_date']<=p['season'][1]
                      and p['season'][0]<=issue['target_date']<=p['season'][1])
        predicted=float(issue['ec_mS_m']); baseline=float(issue['persistence_ec_mS_m'])
        scores.append(dict(issue_id=issue['issue_id'],station=issue['station'],h=issue['h'],target_date=issue['target_date'],
                           observed_ec_mS_m=observed,observed_first_seen_utc=first,eligible=eligible,
                           abs_error=abs(predicted-observed) if observed is not None else None,
                           persistence_abs_error=abs(baseline-observed) if observed is not None else None,
                           miss_ge_625=int(observed>=625 and predicted<625) if observed is not None else None,
                           false_alarm_ge_625=int(observed<625 and predicted>=625) if observed is not None else None,
                           protocol_id=issue['protocol_id'],**{k:v for k,v in label.items() if k not in ('observed_ec_mS_m','observed_first_seen_utc')}))
    write_rows(output,scores,SCORE_COLUMNS)
    write_rows(output.with_name('partial_scores.csv'),[r for r in scores if r['label_status']=='PARTIAL'],SCORE_COLUMNS)
    return scores


if __name__=='__main__': print(len(score_issues()))
