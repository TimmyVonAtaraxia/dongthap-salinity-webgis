"""Seven actual future calendar days from verified M1 artifacts, using explicit recursive h=1.

Research candidate only: predicted history is never saved as an observation. No fitting,
official issue ledger, registry, scheduler or database changes. At most one missing reference
day is bridged, and that bridge is disclosed. Recursive delivery is not independently validated.
"""
from datetime import datetime, timezone
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts/research'))
import issue_research_forecast as pipeline

pd, np = pipeline.pd, pipeline.np
STATUS = 'CANDIDATE_RECURSIVE_DAILY'


def roll_forward(values, today, predict, steps=7, max_age=1):
    """The predictor gets history strictly before its target. Return every synthetic step."""
    today = pd.Timestamp(today).as_unit('ns')
    history = {pd.Timestamp(d).as_unit('ns'): v for d, v in values.items() if d <= today and np.isfinite(v)}
    if not history:
        return []
    reference = max(history)
    if (today - reference).days > max_age:
        return []
    rows = []
    for target in pd.date_range(reference + pd.Timedelta(days=1), today + pd.Timedelta(days=steps)):
        target = target.as_unit('ns')
        value = float(predict(dict(history), target))
        if not np.isfinite(value) or value < 0:
            raise ValueError('Invalid recursive prediction')
        history[target] = value
        rows.append(dict(valid_date=str(target.date()), predicted_value=value,
                         forecast_horizon=int((target - today).days), recursive_step=len(rows) + 1,
                         reference_date=str(reference.date()), reference_age_days=int((today - reference).days),
                         synthetic_input_dates=[r['valid_date'] for r in rows[-7:]]))
    return rows


def main():
    captured = datetime.now(timezone.utc)
    today = pd.Timestamp(captured.astimezone(pipeline.VN).date()).as_unit('ns')
    snapshot = pipeline.station_research.snapshot()
    table = pd.concat([pipeline.audit.targets(), pipeline.live_targets(captured)], ignore_index=True)
    table = table[table.date <= today].drop_duplicates(['station_id', 'target_type', 'date'], keep='last')
    metas = [json.loads(p.read_text(encoding='utf-8')) for p in (pipeline.DEST / 'artifacts').glob('*.json')]
    records, excluded = [], []
    for kind in ('h07', 'peak2', 'morning'):
        series = {u: dict(zip(g.date, g.value)) for u, g in table[table.target_type == kind].groupby('station_id')}
        for unit, values in series.items():
            age = int((today - max(values)).days)
            if age > 1:
                excluded.append(dict(station_id=unit, target_type=kind, reason='REFERENCE_OLDER_THAN_ONE_DAY', age_days=age))
                continue
            for family in ('RF', 'MLP'):
                meta = next((m for m in metas if (m['target_type'], m['feature_config'], m['model_name']) == (kind, 'M1', family)), None)
                if not meta or not meta['replay_verified']:
                    continue

                def predict(history, target):
                    origin = target - pd.Timedelta(days=1)
                    hist = [history.get(origin - pd.Timedelta(days=i)) for i in range(7)]
                    week = [v for v in hist if v is not None]
                    phi = 2 * np.pi * target.dayofyear / 365.25
                    features = dict(y0=hist[0], y1=hist[1] or 0.0, y1_missing=int(hist[1] is None),
                        y2=hist[2] or 0.0, y2_missing=int(hist[2] is None), mean7=float(np.mean(week)),
                        count7=len(week), h=1, doy_sin=np.sin(phi), doy_cos=np.cos(phi))
                    return pipeline.predict_artifact(meta, features)

                for row in roll_forward(values, today, predict):
                    if row['forecast_horizon'] <= 0:
                        continue  # the bridge is provenance, never an issued forecast for today
                    records.append(dict(row, station_id=unit, target_type=kind, model_name=family,
                        feature_config='M1', model_version=meta['version'], model_sha256=meta['sha256'],
                        computed_at=captured.isoformat(), model_horizon=1, unit='g/L',
                        forecast_status=STATUS, publication_status='INTERNAL', operational_use=False))
    segments = pipeline.interpolate(records, snapshot, eligible_status=STATUS)
    payload = dict(status=STATUS, computed_at=captured.isoformat(), issue_date=str(today.date()),
        rule_validation='NOT_INDEPENDENTLY_VALIDATED_RECURSIVE_RULE',
        nature='Dự báo nghiên cứu từng ngày bằng M1 D+1 lặp; lịch sử dự báo được ghi rõ, không phải số đo. Tháng 12 ngoài mùa huấn luyện.',
        issue_ledger_written=False, operational_use=False, records=records, segments=segments,
        excluded=excluded, counts=dict(predictions=len(records), stations=len({r['station_id'] for r in records}), segments=len(segments)),
        input_live_sha256=pipeline.sha(ROOT / 'data/live/ec_live_2026_27.csv'))
    run_id = captured.strftime('%Y%m%dT%H%M%S%fZ')
    dest = pipeline.DEST / 'candidates' / run_id
    dest.mkdir(parents=True, exist_ok=False)
    path = dest / 'calendar.json'
    path.write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    pointer = pipeline.DEST / 'latest_calendar.json'
    pending = pointer.with_suffix('.tmp')
    pending.write_text(json.dumps(dict(run_id=run_id, sha256=pipeline.sha(path))), encoding='utf-8')
    pending.replace(pointer)
    print(json.dumps(dict(folder=str(dest), **payload['counts'])), flush=True)


if __name__ == '__main__':
    main()
