"""Strict daily observation layer: typed station values, location policy, GRIT routes and route interpolation.

Rules (owner decisions, WP D 01/12/2026):
- anchors share the same date, the same observation type and the same route; types are never mixed;
- one distance system per route: km from the route's coastal outlet along the GRIT path;
- no monthly anchor, no estuary boundary, no value outside the first..last anchor of a route;
- a route with fewer than two anchors that day gets no value;
- anchor locations come only from the reviewed station-location file (STRICT or RESEARCH policy).
Route geometry is read from committed artifacts (data/spatial/river_network/routes_v1); the GRIT GPKG is never read here.
"""
from __future__ import annotations

import csv
import json
import math
from bisect import bisect_right
from collections import defaultdict
from pathlib import Path

OBSERVATION_TYPES = {
    'daily_max_2peaks': ('tidal_peak_am', 'tidal_peak_pm'),
    'tidal_peak_am': ('tidal_peak_am',),
    'tidal_peak_pm': ('tidal_peak_pm',),
    'at_07h': ('at_07h',),
}
POLICIES = ('STRICT', 'RESEARCH')
METHODS = ('LINEAR', 'LOGLINEAR')
LOG_SCALE_C = 1.0  # mS/m
CONTRACT_COLUMNS = (
    'location_id', 'canonical_station', 'scope_source_ids', 'scope_station_ids', 'scope_aggregations', 'lat',
    'lon', 'location_kind', 'coordinate_quality', 'uncertainty_m', 'uncertainty_basis', 'review_state',
    'link_status', 'link_evidence', 'anchor_eligibility', 'evidence', 'reason', 'constraints', 'supersedes')
# Sources whose EC is a direct conductivity record; every other daily source is a g/L report / 0.0064.
DIRECT_EC_SOURCES = frozenset({'mrc_raw', 'mrc_inventory_20261129'})
CHAINAGE_BASIS = 'GRIT_ROUTE_KM_FROM_OUTLET'
# Two routes sharing a line give the same value up to the 1 mm rounding of route km; larger gaps are conflicts.
ROUTE_VALUE_TOLERANCE_MS_M = 1e-3


# ---------------- value transforms ----------------
def _ec(value):
    if isinstance(value, bool):
        raise ValueError('EC must be a finite nonnegative number')
    value = float(value)
    if not math.isfinite(value) or value < 0:
        raise ValueError('EC must be a finite nonnegative number')
    return value


def _method(method):
    if method not in METHODS:
        raise ValueError(f'Unknown interpolation method {method!r}')
    return method


def to_interpolation_space(ec, method, c=LOG_SCALE_C):
    """LINEAR: EC; LOGLINEAR: log1p(EC / c). EC = 0 maps to 0; negative EC is rejected."""
    ec = _ec(ec)
    return math.log1p(ec / c) if _method(method) == 'LOGLINEAR' else ec


def from_interpolation_space(value, method, c=LOG_SCALE_C):
    value = float(value)
    if not math.isfinite(value):
        raise ValueError('Interpolated value must be finite')
    return c * math.expm1(value) if _method(method) == 'LOGLINEAR' else value


def interpolate_pair(x, left, right, method):
    """Value at chainage x between two anchors (x, EC); never extrapolates."""
    (xa, va), (xb, vb) = left, right
    if not (math.isfinite(x) and math.isfinite(xa) and math.isfinite(xb)) or xb <= xa:
        raise ValueError('Invalid anchor pair')
    if x < xa or x > xb:
        raise ValueError('Chainage outside the anchor pair')
    if x == xa:
        return _ec(va)
    if x == xb:
        return _ec(vb)
    ya, yb = to_interpolation_space(va, method), to_interpolation_space(vb, method)
    value = from_interpolation_space(ya + (yb - ya) * (x - xa) / (xb - xa), method)
    return max(0.0, value)


def _anchor_ref(anchor):
    return dict(station=anchor['station'], chainage_km=anchor['chainage_km'], ec_mS_m=anchor['ec_mS_m'],
                location_id=anchor.get('location_id'), policy_tier=anchor.get('policy_tier'),
                route_membership=anchor.get('route_membership', 'MAIN'))


def _parallel_channel_blocked(chainage, left, right):
    """True when the pair would interpolate across the two channels of a braid (route_decision_20261201).

    A BRAID_PARALLEL anchor sits on the other channel of a braid whose route span is [low, high]. It connects to
    the route only through the confluence (km low, downstream) or the bifurcation (km high, upstream)."""
    for braid, other, braid_is_upstream in ((right, left, True), (left, right, False)):
        span = braid.get('braid_span_km')
        if not span:
            continue
        low, high = span
        if other.get('braid_span_km') or low < other['chainage_km'] < high:
            return True
        if braid_is_upstream and chainage > low:
            return True
        if not braid_is_upstream and chainage < high:
            return True
    return False


def evaluate_on_route(chainage, anchors, method, max_spacing_km=None):
    """Interpolate between the two adjacent anchors of one route; null outside [first, last].

    With max_spacing_km, a pair of adjacent anchors farther apart than the limit gives no value
    (INSUFFICIENT_SPATIAL_SUPPORT); the pair and its spacing are still reported for display."""
    base = dict(ec_mS_m=None, left=None, right=None, anchor_spacing_km=None)
    if len(anchors) < 2:
        return dict(base, status='INSUFFICIENT_ANCHORS')
    xs = [a['chainage_km'] for a in anchors]
    if chainage < xs[0] or chainage > xs[-1]:
        return dict(base, status='OUTSIDE_ANCHOR_DOMAIN')
    index = min(len(xs) - 2, max(0, bisect_right(xs, chainage) - 1))
    left, right = anchors[index], anchors[index + 1]
    spacing = right['chainage_km'] - left['chainage_km']
    if max_spacing_km is not None and spacing > max_spacing_km:
        return dict(base, status='INSUFFICIENT_SPATIAL_SUPPORT', left=_anchor_ref(left), right=_anchor_ref(right),
                    anchor_spacing_km=spacing)
    if _parallel_channel_blocked(chainage, left, right):
        return dict(base, status='PARALLEL_CHANNEL_NOT_CONNECTED', left=_anchor_ref(left), right=_anchor_ref(right),
                    anchor_spacing_km=spacing)
    value = interpolate_pair(chainage, (left['chainage_km'], left['ec_mS_m']),
                             (right['chainage_km'], right['ec_mS_m']), method)
    return dict(ec_mS_m=value, status='INTERPOLATED', left=_anchor_ref(left), right=_anchor_ref(right),
                anchor_spacing_km=right['chainage_km'] - left['chainage_km'])


# ---------------- station location file ----------------
def _split(value):
    items = [item.strip() for item in (value or '').replace('|', ';').split(';')]
    items = [item for item in items if item]
    # '*' and 'ALL' both mean every value (station_location files write ALL)
    return None if not items or '*' in items or 'ALL' in items else set(items)


def read_station_locations(path):
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        missing = [c for c in CONTRACT_COLUMNS if c not in (reader.fieldnames or [])]
        if missing:
            raise ValueError(f'Station location file lacks contract columns: {missing}')
        rows = []
        for row in reader:
            row = {k: (v or '').strip() for k, v in row.items() if k}
            try:
                lat, lon = float(row['lat']), float(row['lon'])
                row['coordinate'] = [lon, lat] if (math.isfinite(lat) and math.isfinite(lon)
                                                   and -90 <= lat <= 90 and -180 <= lon <= 180) else None
            except ValueError:
                row['coordinate'] = None
            rows.append(row)
    ids = [r['location_id'] for r in rows]
    if len(ids) != len(set(ids)):
        raise ValueError('Duplicate location_id in station location file')
    return rows


def location_policy_tier(row):
    """'STRICT', 'RESEARCH' or None for one location row (independent of scope)."""
    # Owner decision 01/12: STRICT needs a VERIFIED coordinate AND a VERIFIED river link; RESEARCH accepts a
    # VERIFIED or owner-approved APPROXIMATE coordinate with a VERIFIED or PROVISIONAL link (never REJECTED/NONE).
    if (row.get('coordinate') is None or row['review_state'] != 'OWNER_APPROVED'
            or row['link_status'] not in ('VERIFIED', 'PROVISIONAL')):
        return None
    quality, eligibility = row['coordinate_quality'], row['anchor_eligibility']
    if quality == 'VERIFIED' and eligibility == 'STRICT' and row['link_status'] == 'VERIFIED':
        return 'STRICT'
    if quality in ('VERIFIED', 'APPROXIMATE') and eligibility in ('STRICT', 'RESEARCH_IF_APPROVED'):
        return 'RESEARCH'
    return None


def eligible_for_policy(row, policy):
    tier = location_policy_tier(row)
    return tier == 'STRICT' if policy == 'STRICT' else tier in ('STRICT', 'RESEARCH')


def _in_scope(row, station, source_id, aggregation):
    stations = _split(row['scope_station_ids'])
    if row['canonical_station'] != station and (stations is None or station not in stations):
        return False
    sources, aggregations = _split(row['scope_source_ids']), _split(row['scope_aggregations'])
    return (sources is None or source_id in sources) and (aggregations is None or aggregation in aggregations)


def select_location(locations, policy, station, source_id, aggregation):
    """(row, None) for the single eligible location of an observation, else (None, reason code)."""
    if policy not in POLICIES:
        raise ValueError(f'Unknown anchor policy {policy!r}')
    superseded = {item for row in locations for item in (_split(row['supersedes']) or ())}
    named = [r for r in locations if r['location_id'] not in superseded
             and (r['canonical_station'] == station or station in (_split(r['scope_station_ids']) or ()))]
    if not named:
        return None, 'NO_LOCATION_RECORD'
    scoped = [r for r in named if _in_scope(r, station, source_id, aggregation)]
    if not scoped:
        return None, 'OUT_OF_LOCATION_SCOPE'
    eligible = [r for r in scoped if eligible_for_policy(r, policy)]
    if not eligible:
        return None, 'NOT_ELIGIBLE_FOR_POLICY'
    if len(eligible) > 1:
        return None, 'AMBIGUOUS_LOCATION'
    return eligible[0], None


# ---------------- typed daily values ----------------
def typed_station_values(rows, observation_type):
    """{date: {station: value record}} for one type; daily_max_2peaks needs both tidal peaks of the day."""
    if observation_type not in OBSERVATION_TYPES:
        raise ValueError(f'Unknown observation type {observation_type!r}')
    allowed = OBSERVATION_TYPES[observation_type]
    grouped = defaultdict(list)
    for row in rows:
        if row['aggregation'] in allowed:
            grouped[(row['observation_date'], row['station'])].append(row)
    result = defaultdict(dict)
    for (day, station), group in grouped.items():
        aggregations = [r['aggregation'] for r in group]
        if set(aggregations) != set(allowed):
            continue
        best = max(group, key=lambda r: float(r['ec_mS_m']))
        result[day][station] = dict(
            station=station, observation_date=day, observation_type=observation_type,
            ec_mS_m=float(best['ec_mS_m']), aggregations=sorted(set(aggregations)),
            multi_value_day=len(aggregations) != len(set(aggregations)),
            value_count=len(group), source_ids=sorted({r['source_id'] for r in group}),
            source_rows=[dict(source_id=r['source_id'], source_file=r['source_file'], source_row=r['source_row'],
                              aggregation=r['aggregation'], ec_mS_m=float(r['ec_mS_m']),
                              observation_time_local=r['observation_time_local']) for r in group],
            observation_time_local=best['observation_time_local'], value_aggregation=best['aggregation'],
            converted_from_g_l=all(r['source_id'] not in DIRECT_EC_SOURCES for r in group))
    return dict(result)


# ---------------- daily_max_2peaks label rules ----------------
# LEGACY: max of every AM and PM value of the day (both phases required), typed_station_values above.
# CORRECTED: the corrected daily label of ec_peak_events_20261201, i.e. the max of the first-published
# values of the day's tide peak events; a value exists only for COMPLETE days. A republished peak is one
# event, so it is counted once.
LABEL_RULES = ('LEGACY', 'CORRECTED')
PEAK_PHASES = ('tidal_peak_am', 'tidal_peak_pm')


def corrected_station_values(label_rows, provenance):
    """{date: {station: value record}} for daily_max_2peaks from corrected label rows.

    Each label row: station, label_date, status, value_ec_ms_m, n_events, event_ids, peak_times, source_ids,
    n_appearances. The location scope of the value is checked for both peak phases of each event source;
    those scope rows carry no value of their own (ec_mS_m None)."""
    result = defaultdict(dict)
    for row in label_rows:
        if row['status'] != 'COMPLETE' or row['value_ec_ms_m'] is None:
            continue
        day, station, value = str(row['label_date']), row['station'], _ec(row['value_ec_ms_m'])
        sources = sorted(row['source_ids'] or ())
        result[day][station] = dict(
            station=station, observation_date=day, observation_type='daily_max_2peaks', ec_mS_m=value,
            aggregations=list(PEAK_PHASES), multi_value_day=False, value_count=int(row['n_events']),
            source_ids=sources,
            source_rows=[dict(source_id=source, source_file=provenance, source_row=None, aggregation=phase,
                              ec_mS_m=None, observation_time_local=None, role='LOCATION_SCOPE_CHECK')
                         for source in sources for phase in PEAK_PHASES],
            observation_time_local=None, value_aggregation='daily_max_2peaks',
            converted_from_g_l=all(source not in DIRECT_EC_SOURCES for source in sources),
            label_rule='CORRECTED', label_status=row['status'], event_ids=list(row['event_ids'] or ()),
            peak_times=list(row['peak_times'] or ()), n_appearances=row.get('n_appearances'))
    return dict(result)


# ---------------- GRIT route network (committed artifacts) ----------------
def _km(lon1, lat1, lon2, lat2):
    p1, p2, dl, dp = map(math.radians, (lat1, lat2, lon2 - lon1, lat2 - lat1))
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0088 * 2 * math.asin(min(1, math.sqrt(h)))


def read_route_decisions(path):
    """{location_id: {route_id: decision}} from route_decision_20261201 (BRAID_PARALLEL research members)."""
    decisions = defaultdict(dict)
    with Path(path).open(encoding='utf-8-sig', newline='') as stream:
        for row in csv.DictReader(stream):
            if row['membership'] != 'BRAID_PARALLEL' or row['status'] != 'OWNER_APPROVED_RESEARCH':
                raise ValueError(f"Unsupported route decision {row['decision_id']}")
            low, high = float(row['span_low_km']), float(row['span_high_km'])
            chainage = float(row['projected_chainage_km'])
            if not low < chainage < high:
                raise ValueError(f"Route decision {row['decision_id']}: chainage outside the braid span")
            if row['route_id'] in decisions[row['location_id']]:
                raise ValueError(f"Duplicate route decision for {row['location_id']} {row['route_id']}")
            decisions[row['location_id']][row['route_id']] = dict(
                decision_id=row['decision_id'], chainage_km=chainage, braid_span_km=[low, high],
                channel_grit_ids=row['channel_grit_ids'].split(';'), membership=row['membership'],
                hydraulic_connectivity=row['hydraulic_connectivity'])
    return dict(decisions)


class RouteNetwork:
    """GRIT lines with route membership; snapping is identical to the B0 / audit `snap()`."""

    def __init__(self, lines, routes, manifest, route_decisions=None):
        self.lines, self.routes, self.manifest = lines, routes, manifest
        self.route_decisions = route_decisions or {}
        self._positions = {}

    def _route_node_km(self, route_id, km, tolerance_km=0.002):
        """Exact chainage of the route node (a line end) nearest to a rounded km value."""
        ends = [x for line in self.lines if route_id in line['routes'] for x in line['routes'][route_id]]
        best = min(ends, key=lambda x: abs(x - km)) if ends else None
        if best is None or abs(best - km) > tolerance_km:
            raise ValueError(f'No {route_id} node within {tolerance_km} km of km {km}')
        return best

    def with_route_decisions(self, decisions):
        """Same network with approved research route members on parallel branches.

        The decision file rounds km to 0.001. Each braid anchor is placed at the exact chainage of the braid's
        confluence on its route plus the decided offset, which is the same on every route, so routes that share
        the trunk below the confluence give the same value there (no ROUTE_CONFLICT from rounding)."""
        exact = {}
        for location_id, by_route in decisions.items():
            exact[location_id] = {}
            for route_id, d in by_route.items():
                low, high = d['braid_span_km']
                node_low, node_high = self._route_node_km(route_id, low), self._route_node_km(route_id, high)
                exact[location_id][route_id] = dict(d, chainage_km=node_low + (d['chainage_km'] - low),
                                                    braid_span_km=[node_low, node_high])
        return RouteNetwork(self.lines, self.routes, self.manifest, exact)

    @classmethod
    def from_dir(cls, directory):
        directory = Path(directory)
        network = json.loads((directory / 'network_lines.geojson').read_text(encoding='utf-8'))
        routes = json.loads((directory / 'routes.geojson').read_text(encoding='utf-8'))
        manifest = json.loads((directory / 'manifest.json').read_text(encoding='utf-8'))
        lines = []
        for feature in network['features']:
            props = feature['properties']
            pts = [tuple(p) for p in feature['geometry']['coordinates']]
            lines.append(dict(gid=props['grit_gid'], name=props['name'], pts=pts, length_km=props['length_km'],
                              geo_km=props['geo_km'], routes={k: tuple(v) for k, v in props['routes'].items()}))
        route_info = {f['properties']['route_id']: dict(f['properties'], coordinates=f['geometry']['coordinates'])
                      for f in routes['features']}
        return cls(lines, route_info, manifest)

    def snap(self, lon, lat):
        sx, sy = 111.195 * math.cos(math.radians(lat)), 111.195
        best = None
        for li, ln in enumerate(self.lines):
            pts, acc, geo = ln['pts'], 0.0, ln['geo_km'] or 1e-9
            for a, b in zip(pts, pts[1:]):
                ax, ay = (a[0] - lon) * sx, (a[1] - lat) * sy
                dx, dy = (b[0] - a[0]) * sx, (b[1] - a[1]) * sy
                den = dx * dx + dy * dy
                t = 0.0 if den == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / den))
                d = math.hypot(ax + t * dx, ay + t * dy)
                seg = _km(*a, *b)
                if best is None or d < best[0]:
                    best = (d, li, (acc + t * seg) / geo * ln['length_km'])
                acc += seg
        return best

    @staticmethod
    def chainage(line, route_id, along_km):
        up_km, down_km = line['routes'][route_id]
        return up_km + (along_km if down_km >= up_km else -along_km)

    def route_positions(self, lon, lat, max_km):
        key = (lon, lat, max_km)
        if key not in self._positions:
            self._positions[key] = self._route_positions(lon, lat, max_km)
        return dict(self._positions[key])

    def _route_positions(self, lon, lat, max_km):
        offset, li, along = self.snap(lon, lat)
        line = self.lines[li]
        on_network = offset <= max_km
        return dict(offset_km=offset, line_index=li, along_km=along, grit_gid=line['gid'], grit_name=line['name'],
                    within_snap_distance=on_network,
                    routes={rid: self.chainage(line, rid, along) for rid in line['routes']} if on_network else {})

    def line_vertex_along(self, line):
        acc, geo, out = 0.0, line['geo_km'] or 1e-9, [0.0]
        for a, b in zip(line['pts'], line['pts'][1:]):
            acc += _km(*a, *b)
            out.append(acc / geo * line['length_km'])
        return out

    def point_at(self, line, along_km):
        along = self.line_vertex_along(line)
        i = min(len(along) - 2, max(0, bisect_right(along, along_km) - 1))
        span = along[i + 1] - along[i]
        t = 0.0 if span <= 0 else min(1.0, max(0.0, (along_km - along[i]) / span))
        a, b = line['pts'][i], line['pts'][i + 1]
        return [round(a[0] + t * (b[0] - a[0]), 8), round(a[1] + t * (b[1] - a[1]), 8)]

    def piece(self, line, start, end):
        along = self.line_vertex_along(line)
        inner = [list(p) for p, a in zip(line['pts'], along) if start < a < end]
        return [self.point_at(line, start)] + [[round(x, 8), round(y, 8)] for x, y in inner] + [self.point_at(line, end)]


# ---------------- strict layer assembly ----------------
def place_anchors(day_values, locations, policy, network, snap_max_km):
    """Return (anchors_by_route, observations) for one date and type; every exclusion has a reason code."""
    anchors = defaultdict(list)
    observations = []
    for station, value in sorted(day_values.items()):
        record = dict(value, is_anchor=False, anchor_exclusion_reason=None, coordinate=None, location_id=None,
                      coordinate_quality=None, policy_tier=None, routes={}, snap_offset_km=None)
        chosen, reason = None, None
        if locations is None:
            reason = 'LOCATION_FILE_UNAVAILABLE'
        else:
            picks = [select_location(locations, policy, station, r['source_id'], r['aggregation'])
                     for r in value['source_rows']]
            ids = {row['location_id'] for row, _ in picks if row}
            failures = [why for row, why in picks if row is None]
            if failures:
                reason = failures[0]
            elif len(ids) != 1:
                reason = 'INCONSISTENT_LOCATION_FOR_TYPE'
            else:
                chosen = picks[0][0]
        if chosen is not None:
            position = network.route_positions(chosen['coordinate'][0], chosen['coordinate'][1], snap_max_km)
            record.update(coordinate=chosen['coordinate'], location_id=chosen['location_id'],
                          coordinate_quality=chosen['coordinate_quality'], policy_tier=location_policy_tier(chosen),
                          uncertainty_m=chosen['uncertainty_m'], location_kind=chosen['location_kind'],
                          snap_offset_km=round(position['offset_km'], 6), grit_gid=position['grit_gid'],
                          grit_name=position['grit_name'],
                          routes={k: round(v, 6) for k, v in position['routes'].items()})
            decision = getattr(network, 'route_decisions', {}).get(chosen['location_id'])
            record['route_membership'] = 'MAIN' if position['routes'] else None
            if not position['within_snap_distance']:
                reason = 'SNAP_DISTANCE_EXCEEDED'
            elif not position['routes'] and decision:
                if any(str(position['grit_gid']) not in d['channel_grit_ids'] for d in decision.values()):
                    reason = 'ROUTE_DECISION_CHANNEL_MISMATCH'
                else:
                    record.update(routes={k: round(d['chainage_km'], 6) for k, d in decision.items()},
                                  route_membership='BRAID_PARALLEL',
                                  braid_span_km={k: d['braid_span_km'] for k, d in decision.items()},
                                  route_decision_ids={k: d['decision_id'] for k, d in decision.items()})
            elif not position['routes']:
                reason = 'NOT_ON_ANY_ROUTE'
        if reason is None:
            record['is_anchor'] = True
            for route_id, chainage in record['routes'].items():
                anchors[route_id].append(dict(
                    station=station, route_id=route_id, chainage_km=round(chainage, 6),
                    chainage_basis=CHAINAGE_BASIS, ec_mS_m=value['ec_mS_m'],
                    observation_type=value['observation_type'], aggregations=value['aggregations'],
                    observation_date=value['observation_date'], observation_time_local=value['observation_time_local'],
                    source_ids=value['source_ids'], source_id=';'.join(value['source_ids']),
                    multi_value_day=value['multi_value_day'], converted_from_g_l=value['converted_from_g_l'],
                    location_id=record['location_id'], coordinate=record['coordinate'],
                    coordinate_quality=record['coordinate_quality'], policy_tier=record['policy_tier'],
                    snap_offset_km=record['snap_offset_km'],
                    route_membership=record.get('route_membership') or 'MAIN',
                    braid_span_km=(record.get('braid_span_km') or {}).get(route_id)))
        record['anchor_exclusion_reason'] = reason
        observations.append(record)
    result = {}
    for route_id in network.routes:
        ordered = sorted(anchors.get(route_id, []), key=lambda a: a['chainage_km'])
        coincident = {a['station'] for a, b in zip(ordered, ordered[1:])
                      if abs(b['chainage_km'] - a['chainage_km']) < 1e-6} | \
                     {b['station'] for a, b in zip(ordered, ordered[1:])
                      if abs(b['chainage_km'] - a['chainage_km']) < 1e-6}
        result[route_id] = [a for a in ordered if a['station'] not in coincident]
        for record in observations:
            if record['station'] in coincident:
                record['is_anchor'] = False
                record['anchor_exclusion_reason'] = 'COINCIDENT_ANCHOR_POSITION'
    return result, observations


def route_summary(route_id, network, anchors):
    spacing = [round(b['chainage_km'] - a['chainage_km'], 6) for a, b in zip(anchors, anchors[1:])]
    info = network.routes[route_id]
    return dict(route_id=route_id, label=info['label'], length_km=info['length_km'], n_anchors=len(anchors),
                anchors=anchors, anchor_spacing_km=spacing,
                anchor_domain_km=[anchors[0]['chainage_km'], anchors[-1]['chainage_km']] if len(anchors) >= 2 else None,
                status='INTERPOLATION_AVAILABLE' if len(anchors) >= 2 else 'INSUFFICIENT_ANCHORS')


def _merge(evaluations):
    values = {rid: e for rid, e in evaluations.items() if e['ec_mS_m'] is not None}
    if len(values) == 1:
        return next(iter(values.values())), 'INTERPOLATED'
    if len(values) > 1:
        numbers = [e['ec_mS_m'] for e in values.values()]
        if max(numbers) - min(numbers) <= ROUTE_VALUE_TOLERANCE_MS_M:
            return next(iter(values.values())), 'INTERPOLATED'
        return None, 'ROUTE_CONFLICT'
    statuses = {e['status'] for e in evaluations.values()}
    for status in ('INSUFFICIENT_SPATIAL_SUPPORT', 'PARALLEL_CHANNEL_NOT_CONNECTED', 'OUTSIDE_ANCHOR_DOMAIN'):
        if status in statuses:
            return None, status
    return None, 'INSUFFICIENT_ANCHORS'


def strict_segments(network, anchors_by_route, method, step_km=1.0, extra=None, max_spacing_km=None):
    """Route pieces as GeoJSON features; shared trunk lines appear once with every route's evaluation."""
    extra = extra or {}
    features = []
    for li, line in enumerate(network.lines):
        if not line['routes']:
            continue
        cuts = {0.0, line['length_km']}
        n = max(1, math.ceil(line['length_km'] / step_km))
        cuts |= {line['length_km'] * i / n for i in range(1, n)}
        for route_id in line['routes']:
            up_km, down_km = line['routes'][route_id]
            for anchor in anchors_by_route.get(route_id, []):
                along = (anchor['chainage_km'] - up_km) * (1 if down_km >= up_km else -1)
                if 0 < along < line['length_km']:
                    cuts.add(along)
        cuts = sorted(cuts)
        for index, (start, end) in enumerate(zip(cuts, cuts[1:])):
            if end - start < 1e-9:
                continue
            middle = (start + end) / 2
            chainages, evaluations, ends = {}, {}, {}
            for route_id in line['routes']:
                a, b = (RouteNetwork.chainage(line, route_id, x) for x in (start, end))
                chainages[route_id] = [round(a, 6), round(b, 6)]
                anchors = anchors_by_route.get(route_id, [])
                evaluation = evaluate_on_route(RouteNetwork.chainage(line, route_id, middle), anchors, method,
                                               max_spacing_km)
                evaluations[route_id] = evaluation
                if evaluation['ec_mS_m'] is not None:
                    ends[route_id] = [evaluate_on_route(x, anchors, method)['ec_mS_m'] for x in (a, b)]
            chosen, status = _merge(evaluations)
            chosen_route = next((rid for rid, e in evaluations.items() if e is chosen), None)
            shown = chosen or next((e for e in evaluations.values() if e['status'] == status and e['left']), None)
            value = chosen['ec_mS_m'] if chosen else None
            start_ec, end_ec = ends.get(chosen_route, (None, None)) if chosen else (None, None)
            features.append(dict(type='Feature', id=f'GRIT_{line["gid"]}_{index:03d}',
                geometry=dict(type='LineString', coordinates=network.piece(line, start, end)),
                properties=dict(segment_id=f'GRIT_{line["gid"]}_{index:03d}', grit_gid=line['gid'],
                    grit_name=line['name'], route_ids=sorted(line['routes']), route_chainage_km=chainages,
                    route_evaluations={rid: dict(ec_mS_m=None if e['ec_mS_m'] is None else round(e['ec_mS_m'], 6),
                                                 status=e['status'], left_anchor=e['left'], right_anchor=e['right'],
                                                 anchor_spacing_km=e['anchor_spacing_km'])
                                       for rid, e in evaluations.items()},
                    status=status, value_route_id=chosen_route,
                    ec_mS_m=None if value is None else round(value, 6),
                    start_ec_mS_m=None if start_ec is None else round(start_ec, 6),
                    end_ec_mS_m=None if end_ec is None else round(end_ec, 6),
                    left_anchor=shown['left'] if shown else None, right_anchor=shown['right'] if shown else None,
                    anchor_spacing_km=shown['anchor_spacing_km'] if shown else None,
                    max_anchor_spacing_km=max_spacing_km, interpolation_method=method, **extra)))
    return features


def gate_daily_estimate(link, anchors_by_route, method, max_spacing_km=None):
    """EC on the river side of a gate whose link is VERIFIED and lies between two anchors of its route."""
    if link is None:
        return dict(ec_mS_m=None, reason='GATE_LINK_MISSING')
    if link.get('link_status') != 'VERIFIED':
        return dict(ec_mS_m=None, reason='GATE_LINK_NOT_VERIFIED')
    if link.get('measured_side') != 'RIVER':
        return dict(ec_mS_m=None, reason='MEASURED_SIDE_UNKNOWN' if link.get('measured_side') in ('', 'UNKNOWN', None)
                    else 'MEASURED_SIDE_NOT_RIVER')
    route_id = link.get('route_id')
    try:
        chainage = float(link.get('route_chainage_km'))
    except (TypeError, ValueError):
        return dict(ec_mS_m=None, reason='GATE_ROUTE_POSITION_MISSING')
    if route_id not in anchors_by_route or not math.isfinite(chainage):
        return dict(ec_mS_m=None, reason='GATE_ROUTE_POSITION_MISSING')
    evaluation = evaluate_on_route(chainage, anchors_by_route[route_id], method, max_spacing_km)
    if evaluation['ec_mS_m'] is None:
        return dict(ec_mS_m=None, reason=evaluation['status'], route_id=route_id, route_chainage_km=chainage)
    return dict(ec_mS_m=evaluation['ec_mS_m'], reason=None, route_id=route_id, route_chainage_km=chainage,
                left=evaluation['left'], right=evaluation['right'], anchor_spacing_km=evaluation['anchor_spacing_km'])
