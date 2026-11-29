"""Score immutable issues against the first retrieved daily bulletin snapshot."""
from datetime import datetime
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from scripts.live.collect_live import read_rows,write_rows

SCORE_COLUMNS=['issue_id','station','h','target_date','observed_ec_mS_m','observed_first_seen_utc','eligible',
               'abs_error','persistence_abs_error','miss_ge_625','false_alarm_ge_625']

def instant(token): return datetime.fromisoformat(token.replace('Z','+00:00'))


def score_issues(issue_log=None,live_store=None,output=None):
    from scripts.prospective.run_daily_cycle import verify_log
    issue_log=issue_log or ROOT/'data/prospective/daily_issue_log.csv'
    live_store=live_store or ROOT/'data/live/ec_live_2026_27.csv'
    output=output or ROOT/'data/prospective/scores.csv'
    issues=verify_log(issue_log)
    labels={}
    for row in sorted(read_rows(live_store),key=lambda r:instant(r['retrieved_at_utc'])):
        if row['aggregation'] not in ('tidal_peak_am','tidal_peak_pm') or row.get('revised','').lower()=='true': continue
        key=(row['station'],row['observation_date'])
        when=row['retrieved_at_utc']
        if key not in labels: labels[key]=[float(row['ec_mS_m']),when]
        elif instant(when)==instant(labels[key][1]): labels[key][0]=max(labels[key][0],float(row['ec_mS_m']))
    import json
    protocol=json.loads((ROOT/'data/holdout/prospective_2026_27_protocol.json').read_text(encoding='utf-8'))
    scores=[]
    for issue in issues:
        key=issue['station'],issue['target_date']
        if issue['status']!='ISSUED' or key not in labels: continue
        observed,first=labels[key]
        eligible=(issue['protocol_id']==protocol['protocol_id'] and instant(issue['issued_at_utc'])<instant(first)
                  and protocol['season'][0]<=issue['issue_date']<=protocol['season'][1]
                  and protocol['season'][0]<=issue['target_date']<=protocol['season'][1])
        predicted=float(issue['ec_mS_m']); baseline=float(issue['persistence_ec_mS_m'])
        scores.append(dict(issue_id=issue['issue_id'],station=issue['station'],h=issue['h'],target_date=issue['target_date'],
                           observed_ec_mS_m=observed,observed_first_seen_utc=first,eligible=eligible,
                           abs_error=abs(predicted-observed),persistence_abs_error=abs(baseline-observed),
                           miss_ge_625=int(observed>=625 and predicted<625),false_alarm_ge_625=int(observed<625 and predicted>=625)))
    write_rows(output,scores,SCORE_COLUMNS)
    return scores


if __name__=='__main__': print(len(score_issues()))
