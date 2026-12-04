"""Read-only HTTP checks of the real isolated preview and rejection of anonymous writes."""
import hashlib
import json
from pathlib import Path
import urllib.error
import urllib.request

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'outputs/integration_delivery_20261204'
URL = 'http://127.0.0.1:8028'


def request(path, method='GET', expected=200):
    req = urllib.request.Request(URL + path, data=b'{}' if method == 'POST' else None,
                                 method=method, headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=30) as response:
            status, content = response.status, response.read()
    except urllib.error.HTTPError as response:
        status, content = response.code, response.read()
    allowed = expected if isinstance(expected, tuple) else (expected,)
    if status not in allowed:
        raise AssertionError((path, status, content[:200]))
    results.append(dict(method=method, path=path, status=status, bytes=len(content), sha256=hashlib.sha256(content).hexdigest()))
    return json.loads(content) if content[:1] in (b'{', b'[') else content


results = []
health = request('/api/v1/ready')
assert health['research_mode'] == 'snapshot' and not health['database_checked']
version = request('/api/v1/delivery-version')
html = request('/workspace.html')
assert hashlib.sha256(html).hexdigest() == version['frontend_sha256']
catalog = request('/api/v1/workspace/station-research/catalog')
sources = request('/api/v1/workspace/station-research/sources')
series = request('/api/v1/workspace/station-research/series')
summary = request('/api/v1/workspace/station-research/forecast/summary')
quality = request('/api/v1/workspace/station-research/forecast/quality?config=M1&h=1&model=RF')
future = request('/api/v1/workspace/station-research/forecast/future')
assert len(catalog['stations']) == summary['counts']['catalogue'] == quality['counts']['catalogue']
request('/api/v1/workspace/station-research/forecast/series?station_id=SONDOC&config=G5&model=RF&h=1&target_type=h07')
withheld = request('/api/v1/workspace/station-research/forecast/series?station_id=VAM_KENH&config=M1&model=RF&h=1&target_type=peak2')
assert withheld['withheld'] and not withheld['points']
monthly = request('/api/v1/workspace/simulation/frame?year_month=2024-04&open_below_ec=100&close_above_ec=150')
assert monthly['values_withheld'] and not monthly['river_segments'] and not monthly['boundary_conditions']
assert monthly['thresholds']['open_below_ec_ms_m'] == 100
history = request('/api/v1/workspace/stations/MRC_VN_019805/observations')
assert history['values_withheld'] and not history['items']
request('/api/v1/hydro/status')
request('/api/v1/workspace/station-research/surveys')
request('/api/v1/workspace/station-research/points')
for path in ['/api/v1/daily/catalog', '/api/v1/research/monthly-estimates/export',
             '/api/v1/workspace/artifacts/anything/predictions.csv',
             '/api/v1/hydro/riverbed/export.csv?route=CUA_TIEU&source=hull']:
    request(path, expected=(401, 403))
for path in ['/api/v1/field-measurements', '/api/v1/forecast-issues', '/api/v1/workspace/gate-drafts']:
    request(path, method='POST', expected=(401, 403))
payload = dict(base_url=URL, version=version, checks=results, passed=len(results),
               public_catalogue_stations=len(catalog['stations']), public_series=sum(s['rights_class'] == 'PUBLIC' for s in series['items']),
               forecast_counts=quality['counts'], future_counts=future['counts'])
(OUT / 'http_verification.json').write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps(dict(passed=len(results), public_stations=len(catalog['stations']), public_series=payload['public_series'])))
