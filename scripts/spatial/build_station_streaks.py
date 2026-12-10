"""Build short display streaks along the waterway nearest to each off-route station (offline tool, never per request).

A streak is a piece of the nearest OpenStreetMap waterway centreline, up to STREAK_KM on each side of the station,
for stations that have an approved `location` but no Tiền chainage. The map colours it with the value measured or
modelled AT THAT STATION only. It is not interpolation and carries no information between stations.

Privacy: Overpass receives only 0.1-degree tiles that contain stations, never station coordinates.

Steps:
  python -I scripts/spatial/build_station_streaks.py --fetch   download waterways for the tiles (writes osm_waterways.json)
  python -I scripts/spatial/build_station_streaks.py           build streaks.geojson and manifest.json from that file
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import time
import urllib.parse
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
OUT = ROOT / 'data/spatial/river_network/station_streaks_20261210'
RAW = OUT / 'osm_waterways.json'
OVERPASS = ('https://overpass-api.de/api/interpreter', 'https://overpass.private.coffee/api/interpreter')
WATERWAYS = ('river', 'canal', 'stream', 'drain', 'ditch', 'tidal_channel')
STREAK_KM = 1.0
MAX_SNAP_KM = 0.5   # app pins and street matches can be 100-400 m off; farther means no waterway we trust
TILE = 0.1


def stations():
    from backend.services import station_research
    out = []
    for s in station_research.catalog(True)['stations']:
        loc = s.get('location')
        if loc and s.get('chainage_km') is None and loc.get('lat') is not None:
            out.append((s['station_id'], float(loc['lon']), float(loc['lat'])))
    return sorted(out)


def tiles(points):
    keys = set()
    for _, lon, lat in points:
        tx, ty = math.floor(lon / TILE), math.floor(lat / TILE)
        for dx in (-1, 0, 1):   # neighbours too: a streak near a tile edge needs the next tile
            for dy in (-1, 0, 1):
                keys.add((tx + dx, ty + dy))
    return sorted(keys)


def fetch(points):
    kinds = '|'.join(WATERWAYS)
    boxes = [f'way["waterway"~"^({kinds})$"]({ty * TILE:.1f},{tx * TILE:.1f},{(ty + 1) * TILE:.1f},{(tx + 1) * TILE:.1f});'
             for tx, ty in tiles(points)]
    elements, chunk = {}, 8
    cache = OUT / '.chunks'   # resume after a failed run; removed once the raw file is written
    cache.mkdir(parents=True, exist_ok=True)
    for i in range(0, len(boxes), chunk):
        done = cache / f'{i // chunk:03d}.json'
        if done.is_file():
            for e in json.loads(done.read_text(encoding='utf-8')):
                elements[e['id']] = e
            continue
        found = overpass(boxes[i:i + chunk], attempts=3)
        if found is None:   # a dense chunk can time out: fetch its tiles one by one
            found = []
            for k, box in enumerate(boxes[i:i + chunk]):
                tile_file = cache / f'{i // chunk:03d}_{k}.tile'
                if tile_file.is_file():
                    found += json.loads(tile_file.read_text(encoding='utf-8'))
                    continue
                part = overpass([box], attempts=12)
                if part is None:
                    raise SystemExit('Overpass unavailable; chunks fetched so far are kept for the next run.')
                tile_file.write_text(json.dumps(part), encoding='utf-8')
                found += part
        done.write_text(json.dumps(found), encoding='utf-8')
        for e in found:
            elements[e['id']] = e
        print('chunk', i // chunk + 1, 'of', -(-len(boxes) // chunk), 'ways so far', len(elements), flush=True)
        time.sleep(3)
    OUT.mkdir(parents=True, exist_ok=True)
    RAW.write_text(json.dumps(dict(
        source_url=OVERPASS[0], copyright='OpenStreetMap contributors; ODbL 1.0; https://www.openstreetmap.org/copyright',
        retrieved_at_utc=datetime.now(timezone.utc).isoformat(timespec='seconds'), waterway_kinds=WATERWAYS,
        tile_degrees=TILE, tiles=len(tiles(points)), elements=sorted(elements.values(), key=lambda e: e['id'])),
        ensure_ascii=False), encoding='utf-8')
    for f in [*cache.glob('*.json'), *cache.glob('*.tile')]:
        f.unlink()
    cache.rmdir()
    print('ways', len(elements))


def overpass(boxes, attempts):
    query = f'[out:json][timeout:180];({"".join(boxes)});out geom;'
    body = urllib.parse.urlencode({'data': query}).encode()
    for attempt in range(attempts):
        request = urllib.request.Request(OVERPASS[attempt % 2], data=body, headers={'User-Agent': 'webgis-research-offline/1.0'})
        try:
            with urllib.request.urlopen(request, timeout=240) as response:
                return json.load(response)['elements']
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, ValueError) as exc:
            print('retry', len(boxes), 'tiles', attempt, exc, flush=True)
            time.sleep(min(60, 10 * (attempt + 1)))
    return None


def km_xy(lat0):
    kx = math.cos(math.radians(lat0)) * 111.32
    return lambda lon, lat: (lon * kx, lat * 110.574)


def build():
    raw = json.loads(RAW.read_text(encoding='utf-8'))
    ways = [e for e in raw['elements'] if e.get('type') == 'way' and len(e.get('geometry', [])) >= 2]
    by_node = defaultdict(list)
    for w in ways:
        by_node[w['nodes'][0]].append(w)
        by_node[w['nodes'][-1]].append(w)
    features, skipped = [], []
    for sid, lon, lat in stations():
        xy = km_xy(lat)
        px, py = xy(lon, lat)
        best = None
        for w in ways:
            pts = [xy(g['lon'], g['lat']) for g in w['geometry']]
            for i in range(len(pts) - 1):
                (ax, ay), (bx, by) = pts[i], pts[i + 1]
                dx, dy = bx - ax, by - ay
                length2 = dx * dx + dy * dy
                t = 0.0 if length2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / length2))
                d = math.hypot(ax + t * dx - px, ay + t * dy - py)
                if best is None or d < best[0]:
                    best = (d, w, i, t)
        if best is None or best[0] > MAX_SNAP_KM:
            skipped.append(dict(station=sid, nearest_km=None if best is None else round(best[0], 3)))
            continue
        d, w, i, t = best
        geom = [(g['lon'], g['lat']) for g in w['geometry']]
        snap = tuple(a + (b - a) * t for a, b in zip(geom[i], geom[i + 1]))
        forward = walk(w, [snap] + geom[i + 1:], w['nodes'][-1], by_node, xy)
        backward = walk(w, [snap] + geom[:i + 1][::-1], w['nodes'][0], by_node, xy)
        line = backward[::-1] + forward[1:]
        features.append(dict(type='Feature', id=sid, geometry=dict(type='LineString', coordinates=[[round(x, 6), round(y, 6)] for x, y in line]),
                             properties=dict(station=sid, osm_way=w['id'], waterway=w.get('tags', {}).get('waterway'),
                                             name=w.get('tags', {}).get('name'), snap_km=round(d, 3),
                                             station_fraction=round(length_km(backward, xy) / max(length_km(line, xy), 1e-9), 4))))
    OUT.mkdir(parents=True, exist_ok=True)
    out = OUT / 'streaks.geojson'
    out.write_text(json.dumps(dict(type='FeatureCollection', features=features), ensure_ascii=False), encoding='utf-8')
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    (OUT / 'manifest.json').write_text(json.dumps(dict(
        version='STATION_STREAKS_20261210', builder='scripts/spatial/build_station_streaks.py',
        definition=f'Up to {STREAK_KM} km of the nearest OSM waterway centreline on each side of a station with an approved '
                   f'location and no Tien chainage; snap at most {MAX_SNAP_KM} km. Display only: coloured with the value at '
                   'that station, never interpolated between stations, no hydraulic meaning.',
        source=dict(path=RAW.name, sha256=sha(RAW), retrieved_at_utc=raw['retrieved_at_utc'], copyright=raw['copyright'],
                    waterway_kinds=raw['waterway_kinds'], ways=len(ways)),
        streaks=len(features), skipped=skipped, outputs={'streaks.geojson': sha(out)}),
        ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print('streaks', len(features), 'skipped', len(skipped))


def length_km(line, xy):
    pts = [xy(*p) for p in line]
    return sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))


def walk(way, start, end_node, by_node, xy):
    """Follow the polyline for STREAK_KM; at a way end, continue on the connected way with the smallest turn."""
    line, left, seen = [start[0]], STREAK_KM, {way['id']}
    pts = start
    while True:
        for a, b in zip(pts, pts[1:]):
            step = math.dist(xy(*a), xy(*b))
            if step >= left:
                f = left / step
                line.append((a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f))
                return line
            line.append(b)
            left -= step
        nxt, best_turn = None, None
        heading = math.atan2(*reversed([q - p for p, q in zip(xy(*line[-2]), xy(*line[-1]))])) if len(line) > 1 else 0
        for w in by_node.get(end_node, []):
            if w['id'] in seen:
                continue
            geom = [(g['lon'], g['lat']) for g in w['geometry']]
            if w['nodes'][-1] == end_node:
                geom, far = geom[::-1], w['nodes'][0]
            else:
                far = w['nodes'][-1]
            h = math.atan2(*reversed([q - p for p, q in zip(xy(*geom[0]), xy(*geom[1]))]))
            turn = abs((h - heading + math.pi) % (2 * math.pi) - math.pi)
            if turn < math.radians(60) and (best_turn is None or turn < best_turn):
                nxt, best_turn = (w, geom, far), turn
        if nxt is None:
            return line
        w, pts, end_node = nxt
        seen.add(w['id'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--fetch', action='store_true', help='download OSM waterways for station tiles first')
    args = parser.parse_args()
    if args.fetch:
        fetch(stations())
    build()
