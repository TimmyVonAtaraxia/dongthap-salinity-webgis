"""Train and evaluate RF/MLP for direct calendar horizons 1..7; publish a private research map bundle.

Independent candidate. Never edits the locked experiments, observations, issue ledger or database.
Past map values use the evaluation model only and are clearly retrospective estimates.
"""
import argparse
from bisect import bisect_right
import csv
from datetime import date, datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import sys
import warnings

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.neural_network import MLPRegressor
from sklearn.preprocessing import StandardScaler
import global_forecast_audit as audit
import issue_research_forecast as live
from backend.services import station_research as research
from scripts.etl_meteo.config import DEFAULT_STATIONS

DEST = ROOT / 'outputs/integration_delivery_20261204'
METEO_CSV = ROOT / 'data/external/openmeteo_historical_forecast_20261211/daily.csv'
SEEDS = (11, 23, 37, 53, 71)
CORE = ['h','sin_doy','cos_doy','latest','age','mean14','count14','own_missing',
        'lag1','missing1','lag3','missing3','lag7','missing7',
        'sea_value','sea_age','sea_missing','land_value','land_age','land_missing',
        'chainage','location_missing','tide_max','tide_range','tide_missing']
METEO_FEATURES = [
    'meteo_wind_max', 'meteo_onshore_mean', 'meteo_onshore_3d', 'meteo_msl',
    'meteo_rain_7d', 'meteo_temp_mean', 'meteo_et0_7d', 'meteo_missing',
]
METEO_ALIASES = {'MYTHO': 'MY_THO', 'MYTHUAN': 'MY_THUAN', 'TANCHAU': 'TAN_CHAU'}
_INLAND_METEO_CELLS = {
    st.station_code: (st.lat, st.lon)
    for st in DEFAULT_STATIONS
    if st.station_code != 'CUA_TIEU_OFFSHORE'
}
# Chronological split per label kind: train = target < train_end; validation = origin >= train_end and target < validation_end;
# test = origin >= validation_end. app_dmax starts in 12/2024 and the app's Mỹ Tho only in 12/2025, so its cut is later.
SPLITS = dict(h07=('2025-04-01','2025-10-01'), peak2=('2025-04-01','2025-10-01'), morning=('2024-04-01','2024-10-01'),
              app_dmax=('2026-03-01','2026-04-01'))


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_tides():
    path = ROOT / 'data/external/fes2022b_mouths_20261129/hourly_tide.csv'
    d = pd.read_csv(path, usecols=['station_id','observation_time','value'])
    d['day'] = d.observation_time.str[:10]
    d = d.groupby(['station_id','day']).value.agg(['max','min'])
    return {(key,day):(float(r['max']),float(r['max']-r['min'])) for (key,day),r in d.iterrows()}


def _finite_float(val):
    if val is None or val == '':
        return None
    try:
        out = float(val)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def load_meteo(path=METEO_CSV):
    """Load daily Open-Meteo Historical Forecast CSV into {station_code: {ordinal_day: metrics}}."""
    out = {}
    max_date = None
    with Path(path).open('r', encoding='utf-8-sig', newline='') as stream:
        for row in csv.DictReader(stream):
            code = (row.get('station_code') or '').strip()
            day_str = (row.get('date') or '').strip()
            if not code or not day_str:
                continue
            ord_day = date.fromisoformat(day_str).toordinal()
            if max_date is None or day_str > max_date:
                max_date = day_str
            out.setdefault(code, {})[ord_day] = {
                'precip': _finite_float(row.get('precipitation_sum')),
                'temp': _finite_float(row.get('temperature_2m_mean')),
                'msl': _finite_float(row.get('pressure_msl_mean')),
                'wind_max': _finite_float(row.get('wind_speed_10m_max')),
                'onshore': _finite_float(row.get('onshore_wind_mean_ms')),
                'et0': _finite_float(row.get('et0_fao_evapotranspiration')),
            }
    out['__meta__'] = {'max_date': max_date}
    return out


def _meteo_cell_for(unit, stations):
    canonical = METEO_ALIASES.get(unit, unit)
    if canonical in _INLAND_METEO_CELLS:
        return canonical
    loc = (stations.get(unit) or {}).get('location') or {}
    lat = _finite_float(loc.get('lat'))
    lon = _finite_float(loc.get('lon'))
    if lat is not None and lon is not None and _INLAND_METEO_CELLS:
        return min(
            _INLAND_METEO_CELLS.items(),
            key=lambda item: research._haversine((lon, lat), (item[1][1], item[1][0])),
        )[0]
    return 'MY_THO'


def series_index(table):
    out = {}
    for unit, g in table.groupby('station_id'):
        values = {pd.Timestamp(r.date).date().toordinal():float(r.value) for r in g.itertuples()}
        out[unit] = (sorted(values), values)
    return out


def previous(index, unit, day):
    dates, values = index.get(unit, ([],{}))
    i = bisect_right(dates, day) - 1
    return (dates[i], values[dates[i]]) if i >= 0 else (None,None)


def features(unit, origin, horizon, index, stations, ids, tides, hide_history=False, kind='h07', meteo=None):
    """Only values <= origin. Missing history is a trained input state, never a fabricated observation."""
    target = origin + pd.Timedelta(days=horizon)
    day = origin.date().toordinal()
    s = stations[unit]
    last, value = previous(index, unit, day)
    age = day-last if last is not None else 9999
    missing = hide_history or age > 7
    own = index.get(unit, ([],{}))[1]
    recent = [v for d,v in own.items() if day-13 <= d <= day] if not missing else []
    phi = 2*np.pi*target.dayofyear/365.25
    f = dict(h=horizon, sin_doy=np.sin(phi), cos_doy=np.cos(phi), latest=0.0 if missing else value,
             age=8 if missing else age, mean14=float(np.mean(recent)) if recent else 0.0,
             count14=len(recent), own_missing=int(missing), chainage=s['chainage_km'] or 0., location_missing=int(s['chainage_km'] is None))
    for lag in (1,3,7):
        v = own.get(day-lag) if not missing else None
        f[f'lag{lag}'], f[f'missing{lag}'] = (v if v is not None else 0.), int(v is None)
    for prefix, seaward in [('sea',True),('land',False)]:
        choices=[]
        if s['river_system'] and s['chainage_km'] is not None:
            for other,m in stations.items():
                if other==unit or m['river_system']!=s['river_system'] or m['chainage_km'] is None:
                    continue
                distance=(s['chainage_km']-m['chainage_km']) if seaward else (m['chainage_km']-s['chainage_km'])
                when,v=previous(index,other,day)
                if 0.5 < distance <= 50 and when is not None and day-when <= 7:
                    choices.append((distance,day-when,v))
        best=min(choices) if choices else None
        f.update({f'{prefix}_value':best[2] if best else 0., f'{prefix}_age':best[1] if best else 8,
                  f'{prefix}_missing':int(best is None)})
    mouth={'CUA_TIEU_SONG_TIEN':'FES_CUA_TIEU','CUA_DAI':'FES_CUA_DAI','HAM_LUONG':'FES_HAM_LUONG'}.get(s['river_system'])
    tide_day=target-pd.Timedelta(days=1) if kind=='morning' else target
    tide=tides.get((mouth,str(tide_day.date())))
    f.update(tide_max=tide[0] if tide else 0.,tide_range=tide[1] if tide else 0.,tide_missing=int(tide is None))
    if meteo is not None:
        mouth_map = meteo.get('CUA_TIEU_OFFSHORE', {})
        local_map = meteo.get(_meteo_cell_for(unit, stations), {})
        m_day = mouth_map.get(day)
        l_day = local_map.get(day)
        if (m_day and l_day
                and m_day.get('wind_max') is not None
                and m_day.get('onshore') is not None
                and m_day.get('msl') is not None
                and l_day.get('temp') is not None):
            onshore_vals = [mouth_map[d]['onshore'] for d in range(day - 2, day + 1)
                            if d in mouth_map and mouth_map[d].get('onshore') is not None]
            rain_vals = [local_map[d]['precip'] for d in range(day - 6, day + 1)
                         if d in local_map and local_map[d].get('precip') is not None]
            et0_vals = [local_map[d]['et0'] for d in range(day - 6, day + 1)
                        if d in local_map and local_map[d].get('et0') is not None]
            f.update(
                meteo_wind_max=m_day['wind_max'],
                meteo_onshore_mean=m_day['onshore'],
                meteo_onshore_3d=float(np.mean(onshore_vals)) if onshore_vals else m_day['onshore'],
                meteo_msl=m_day['msl'],
                meteo_rain_7d=float(sum(rain_vals)) if rain_vals else 0.0,
                meteo_temp_mean=l_day['temp'],
                meteo_et0_7d=float(sum(et0_vals)) if et0_vals else 0.0,
                meteo_missing=0,
            )
        else:
            f.update(
                meteo_wind_max=0.0, meteo_onshore_mean=0.0, meteo_onshore_3d=0.0, meteo_msl=0.0,
                meteo_rain_7d=0.0, meteo_temp_mean=0.0, meteo_et0_7d=0.0, meteo_missing=1,
            )
    f.update({f'station_{i}':int(unit==uid) for i,uid in enumerate(ids)})
    return f


def restrict_cohort(frame, with_meteo, min_origin=None):
    """Rows a model may learn from or be scored on. With meteorology, rows whose origin has no meteorology are
    dropped instead of zero-filled (zeros for pressure or temperature are not a weather state, and the test period
    has meteorology everywhere). ``min_origin`` lets a no-meteorology run be scored on the same cohort."""
    keep = np.ones(len(frame), dtype=bool)
    if with_meteo:
        keep &= frame['meteo_missing'].to_numpy() == 0
    if min_origin is not None:
        keep &= (frame['origin'] >= pd.Timestamp(min_origin)).to_numpy()
    return frame[keep].reset_index(drop=True)


def split_masks(frame, kind):
    train_end, validation_end = (pd.Timestamp(d) for d in SPLITS[kind])
    historical = frame.station_id=='SONDOC'
    train = (frame.target_date < train_end) & (~historical | (frame.target_date <= '2009-12-31'))
    validation = ~historical & (frame.origin >= train_end) & (frame.target_date < validation_end)
    test = ~historical & (frame.origin >= validation_end)
    return train,validation,test


def build(table, kind, stations, ids, tides, meteo=None):
    index = series_index(table)
    rows=[]
    for r in table.itertuples():
        if r.station_id=='SONDOC' and r.date > pd.Timestamp('2009-12-31'):
            continue  # do not open the reserved Son Doc 2013-2016 set or reuse transfer-test years
        for h in range(1,8):
            origin=r.date-pd.Timedelta(days=h)
            f=features(r.station_id,origin,h,index,stations,ids,tides,kind=kind,meteo=meteo)
            base=dict(station_id=r.station_id,origin=origin,target_date=r.date,y=r.value,
                      persistence=f['latest'] if not f['own_missing'] else np.nan)
            rows.append(dict(base,**f,scenario='NATURAL'))
            if not f['own_missing']:
                cold=features(r.station_id,origin,h,index,stations,ids,tides,hide_history=True,kind=kind,meteo=meteo)
                rows.append(dict(base,**cold,scenario='MASKED_HISTORY',persistence=np.nan))
    return pd.DataFrame(rows),index


def _anchor(frame):
    # residual target: change from the latest own value when it is usable, otherwise the value itself
    return np.where(frame.own_missing.to_numpy()==0, frame.latest.to_numpy(float), 0.)


def fit(family, train, columns, residual=False, n_jobs=1):
    a=train[columns].to_numpy(float); y=train.y.to_numpy(float)
    if residual: y=y-_anchor(train)
    sizes=train.groupby(['station_id','h','scenario']).y.transform('size').to_numpy()
    weights=1/sizes; weights/=weights.mean()
    if family=='RF':
        model=RandomForestRegressor(n_estimators=500,max_depth=10,min_samples_leaf=5,max_features=1/3,random_state=42,n_jobs=n_jobs)
        model.fit(a,y,sample_weight=weights)
        return dict(models=[model],scaler=None,y_scaler=None,residual=residual)
    scaler=StandardScaler().fit(a); a=scaler.transform(a)
    ys=StandardScaler().fit(y.reshape(-1,1)); y=ys.transform(y.reshape(-1,1)).ravel()
    nets=[]
    for seed in SEEDS:
        ix=np.random.default_rng(seed).choice(len(a),size=len(a),p=weights/weights.sum())
        net=MLPRegressor(hidden_layer_sizes=(16,8),alpha=.01,max_iter=250,random_state=seed)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter('always'); net.fit(a[ix],y[ix])
        print(json.dumps(dict(stage='MLP_SEED',seed=seed,iterations=net.n_iter_,warnings=len(caught))),flush=True)
        nets.append(net)
    return dict(models=nets,scaler=scaler,y_scaler=ys,residual=residual)


def predict(artifact, frame, columns):
    if not len(frame): return np.array([])
    a=frame[columns].to_numpy(float)
    if artifact['scaler'] is not None: a=artifact['scaler'].transform(a)
    y=np.mean([m.predict(a) for m in artifact['models']],axis=0)
    if artifact['y_scaler'] is not None: y=artifact['y_scaler'].inverse_transform(y.reshape(-1,1)).ravel()
    if artifact.get('residual'): y=y+_anchor(frame)
    return np.maximum(0.,y)


def metrics(frame, pred):
    rows=[]
    f=frame.assign(pred=pred)
    for (station,h,scenario),g in f.groupby(['station_id','h','scenario']):
        error=g.pred-g.y
        have=g.persistence.notna()
        rows.append(dict(station_id=station,h=int(h),scenario=scenario,n=len(g),
            MAE=float(np.abs(error).mean()),RMSE=float(np.sqrt(np.mean(error**2))),bias=float(error.mean()),
            persistence_n=int(have.sum()),persistence_MAE=float((g.loc[have,'persistence']-g.loc[have,'y']).abs().mean()) if have.any() else None,
            missed_4=int(((g.y>=4)&(g.pred<4)).sum()),false_4=int(((g.y<4)&(g.pred>=4)).sum())))
    return rows


def historical_estimates(own, kind, family, evaluation, columns, index, stations, ids, tides, run_id, today, meteo=None):
    """'RF ước tính lịch sử': D+1 estimate for every station-day from its first to its last label whose own history is
    usable at the origin (age <= 7 days); flags whether that target day lies in the training period."""
    train_end=pd.Timestamp(SPLITS[kind][0]); observed={(r.station_id,r.date):r.value for r in own.itertuples()}
    rows=[]; missing=0
    for unit,g in own.groupby('station_id'):
        if unit=='SONDOC': continue
        for target in pd.date_range(g.date.min(),min(g.date.max(),today)):
            target=target.as_unit('ns'); origin=target-pd.Timedelta(days=1)
            f=features(unit,origin,1,index,stations,ids,tides,kind=kind,meteo=meteo)
            if f['own_missing'] or f.get('meteo_missing'): missing+=1; continue
            rows.append(dict(station_id=unit,target_date=target,origin=origin,**f,observed=observed.get((unit,target))))
    if not rows: return pd.DataFrame(),missing
    frame=pd.DataFrame(rows); frame['pred']=predict(evaluation,frame,columns)
    out=frame[['station_id','target_date','origin','pred','observed']].copy()
    out['h']=1; out['target_type']=kind; out['family']=family; out['run_id']=run_id; out['model_phase']='evaluation'
    out['in_training_period']=frame.target_date<train_end
    out['nature']='RF_HISTORICAL_ESTIMATE'
    return out,missing


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--kinds',nargs='+',default=['h07','peak2','morning'],choices=sorted(SPLITS))
    parser.add_argument('--families',nargs='+',default=['RF','MLP'],choices=['RF','MLP'])
    parser.add_argument('--residual',action='store_true',help='learn the change from the latest own value (y - latest) when it is usable')
    parser.add_argument('--with-meteo',action='store_true',help='include causal <= origin Open-Meteo Historical Forecast features')
    parser.add_argument('--n-jobs',type=int,default=1,help='worker count for RandomForest fitting')
    parser.add_argument('--min-origin',default=None,help='keep only origins on/after this date (YYYY-MM-DD), e.g. 2022-01-08 to score a no-meteo run on the meteo cohort')
    parser.add_argument('--no-publish',action='store_true',help='write the run but leave latest_trained_daily.json (served map bundle) unchanged')
    args=parser.parse_args()
    captured=datetime.now(timezone.utc); today=pd.Timestamp(captured.astimezone(live.VN).date()).as_unit('ns')
    run_id=captured.strftime('%Y%m%dT%H%M%S%fZ'); out=DEST/'trained_daily'/run_id; out.mkdir(parents=True,exist_ok=False)
    snapshot=research.snapshot(); stations=snapshot['stations']   # canonical pre-compiled warehouse snapshot
    meteo = load_meteo() if args.with_meteo else None
    meteo_sha = sha(METEO_CSV) if args.with_meteo else None
    inputs_desc = (
        'Own observed history with age and missing flags; same-river neighbours <= issue; station ID; season; '
        'astronomical tide; causal <= issue Open-Meteo Historical Forecast meteorology (mouth wind/MSL, local 7d rain/temp/ET0). No ERA5 lag.'
        if args.with_meteo else
        'Own observed history with age and missing flags; same-river neighbours <= issue; station ID; season; astronomical tide. No future weather substitution.'
    )
    settings=dict(version='DIRECT_DAILY_V2',created_at=captured.isoformat(),horizons=list(range(1,8)),
        warehouse_version=snapshot['manifest'].get('version'),
        warehouse_observations_sha256=snapshot['manifest']['files'].get('observations.csv.gz'),
        meteo_source='openmeteo_historical_forecast_20261211' if args.with_meteo else None,
        meteo_sha256=meteo_sha,
        meteo_features=list(METEO_FEATURES) if args.with_meteo else [],
        inputs=inputs_desc,
        evaluation='Chronological train/validation/test with horizon purge. Masked-own-history is evaluated separately. Son Doc after 2009 excluded.',
        meteo_missing_policy='rows whose origin lacks meteorology are dropped from fit and scoring' if args.with_meteo else None,
        min_origin=args.min_origin,
        kinds=args.kinds,labels={k:audit.LABELS[k] for k in args.kinds},
        train_end={k:SPLITS[k][0] for k in args.kinds},validation_end={k:SPLITS[k][1] for k in args.kinds},
        target_form='residual (y - latest own value when age <= 7 d)' if args.residual else 'level (y)',
        RF=dict(trees=500,max_depth=10,min_leaf=5,max_features=1/3,seed=42),
        MLP=dict(hidden=[16,8],alpha=.01,max_iter=250,seeds=SEEDS),operational_use=False)
    (out/'settings.json').write_text(json.dumps(settings,indent=2),encoding='utf-8')
    table=pd.concat([audit.targets(),live.live_targets(captured)],ignore_index=True)
    table=table[table.date<=today].drop_duplicates(['station_id','target_type','date'],keep='last')
    table=table[~((table.station_id=='SONDOC')&(table.date>'2009-12-31'))]
    table.to_csv(out/'input_targets.csv.gz',index=False,compression='gzip')
    tides=load_tides(); reports=[]; map_rows=[]; future=[]; artifacts=[]
    for kind in args.kinds:
        own=table[table.target_type==kind].copy()
        # station one-hot columns come from this kind's own label table and are stored with the artifact,
        # so adding catalogue or supplement stations later never shifts the feature schema
        ids=sorted(own.station_id.unique()); columns=CORE+(METEO_FEATURES if args.with_meteo else [])+[f'station_{i}' for i in range(len(ids))]
        print(json.dumps(dict(stage='BUILD',kind=kind,labels=len(own),stations=len(ids))),flush=True)
        f,index=build(own,kind,stations,ids,tides,meteo=meteo)
        before=len(f); f=restrict_cohort(f,args.with_meteo,args.min_origin)
        print(json.dumps(dict(stage='COHORT',kind=kind,rows=len(f),dropped=before-len(f))),flush=True)
        tr,va,te=split_masks(f,kind)
        train,validation,test=f[tr],f[va],f[te]
        f.to_csv(out/f'features_{kind}.csv.gz',index=False,compression='gzip')
        print(json.dumps(dict(stage='COUNTS',kind=kind,train=len(train),validation=len(validation),test=len(test))),flush=True)
        if min(len(train),len(validation),len(test))<30: raise ValueError(f'Insufficient chronological evaluation for {kind}')
        for family in args.families:
            print(json.dumps(dict(stage='FIT_EVALUATION',kind=kind,family=family)),flush=True)
            evaluation=fit(family,train,columns,args.residual,n_jobs=args.n_jobs)
            val_pred=predict(evaluation,validation,columns); test_pred=predict(evaluation,test,columns)
            reports.extend(dict(kind=kind,family=family,split=split,**m) for split,part,p in [('validation',validation,val_pred),('test',test,test_pred)] for m in metrics(part,p))
            test_out=test[['station_id','origin','target_date','h','scenario','y','persistence']].copy(); test_out['pred']=test_pred
            test_out.to_csv(out/f'evaluation_{kind}_{family}.csv.gz',index=False,compression='gzip')
            joblib.dump(dict(**evaluation,columns=columns,station_ids=ids,meteo_features=list(METEO_FEATURES) if args.with_meteo else []),out/f'evaluation_{kind}_{family}.joblib')
            estimates,no_input=historical_estimates(own,kind,family,evaluation,columns,index,stations,ids,tides,run_id,today,meteo=meteo)
            if len(estimates):
                estimates.to_csv(out/f'historical_estimates_{kind}_{family}.csv.gz',index=False,compression='gzip')
            print(json.dumps(dict(stage='HISTORICAL_ESTIMATES',kind=kind,family=family,rows=len(estimates),days_missing_input=no_input,
                first=str(estimates.target_date.min().date()) if len(estimates) else None,
                last=str(estimates.target_date.max().date()) if len(estimates) else None)),flush=True)
            # Estimates for missing target days in the chronological test window, never in training.
            observed_keys={(r.station_id,r.date) for r in own.itertuples()}
            gap=[]
            for unit,g in own.groupby('station_id'):
                if unit=='SONDOC': continue
                start=max(g.date.min(),pd.Timestamp(settings['validation_end'][kind])+pd.Timedelta(days=7))
                end=min(g.date.max(),today)
                for target in pd.date_range(start,end):
                    target=target.as_unit('ns'); h=7
                    if (unit,target) in observed_keys: continue
                    origin=target-pd.Timedelta(days=h)
                    row=features(unit,origin,h,index,stations,ids,tides,kind=kind,meteo=meteo)
                    if row.get('meteo_missing'): continue   # outside the trained cohort
                    gap.append(dict(station_id=unit,origin=origin,target_date=target,**row))
            if gap:
                gap_frame=pd.DataFrame(gap); gap_pred=predict(evaluation,gap_frame,columns)
                map_rows.extend(dict(station_id=r.station_id,target_type=kind,target_date=str(r.target_date.date()),origin=str(r.origin.date()),h=7,
                    family=family,pred=float(p),nature='HISTORICAL_GAP_ESTIMATE') for r,p in zip(gap_frame.itertuples(),gap_pred))
            natural=test_out[test_out.scenario=='NATURAL']
            map_rows.extend(dict(station_id=r.station_id,target_type=kind,target_date=str(r.target_date.date()),origin=str(r.origin.date()),h=int(r.h),
                family=family,pred=float(r.pred),nature='HELD_OUT_PREDICTION') for r in natural.itertuples())
            print(json.dumps(dict(stage='FIT_DEPLOYMENT',kind=kind,family=family)),flush=True)
            deployment=fit(family,f,columns,args.residual,n_jobs=args.n_jobs)
            artifact=out/f'deployment_{kind}_{family}.joblib'; joblib.dump(dict(**deployment,columns=columns,station_ids=ids,meteo_features=list(METEO_FEATURES) if args.with_meteo else []),artifact)
            artifacts.append(dict(kind=kind,family=family,file=artifact.name,sha256=sha(artifact),fit_rows=len(f)))
            serving=[]
            for unit in sorted(own.station_id.unique()):
                for h in range(1,8):
                    serving.append(dict(station_id=unit,**features(unit,today,h,index,stations,ids,tides,kind=kind,meteo=meteo)))
            sf=pd.DataFrame(serving); predictions=predict(deployment,sf,columns)
            future.extend(dict(station_id=r.station_id,target_type=kind,valid_date=str((today+pd.Timedelta(days=r.h)).date()),
                origin=str(today.date()),h=int(r.h),family=family,pred=float(p),own_history_missing=bool(r.own_missing),
                history_age_days=int(r.age),meteo_missing=bool(getattr(r,'meteo_missing',0)),nature='DIRECT_FUTURE_FORECAST') for r,p in zip(sf.itertuples(),predictions))
            print(json.dumps(dict(stage='DONE_MODEL',kind=kind,family=family)),flush=True)
            pd.DataFrame(reports).to_csv(out/'metrics.csv',index=False)
    pd.DataFrame(reports).to_csv(out/'metrics.csv',index=False)
    pd.DataFrame(map_rows).to_csv(out/'historical.csv.gz',index=False,compression='gzip')
    payload=dict(version=settings['version'],computed_at=captured.isoformat(),issue_date=str(today.date()),records=future,operational_use=False)
    (out/'future.json').write_text(json.dumps(payload,allow_nan=False),encoding='utf-8')
    manifest=dict(version=settings['version'],run_id=run_id,settings=settings,artifacts=artifacts,
        input_sha256=sha(out/'input_targets.csv.gz'),files={p.name:sha(p) for p in out.iterdir() if p.is_file()},
        counts=dict(future_predictions=len(future),historical_predictions=len(map_rows)),publication_status='INTERNAL')
    (out/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    if not args.no_publish:
        pointer=DEST/'latest_trained_daily.json'; pending=pointer.with_suffix('.tmp')
        pending.write_text(json.dumps(dict(run_id=run_id,sha256=sha(out/'manifest.json'))),encoding='utf-8'); pending.replace(pointer)
    print(json.dumps(dict(stage='COMPLETE',folder=str(out),**manifest['counts'])),flush=True)


if __name__=='__main__': main()
