"""As-of feature vintages: live snapshots only, apart from frozen EC and FES."""
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math

from backend.domain import daily_ec
from scripts.live.collect_live import LIVE, ROOT, read_rows, stamp


def instant(token): return datetime.fromisoformat(token.replace('Z','+00:00'))


def build_live_features(station,issue_date,h,as_of_utc,version='v2'):
    if as_of_utc.tzinfo is None: raise ValueError('as_of_utc must be timezone aware')
    issue=date.fromisoformat(issue_date)
    study=daily_ec.feature_table(version)
    features=dict.fromkeys(study.features)
    sources={k:{'status':'MISSING_AS_OF_ISSUE'} for k in study.features}
    frozen=json.loads((ROOT/'data/holdout/prospective_2026_27_protocol.json').read_text(encoding='utf-8'))
    if as_of_utc >= instant(frozen['frozen_at_utc']):
        latest=study.peaks.latest(station,issue_date)
        if latest:
            for k in ('ec_last_published','ec_age_days'):
                features[k]=latest[k]
                sources[k]={'source':'frozen_training_bulletins','file':daily_ec.EC_FILE.relative_to(ROOT).as_posix(),
                            'known_by_utc':frozen['frozen_at_utc'],'observation_date':latest['observation_date']}
    live=[r for r in read_rows(LIVE/'ec_live_2026_27.csv')
          if r['station']==station and r['aggregation'] in daily_ec.PEAK_AGGREGATIONS
          and r['observation_date']<=issue_date and instant(r['first_seen_utc'])<=as_of_utc
          and instant(r['retrieved_at_utc'])<=as_of_utc]
    if live:
        newest=max(r['observation_date'] for r in live)
        # Use latest retrieved version per peak, then maximum peak for that day.
        versions={}
        for r in sorted(live,key=lambda r:instant(r['retrieved_at_utc'])):
            if r['observation_date']==newest: versions[r['aggregation']]=r
        peak=max(versions.values(),key=lambda r:float(r['ec_mS_m']))
        if features.get('ec_age_days') is None or (issue-date.fromisoformat(newest)).days<=features['ec_age_days']:
            features['ec_last_published']=float(peak['ec_mS_m'])
            features['ec_age_days']=(issue-date.fromisoformat(newest)).days
            for k in ('ec_last_published','ec_age_days'):
                sources[k]={'source':peak['source_id'],'file':peak['source_file'],'retrieved_at_utc':peak['retrieved_at_utc'],'observation_date':newest}
    target=(issue+timedelta(days=h)).isoformat()
    features['tide_range_target']=study.tide.get(target)
    if features['tide_range_target'] is not None:
        sources['tide_range_target']={'source':'FES2022b_fixed_atlas','file':daily_ec.TIDE_DAILY.relative_to(ROOT).as_posix(),
                                      'sha256':hashlib.sha256(daily_ec.TIDE_DAILY.read_bytes()).hexdigest()}
    snapshots=[]
    inventory={r['uniqueId']:r for r in json.loads((ROOT/'scripts/live/mrc_series.json').read_text(encoding='utf-8'))}
    for path in LIVE.glob('*/*/features.csv'):
        for row in read_rows(path):
            if row.get('retrieved_at_utc') and instant(row['retrieved_at_utc'])<=as_of_utc:
                if row.get('source_id')=='mrc':
                    if not row.get('series_id'):
                        manifest=json.loads(path.with_name('manifest.json').read_text(encoding='utf-8'))
                        evidence=next((e for e in manifest['files'] if (path.parent/e['file']).as_posix()==row['source_file']),{})
                        row['series_id']=evidence.get('url','').split('?')[0].rsplit('/',1)[-1]
                        row['series_label']=inventory.get(row['series_id'],{}).get('label','UNKNOWN')
                    wanted='Manual' if row.get('station')=='TAN_CHAU' else 'Telemetry' if row.get('station')=='VAM_KENH' else 'Calculated daily discharge'
                    if row.get('series_label')!=wanted: continue
                snapshots.append(row)
    by_key={}
    for row in sorted(snapshots,key=lambda r:instant(r['retrieved_at_utc'])):
        by_key[(row.get('station',''),row.get('variable'),row.get('date_local'))]=row
    prev=(issue-timedelta(days=1)).isoformat()
    for feature,key in {
        'wind_max_t':('', 'wind_max_t',issue_date),'msl_t':('', 'msl_t',issue_date),
        'tanchau_wl_t1':('TAN_CHAU','level_m',prev),'vamkenh_wl_t1':('VAM_KENH','level_m',prev),
        'so_offshore_t1':('', 'so_offshore_t1',prev)}.items():
        row=by_key.get(key)
        if row:
            features[feature]=float(row['value'])
            sources[feature]={'source':row['source_id'],'file':row['source_file'],'retrieved_at_utc':row['retrieved_at_utc'],'date_local':row['date_local'],
                              'series_id':row.get('series_id'),'series_label':row.get('series_label')}
    flows=[by_key.get(('KRATIE','discharge_m3s',(issue-timedelta(days=i)).isoformat())) for i in range(1,8)]
    if all(flows):
        features['kratie_q_7d']=sum(float(row['value']) for row in flows)/7
        sources['kratie_q_7d']={'source':'mrc','vintages':[{'file':row['source_file'],'date_local':row['date_local'],'retrieved_at_utc':row['retrieved_at_utc']} for row in flows]}
    return {k:float(v) if v is not None and math.isfinite(v) else None for k,v in features.items()},sources
