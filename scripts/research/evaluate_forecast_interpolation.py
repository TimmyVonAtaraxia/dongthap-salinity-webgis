"""Independent station holdout: forecast two remaining gauges, then interpolate to the hidden gauge.

Never changes the serving model, observations, locked protocols or issue ledger.
"""
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import hashlib

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
sys.path.insert(0,str(Path(__file__).resolve().parent))
import pandas as pd
import numpy as np
from backend.services import station_research as research, trained_daily
from backend.domain.forecast_bracket import bracket
import train_daily_delivery as training

HELD_OUT=('HOADINH','TAN_MY_CHANH','CUARACHBAODINH')


def heldout_inputs(table, unit):
    # Rebuild the history index and every neighbour feature after removing the station entirely.
    return table[table.station_id!=unit].copy()


def main():
    bundle=trained_daily.bundle(); run=Path(bundle['run']); source=run/'input_targets.csv.gz'
    if training.sha(source)!=bundle['manifest']['files'][source.name]: raise ValueError('Input checksum mismatch')
    all_labels=pd.read_csv(source,parse_dates=['date']); own=all_labels[all_labels.target_type=='h07'].copy()
    snapshot=research.snapshot(); stations=snapshot['stations']; tides=training.load_tides()
    pairs={frozenset((p['a'],p['b'])) for system in snapshot['systems'].values() for p in system['pairs']}
    out=ROOT/'outputs/integration_delivery_20261204/transfer_validation'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
    out.mkdir(parents=True,exist_ok=False)
    settings=dict(kind='h07',families=['RF','MLP'],held_out=HELD_OUT,horizons=list(range(1,8)),
        train_targets_before='2025-04-01',test_origins_from='2025-10-01',max_bracket_km=20,
        input_run=bundle['manifest']['run_id'],input_sha256=training.sha(source),
        rule='Remove held station from all fitting labels, own histories, neighbour indices and station features. Use its labels only for final scoring. Same-path linear interpolation, no extrapolation. Frozen DIRECT_DAILY_V2 hyperparameters, no test tuning.',
        operational_use=False)
    (out/'protocol.json').write_text(json.dumps(settings,indent=2),encoding='utf-8')
    results=[]; folds=[]
    for unit in HELD_OUT:
        remaining=heldout_inputs(own,unit)
        ids=sorted(set(stations)-{unit})
        candidates={u for u in remaining.station_id.unique() if research._is_anchor(stations[u],'all')}
        pair=bracket(unit,candidates,stations,pairs)
        if pair is None:
            folds.append(dict(station=unit,status='NO_BRACKET')); continue
        gap,a,b,fraction=pair
        print(json.dumps(dict(stage='BUILD',held_out=unit,left=a,right=b,gap_km=gap)),flush=True)
        features,index=training.build(remaining,'h07',stations,ids,tides)
        train,_,_=training.split_masks(features,'h07')
        fit=features[train]
        columns=training.CORE+[f'station_{i}' for i in range(len(ids))]
        tests=[]; score_rows=[]
        for row in own[own.station_id==unit].itertuples():
            for h in range(1,8):
                origin=row.date-pd.Timedelta(days=h)
                if origin<pd.Timestamp('2025-10-01'): continue
                for endpoint in (a,b):
                    tests.append(dict(station_id=endpoint,**training.features(endpoint,origin,h,index,stations,ids,tides,kind='h07')))
                score_rows.append(dict(held_out=unit,date=str(row.date.date()),origin=str(origin.date()),h=h,
                    left=a,right=b,bracket_km=gap,fraction=fraction,observed=float(row.value)))
        test=pd.DataFrame(tests)
        if not len(test):
            folds.append(dict(station=unit,status='NO_TEST')); continue
        folds.append(dict(station=unit,status='EVALUATED',left=a,right=b,bracket_km=gap,fit_rows=len(fit),test_cases=len(score_rows)))
        for family in ('RF','MLP'):
            print(json.dumps(dict(stage='FIT',held_out=unit,family=family,train=len(fit),test=len(score_rows))),flush=True)
            artifact=training.fit(family,fit,columns)
            predictions=training.predict(artifact,test,columns).reshape(-1,2)
            for row,(va,vb) in zip(score_rows,predictions):
                results.append(dict(row,family=family,linear=float(va+fraction*(vb-va)),nearest=float(va if fraction<=.5 else vb)))
            pd.DataFrame(results).to_csv(out/'predictions.csv.gz',index=False,compression='gzip')
    frame=pd.DataFrame(results); reports=[]
    for (family,unit,h),g in frame.groupby(['family','held_out','h']):
        e=g.linear-g.observed; nearest=(g.nearest-g.observed).abs()
        reports.append(dict(family=family,station=unit,h=int(h),n=len(g),months=g.date.str[:7].nunique(),
            MAE=float(e.abs().mean()),RMSE=float(np.sqrt((e**2).mean())),bias=float(e.mean()),nearest_MAE=float(nearest.mean()),
            missed_4=int(((g.observed>=4)&(g.linear<4)).sum()),false_4=int(((g.observed<4)&(g.linear>=4)).sum())))
    pd.DataFrame(reports).to_csv(out/'metrics.csv',index=False)
    (out/'folds.json').write_text(json.dumps(folds,indent=2),encoding='utf-8')
    manifest=dict(settings=settings,folds=folds,files={p.name:training.sha(p) for p in out.iterdir() if p.is_file()})
    (out/'manifest.json').write_text(json.dumps(manifest,indent=2),encoding='utf-8')
    print(json.dumps(dict(stage='COMPLETE',folder=str(out),cases=len(frame),metrics=reports)),flush=True)


if __name__=='__main__': main()
