"""Daily coastal wind, pressure and My Tho rain from Open-Meteo, kept apart from ERA5.

Usage: python scripts/research/collect_drivers_daily.py {fetch|compare}

fetch   saves the raw responses and daily features of the last complete days under data/live/drivers_daily/.
compare measures the gap against the series the multi-station models were trained on.
These values are archived model forecasts, not ERA5. Nothing here is read by the forecast runner or the scheduler.
"""
import hashlib
import json
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[2]
LIVE = ROOT / 'data/live/drivers_daily'
REPORT = ROOT / 'outputs/driver_source_gap_20261205'
VN = timezone(timedelta(hours=7))
# Same coastal nodes and projection angles as global_forecast_experiment.drivers().
NODES = {'CUA_TIEU_SONG_TIEN': (10.25, 106.75), 'HAM_LUONG': (10.0, 106.75)}
ONSHORE, ALONG = np.radians(117.0), np.radians(27.0)
MY_THO = (10.36, 106.36)
FORECAST = 'https://api.open-meteo.com/v1/forecast'
HISTORICAL = 'https://historical-forecast-api.open-meteo.com/v1/forecast'
COAST_QUERY = dict(hourly='wind_speed_10m,wind_direction_10m,pressure_msl', wind_speed_unit='ms',
                   cell_selection='nearest', timezone='Asia/Ho_Chi_Minh')
RAIN_QUERY = dict(daily='precipitation_sum', timezone='Asia/Ho_Chi_Minh')


def daily_coast(hourly, before):
    """Daily onshore/along wind (m/s) and pressure (hPa) of complete local days earlier than `before`."""
    h = pd.DataFrame(hourly).set_index('time').astype(float)
    h.index = pd.to_datetime(h.index)
    angle = np.radians(h.wind_direction_10m)  # the direction the wind comes from
    u, v = -h.wind_speed_10m * np.sin(angle), -h.wind_speed_10m * np.cos(angle)
    frame = pd.DataFrame({'onshore': -(u * np.sin(ONSHORE) + v * np.cos(ONSHORE)),
                          'along': u * np.sin(ALONG) + v * np.cos(ALONG), 'msl': h.pressure_msl}).dropna()
    day = frame.resample('D')
    out = day.mean()[day.count().onshore >= 20]
    return out[out.index < pd.Timestamp(before)]


def daily_rain(daily, before):
    rain = pd.Series(daily['precipitation_sum'], index=pd.to_datetime(daily['time']), dtype=float).dropna()
    return rain[rain.index < pd.Timestamp(before)]


def request(url, node, query, **extra):
    response = requests.get(url, params=dict(latitude=node[0], longitude=node[1], **query, **extra), timeout=(10, 120))
    response.raise_for_status()
    if len(response.content) > 25_000_000:
        raise ValueError('Source response exceeds 25 MB budget')
    return response


def collect(url, **window):
    """Return {name: response} for the two coastal nodes and the rain point."""
    out = {system: request(url, node, COAST_QUERY, **window) for system, node in NODES.items()}
    out['RAIN_MY_THO'] = request(url, MY_THO, RAIN_QUERY, **window)
    return out


def tables(responses, before):
    coast = {s: daily_coast(responses[s].json()['hourly'], before) for s in NODES}
    return coast, daily_rain(responses['RAIN_MY_THO'].json()['daily'], before)


def fetch():
    started = datetime.now(timezone.utc)
    folder = LIVE / started.strftime('%Y%m%dT%H%M%S%fZ')
    responses = collect(FORECAST, past_days=10, forecast_days=1)
    coast, rain = tables(responses, str(started.astimezone(VN).date()))
    folder.mkdir(parents=True)
    files = []
    for name, response in responses.items():
        path = folder / f'{name}.json'
        path.write_bytes(response.content)
        files.append(dict(file=path.name, url=response.url, sha256=hashlib.sha256(response.content).hexdigest()))
    rows = [dict(date_local=d.date().isoformat(), place=s, variable=c, value=float(v))
            for s, frame in coast.items() for d, r in frame.iterrows() for c, v in r.items()]
    rows += [dict(date_local=d.date().isoformat(), place='MY_THO', variable='rain_mm', value=float(v))
             for d, v in rain.items()]
    pd.DataFrame(rows).assign(source_id='openmeteo_forecast_archive', retrieved_at_utc=started.isoformat()) \
        .to_csv(folder / 'features.csv', index=False, encoding='utf-8')
    (folder / 'manifest.json').write_text(json.dumps(dict(retrieved_at_utc=started.isoformat(), files=files,
        note='Archived model forecasts, not ERA5; not an input of the locked models.'), indent=1), encoding='utf-8')
    last = max(r['date_local'] for r in rows)
    print(folder.relative_to(ROOT).as_posix(), 'rows', len(rows), 'latest day', last)


def gap(name, new, old):
    pair = pd.concat([new.rename('new'), old.rename('old')], axis=1).dropna()
    diff = pair.new - pair.old
    return dict(variable=name, n=len(pair), first=pair.index.min().date().isoformat(),
                last=pair.index.max().date().isoformat(), training_mean=pair.old.mean(), training_std=pair.old.std(),
                bias=diff.mean(), mae=diff.abs().mean(), correlation=pair.new.corr(pair.old))


def compare():
    sys.path.insert(0, str(ROOT / 'scripts/research'))
    import global_forecast_experiment as base
    REPORT.mkdir(parents=True, exist_ok=True)
    base.OUT = REPORT / 'driver_cache'  # never rewrite the frozen study directory
    base.OUT.mkdir(exist_ok=True)
    era5 = base.drivers()[2]
    responses = collect(HISTORICAL, start_date='2025-10-01', end_date='2026-11-23')
    coast, rain = tables(responses, '2026-11-24')
    rows = []
    for system, frame in coast.items():
        for column, trained in (('onshore', 'onshore1'), ('along', 'along1'), ('msl', 'msl1')):
            # drivers() stores the previous day's value on each date
            old = era5[system][trained].shift(-1)
            rows.append(dict(place=system, **gap(column, frame[column], old)))
    csv = pd.read_csv(ROOT / 'data/raw/meteorology/openmeteo/openmeteo_all_stations_daily.csv',
                      encoding='utf-8-sig', parse_dates=['date'])
    rows.append(dict(place='MY_THO', **gap('rain_mm', rain, csv[csv.station == 'MyTho'].set_index('date').precipitation_sum)))
    result = pd.DataFrame(rows)
    result.to_csv(REPORT / 'gap.csv', index=False, encoding='utf-8')
    print(result.round(3).to_string(index=False))


if __name__ == '__main__':
    {'fetch': fetch, 'compare': compare}[sys.argv[1]]()
