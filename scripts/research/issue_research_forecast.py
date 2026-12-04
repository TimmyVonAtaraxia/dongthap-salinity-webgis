"""Issue a current research forecast or a complete blocking report. Never backdate an issue.

Uses only the original feature code, replay-verified artifacts, existing files and live first-seen
observations. No network collection, scheduler, registry or database writes. No ERA5 substitution.
"""
import csv
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import numpy as np
import pandas as pd
import joblib
import global_forecast_audit as audit
import global_forecast_experiment as base
import global_coverage_experiment as cover
from backend.services import station_research

DEST = ROOT / 'outputs/integration_delivery_20261204'
VN = ZoneInfo('Asia/Ho_Chi_Minh')


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def predict_artifact(meta, values):
    path = ROOT / meta['artifact_file']
    if not meta['replay_verified'] or sha(path) != meta['sha256']:
        raise ValueError('Unverified model artifact')
    artifact = joblib.load(path)  # trusted local artifact; checksum checked before deserializing
    if artifact['schema'] != meta['feature_schema']:
        raise ValueError('Feature schema mismatch')
    x = np.asarray([[values[c] for c in artifact['schema']]], dtype=float)
    if not np.isfinite(x).all():
        raise ValueError('Non-finite input')
    if artifact['scaler'] is not None:
        x = artifact['scaler'].transform(x)
    value = float(np.mean([net.predict(x)[0] for net in artifact['models']]))
    if not artifact['direct']:
        value += values['y0']
    return max(0.0, value)


def live_targets(captured):
    path = ROOT / 'data/live/ec_live_2026_27.csv'
    if not path.exists():
        return pd.DataFrame(columns=['station_id', 'target_type', 'date', 'value'])
    d = pd.read_csv(path)
    d['first_seen'] = pd.to_datetime(d.first_seen_utc, utc=True, errors='coerce')
    d['retrieved'] = pd.to_datetime(d.retrieved_at_utc, utc=True, errors='coerce')
    d = d[d.first_seen.notna() & d.retrieved.notna() & (d.first_seen <= captured) & (d.retrieved <= captured)]
    d = d.sort_values('first_seen').drop_duplicates(['station', 'observation_date', 'aggregation'], keep='first')
    rows = []
    for (station, day), group in d.groupby(['station', 'observation_date'], sort=False):
        vals = dict(zip(group.aggregation, group.ec_mS_m))
        if 'tidal_peak_am' in vals and 'tidal_peak_pm' in vals:
            rows.append(dict(station_id=station, target_type='peak2', date=pd.Timestamp(day), value=max(vals['tidal_peak_am'], vals['tidal_peak_pm']) * 0.0064))
        # the bulletin collector names the 07h reading 'spot_07h'; the study layers call it 'fixed_time_07h'
        for aggregation, kind in [('spot_07h', 'h07'), ('fixed_time_07h', 'h07'), ('max_to_morning', 'morning')]:
            if aggregation in vals:
                rows.append(dict(station_id=station, target_type=kind, date=pd.Timestamp(day), value=vals[aggregation] * 0.0064))
    return pd.DataFrame(rows, columns=['station_id', 'target_type', 'date', 'value'])


def current_live_drivers(day, captured, upstream):
    """Continue the SAME MRC manual-stage and calculated-discharge series used for training.

    Daily local-date means match the training CSV convention. Telemetry cannot replace Manual.
    No ERA5 or rainfall forecast substitution is made here.
    """
    wanted = {
        ('TAN_CHAU', 'level_m'): ('3bd17f3a15804c76bbad950867370528', {'m'}),
        ('KRATIE', 'discharge_m3s'): ('22a8130e3593419784367fb4f1d864c0', {'m^3/s', 'm³/s', 'm3/s'}),
    }
    selected, files = {}, {}
    for path in sorted((ROOT / 'data/live/mrc').glob('*/features.csv')):
        with path.open(encoding='utf-8-sig', newline='') as stream:
            for row in csv.DictReader(stream):
                key = (row.get('station'), row.get('variable'))
                expected = wanted.get(key)
                if not expected or row.get('series_id') != expected[0] or row.get('unit') not in expected[1]:
                    continue
                when = datetime.fromisoformat(row['retrieved_at_utc'].replace('Z', '+00:00'))
                date = pd.Timestamp(row['date_local'])
                if when > captured or date >= day or not np.isfinite(float(row['value'])):
                    continue
                natural = (*key, row['date_local'])
                if natural not in selected or when > selected[natural][0]:
                    selected[natural] = (when, row, path)
    provenance = {}
    for (station, variable), (series_id, _) in wanted.items():
        dates = pd.date_range(day - pd.Timedelta(days=30), day - pd.Timedelta(days=1))
        values = []
        used = []
        for date in dates:
            entry = selected.get((station, variable, str(date.date())))
            values.append(float(entry[1]['value']) if entry else np.nan)
            if entry:
                used.append(dict(date=str(date.date()), retrieved_at=entry[0].isoformat(), source_file=entry[1]['source_file']))
                files[str(entry[2].relative_to(ROOT))] = sha(entry[2])
        arr = pd.Series(values, index=dates)
        feature_map = {'q1': arr.iloc[-1], 'q7': arr.iloc[-7:].mean() if arr.iloc[-7:].count() >= 5 else np.nan,
                       'q30': arr.mean() if arr.count() >= 20 else np.nan} if variable == 'discharge_m3s' else {
                           'wl1': arr.iloc[-1], 'wl7': arr.iloc[-7:].mean() if arr.iloc[-7:].count() >= 5 else np.nan}
        for name, value in feature_map.items():
            if np.isfinite(value):
                upstream.at[day, name] = value
        provenance[variable] = dict(series_id=series_id, daily_convention='Local UTC+7 calendar-day mean; original series identity pinned',
                                    vintages=used, files=files.copy(), original_quality='UNVERIFIED')
    return provenance


def interpolate(records, snapshot, eligible_status='ISSUED_RESEARCH'):
    """Only issued, compatible, consecutive route anchors with an existing researched path.

    The 20 km gap cap is a conservative delivery candidate, not a newly validated scientific rule.
    Longer spans and regional proxies without a known route never create a quantitative segment.
    """
    groups = {}
    for r in records:
        s = snapshot['stations'][r['station_id']]
        if r['forecast_status'] != eligible_status or not s['river_system'] or s['chainage_km'] is None:
            continue
        key = (r['valid_date'], r['target_type'], r['model_name'], r['forecast_horizon'], s['river_system'])
        groups.setdefault(key, []).append((s['chainage_km'], r))
    segments = []
    for key, anchors in groups.items():
        pairs = snapshot['systems'].get(key[-1], {}).get('pairs', [])
        ordered = sorted(anchors, key=lambda a: a[0])
        for (ka, a), (kb, b) in zip(ordered, ordered[1:]):
            pair = next((p for p in pairs if {p['a'], p['b']} == {a['station_id'], b['station_id']}), None)
            if not pair or not 0 < kb - ka <= 20:
                continue
            segments.append(dict(valid_date=key[0], target_type=key[1], model_name=key[2], horizon=key[3],
                river_system=key[4], stations=[a['station_id'], b['station_id']], length_km=kb - ka,
                values=[a['predicted_value'], b['predicted_value']], geometry=pair['geometry'] if pair['a'] == a['station_id'] else list(reversed(pair['geometry'])),
                publication_status='PUBLIC' if a['publication_status'] == b['publication_status'] == 'PUBLIC' else 'INTERNAL',
                quality='PROVISIONAL_RESEARCH_ROUTE', method='linear', operational_use=False))
    return segments


def station_inputs(unit, values, series, meta, d, kind, upstream, coast):
    """Inputs of one station at issue date d, without anything that depends on the horizon."""
    s = meta[unit]
    system = s['river_system'] or ''
    mouth, proxy = cover.mouth_of(unit, system)
    spatial = system in cover.MOUTHS and s['chainage_km'] is not None
    hist = [values.get(d - pd.Timedelta(days=i)) for i in range(7)]
    week = [v for v in hist if v is not None]
    last_day = max(values) if values else None
    age = int((d - last_day).days) if last_day is not None else None
    y0 = hist[0]
    features = dict(y0=y0, y1=hist[1] or 0.0, y1_missing=int(hist[1] is None),
        y2=hist[2] or 0.0, y2_missing=int(hist[2] is None), mean7=float(np.mean(week)) if week else 0.0,
        count7=len(week), chainage=s['chainage_km'] if spatial else 0.0,
        sys_hamluong=int(system == 'HAM_LUONG'), x_missing=int(not spatial))
    for prefix, direction in [('sea', True), ('land', False)]:
        found = base.neighbour(series, meta, unit, system, d, direction, frozenset()) if spatial else None
        features.update({f'{prefix}_value': found[1] if found else 0.0, f'{prefix}_age': found[2] if found else 0,
            f'{prefix}_km': found[0] if found else 0.0, f'{prefix}_missing': int(found is None),
            f'{prefix}_diff': found[1] - y0 if found and y0 is not None else 0.0})
    for c in base.Q + base.W + base.M:
        features[c] = upstream.at[d, c] if d in upstream.index else np.nan
    for c in base.C + base.T:
        features[c] = np.nan
    if mouth:
        key, node = cover.MOUTHS[mouth]
        source = next(k for k, (_, n) in base.MOUTH.items() if n == node)
        for c in base.C:
            features[c] = coast[source].at[d, c] if d in coast[source].index else np.nan
    return s, system, mouth, proxy, spatial, features, age


def horizon_inputs(features, mouth, kind, target, h, tides):
    phi = 2 * np.pi * target.dayofyear / 365.25
    f = dict(features, h=h, doy_sin=np.sin(phi), doy_cos=np.cos(phi))
    if mouth:
        key = cover.MOUTHS[mouth][0]
        tide_day = target - pd.Timedelta(days=1) if kind == 'morning' else target
        for c in base.T:
            f[c] = tides[key].at[tide_day, c] if tide_day in tides[key].index else np.nan
    return f


def missing_inputs(f, spatial):
    missing = {}
    for config, columns in cover.CONFIGS.items():
        absent = [c for c in columns if f.get(c) is None or not np.isfinite(f[c])]
        if config == 'M4' and not spatial:
            absent.append('research_route_and_chainage')
        missing[config] = absent
    return missing


def choose_config(features, missing):
    """Registered input-availability rule; zero salinity is a valid observation."""
    if features['y0'] is not None and np.isfinite(features['y0']):
        return next((c for c in ('M4', 'M3', 'M2', 'M1') if not missing[c]), None)
    return 'M5' if not missing['M5'] else None


def main():
    if len(sys.argv) > 1:
        raise SystemExit('This runner always captures the present issue time; retro-issue is prohibited.')
    captured = datetime.now(timezone.utc)
    base.OUT = DEST / 'driver_cache'
    base.OUT.mkdir(parents=True, exist_ok=True)
    upstream, tides, coast = base.drivers()
    snapshot = station_research.snapshot()
    t = pd.concat([audit.targets(), live_targets(captured)], ignore_index=True)
    t = t.drop_duplicates(['station_id', 'target_type', 'date'], keep='last')
    captured = datetime.now(timezone.utc)
    issue = datetime.now(timezone.utc)
    d = pd.Timestamp(str(issue.astimezone(VN).date())).as_unit('ns')
    t = t[t.date <= d]
    issue_text = issue.isoformat()
    artifact_metas = [json.loads(p.read_text(encoding='utf-8')) for p in (DEST / 'artifacts').glob('*.json')]
    models = {(m['target_type'], m['feature_config'], m['model_name']): m for m in artifact_metas}
    provenance = dict(captured_at=captured.isoformat(),
        note='Existing static input files were observed at captured_at; this is not a historical source publication timestamp.',
        live_observations=dict(path='data/live/ec_live_2026_27.csv', sha256=sha(ROOT / 'data/live/ec_live_2026_27.csv')),
        observation_snapshot=dict(version=snapshot['catalog']['version'], manifest_sha256=sha(station_research._dir() / 'manifest.json')),
        input_files={str(p.relative_to(ROOT)): sha(p) for p in [
            *list((ROOT / 'data/external/mrc_kratie_discharge_20261029').glob('*Calculated daily discharge*.csv')),
            ROOT / 'data/external/fes2022b_mouths_20261129/hourly_tide.csv',
            ROOT / 'data/raw/meteorology/openmeteo/openmeteo_all_stations_daily.csv',
            ROOT / 'data/raw/meteorology/era5_hourly_cuatieu_20261129/era5_area_hourly_series.zip']})
    provenance['live_driver_continuation'] = current_live_drivers(d, captured, upstream)
    input_version = hashlib.sha256(json.dumps(provenance, sort_keys=True).encode()).hexdigest()
    records = []
    for kind in ('h07', 'peak2', 'morning'):
        table = t[t.target_type == kind]
        series = {u: dict(zip(g.date, g.value)) for u, g in table.groupby('station_id')}
        meta = {u: snapshot['stations'][u] for u in series}
        for unit, values in series.items():
            s, system, mouth, proxy, spatial, features, age = station_inputs(unit, values, series, meta, d, kind, upstream, coast)
            for h in base.HORIZONS:
                target = d + pd.Timedelta(days=h)
                f = horizon_inputs(features, mouth, kind, target, h, tides)
                missing = missing_inputs(f, spatial)
                choice = choose_config(features, missing)
                for family in ('RF', 'MLP'):
                    model = models.get((kind, choice, family))
                    reasons = []
                    if choice is None:
                        reasons.append('NO_CONFIGURATION_WITH_AVAILABLE_INPUTS')
                    if choice and (not model or not model['replay_verified']):
                        reasons.append('MODEL_ARTIFACT_NOT_REPLAY_VERIFIED')
                    known_at = {c: captured.isoformat() for c in cover.CONFIGS[choice]} if choice else {
                        c: captured.isoformat() for c, value in f.items() if value is not None and np.isfinite(value)}
                    row = dict(station_id=unit, issue_time=issue_text, available_at=known_at,
                        valid_date=str(target.date()), forecast_horizon=h, target_type=kind, unit='g/L', model_name=family,
                        model_version=model['version'] if model else None, feature_config=choice, predicted_value=None,
                        input_data_version=input_version, data_age=age, forecast_status='BLOCKED_INPUTS' if reasons else 'ISSUED_RESEARCH',
                        publication_status='PUBLIC' if unit == 'SONDOC' and choice == 'M1' else 'INTERNAL',
                        missing_by_config=missing, reasons=reasons, sea_condition=mouth, regional_proxy=proxy,
                        operational_use=False, uncertainty='No calibrated prediction interval.')
                    if not reasons:
                        row['predicted_value'] = predict_artifact(model, f)
                        row['features'] = {c: float(f[c]) for c in model['feature_schema']}
                    records.append(row)
    segments = interpolate(records, snapshot)
    run_id = issue.strftime('%Y%m%dT%H%M%S%fZ')
    folder = DEST / 'issues' / run_id
    folder.mkdir(parents=True, exist_ok=False)
    payload = dict(run_id=run_id, issue_time=issue_text, input_provenance=provenance, records=records, segments=segments,
        counts=dict(stations_checked=len({r['station_id'] for r in records}),
            stations_issuable=len({r['station_id'] for r in records if r['forecast_status'] == 'ISSUED_RESEARCH'}),
            issued=sum(r['forecast_status'] == 'ISSUED_RESEARCH' for r in records), blocked=sum(r['forecast_status'] != 'ISSUED_RESEARCH' for r in records),
            river_km_by_model={family: sum(r['length_km'] for r in segments if r['model_name'] == family) for family in ('RF', 'MLP')}))
    (folder / 'issue.json').write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding='utf-8')
    (folder / 'manifest.json').write_text(json.dumps({'files': {'issue.json': sha(folder / 'issue.json')}}, indent=2), encoding='utf-8')
    pointer = DEST / 'latest_issue.tmp'
    pointer.write_text(json.dumps({'run_id': run_id, 'sha256': sha(folder / 'issue.json')}), encoding='utf-8')
    pointer.replace(DEST / 'latest_issue.json')
    print(json.dumps(payload['counts']), flush=True)


if __name__ == '__main__':
    main()
