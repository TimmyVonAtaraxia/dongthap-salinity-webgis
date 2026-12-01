"""Task 6: axis classification of bulletin stations, simultaneous-day overlap, lagged correlation.

Independent re-implementation (read-only) of the GRIT projection: nearest line of any branch and
nearest line on routes draining to the Cua Tieu outlet. Does not modify data/metadata/.
"""
from __future__ import annotations

from collections import defaultdict
import heapq
import json
from math import cos, hypot, radians
import sqlite3
import struct

import numpy as np
import pandas as pd

if __package__ in (None, ""):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.audit import common

GRIT = common.SOURCE / "outputs/spatial/grit_delta_network_20261029/grit_lower_mekong_subset.gpkg"
MASTER = common.SOURCE / "data/metadata/station_master_v2.csv"
COORDS = common.SOURCE / "data/metadata/stations/station_coordinates_manual_20261129.csv"
CANDIDATES = ["HOA_DINH", "XUAN_HOA", "TAN_MY_CHANH", "CAU_CHO_GAO", "RACH_MUONG", "BINH_DAI"]
CURRENT_AXIS = {"MY_THUAN": 77.359, "DONG_TAM": 112.0, "MY_THO": 120.0, "VAM_GIONG": 150.566,
                "LONG_HAI": 162.826, "VAM_KENH": 173.152}
AXIS_LENGTH_KM = 175.0
ON_AXIS_OFFSET_KM = 1.0
UNKNOWN_OFFSET_KM = 2.5


def local_xy(lon, lat):
    return lon * 111.195 * cos(radians(10.3)), lat * 111.195


def line_points(blob: bytes):
    envelopes = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}
    offset = 8 + envelopes[(blob[3] >> 1) & 7]
    order = "<" if blob[offset] else ">"
    kind, count = struct.unpack_from(order + "II", blob, offset + 1)
    if kind != 2:
        raise ValueError("Expected LineString")
    return tuple(struct.iter_unpack(order + "dd", blob[offset + 9:offset + 9 + count * 16]))


def load_lines():
    audit = json.loads(GRIT.with_name("audit.json").read_text(encoding="utf-8"))
    outlet = audit["mouth_outlet_candidates"]["cua_tieu"]["global_id"]
    lines = []
    with sqlite3.connect(GRIT.as_uri() + "?mode=ro", uri=True) as db:
        for gid, up, down, cycle, name, blob in db.execute(
                "SELECT global_id, upstream_node_id, downstream_node_id, cycle, name, geom FROM lines"):
            pts = tuple(local_xy(*p) for p in line_points(blob))
            length = sum(hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(pts, pts[1:]))
            lines.append({"gid": gid, "up": up, "down": down, "cycle": cycle, "name": name or "", "pts": pts, "length": length})
    reverse = defaultdict(list)
    for ln in lines:
        if ln["cycle"] == 0 and ln["up"] is not None and ln["down"] is not None:
            reverse[ln["down"]].append((ln["up"], ln["length"]))
    dist = {outlet: 0.0}
    queue = [(0.0, outlet)]
    while queue:
        d, node = heapq.heappop(queue)
        if d != dist[node]:
            continue
        for up, length in reverse[node]:
            if d + length < dist.get(up, float("inf")):
                dist[up] = d + length
                heapq.heappush(queue, (d + length, up))
    for ln in lines:
        ln["to_outlet_down"] = dist.get(ln["down"]) if ln["cycle"] == 0 else None
    return lines


def project(x, y, line):
    best, travelled = None, 0.0
    for (ax, ay), (bx, by) in zip(line["pts"], line["pts"][1:]):
        dx, dy = bx - ax, by - ay
        step = hypot(dx, dy)
        if step == 0:
            continue
        f = max(0.0, min(1.0, ((x - ax) * dx + (y - ay) * dy) / step ** 2))
        off = hypot(x - ax - f * dx, y - ay - f * dy)
        along = line["length"] - travelled - f * step
        if best is None or off < best[0]:
            best = (off, along)
        travelled += step
    return best


def classify(offset_route, offset_any, same_line, confidence) -> tuple[str, str]:
    if offset_route is None:
        return "false", "no projection onto a route draining to Cua Tieu"
    if offset_route <= ON_AXIS_OFFSET_KM and same_line:
        return "true", f"route offset {offset_route:.2f} km <= {ON_AXIS_OFFSET_KM} km and nearest GRIT line is on the route"
    if not same_line and offset_any + 0.5 < offset_route:
        return "false", f"nearest GRIT line (other branch) {offset_any:.2f} km vs Cua Tieu route {offset_route:.2f} km"
    if offset_route <= UNKNOWN_OFFSET_KM:
        return "unknown", (f"route offset {offset_route:.2f} km in (1, {UNKNOWN_OFFSET_KM}] km; coordinate confidence "
                           f"{confidence}; bank gauge vs canal entrance cannot be separated from the coordinate")
    return "false", f"route offset {offset_route:.2f} km > {UNKNOWN_OFFSET_KM} km"


def axis_classification(lines) -> pd.DataFrame:
    coords = pd.read_csv(COORDS, encoding="utf-8-sig").drop_duplicates("canonical_station").set_index("canonical_station")
    master = pd.read_csv(MASTER, encoding="utf-8-sig").drop_duplicates("canonical_station").set_index("canonical_station")
    rows = []
    for station in CANDIDATES:
        src = coords if station in coords.index and pd.notna(coords.loc[station, "latitude"]) else master
        lat, lon = src.loc[station, "latitude"], src.loc[station, "longitude"]
        conf = coords.loc[station, "coordinate_confidence"] if station in coords.index else master.loc[station].get("coordinate_confidence", "")
        record = {"station": station, "latitude": lat, "longitude": lon, "coordinate_confidence": conf,
                  "metadata_axis_class": master.loc[station, "axis_class"] if station in master.index else ""}
        if pd.isna(lat):
            record.update(on_axis="unknown", evidence="no coordinate")
            rows.append(record)
            continue
        x, y = local_xy(lon, lat)
        any_best = min(((project(x, y, ln), ln) for ln in lines), key=lambda t: t[0][0])
        routed = [ln for ln in lines if ln["to_outlet_down"] is not None]
        route_best = min(((project(x, y, ln), ln) for ln in routed), key=lambda t: t[0][0]) if routed else None
        off_any, any_line = any_best[0][0], any_best[1]
        if route_best:
            (off_r, along), rline = route_best
            distance = rline["to_outlet_down"] + along
        else:
            off_r = distance = None
            rline = {"gid": None, "name": ""}
        on_axis, evidence = classify(off_r, off_any, route_best is not None and rline["gid"] == any_line["gid"], conf)
        record.update(nearest_line_gid=any_line["gid"], nearest_line_name=any_line["name"], offset_any_km=round(off_any, 3),
                      route_line_gid=rline["gid"], route_line_name=rline["name"],
                      offset_route_km=None if off_r is None else round(off_r, 3),
                      river_distance_to_cua_tieu_km=None if distance is None else round(distance, 3),
                      proposed_chainage_km=None if distance is None or on_axis == "false" else round(AXIS_LENGTH_KM - distance, 3),
                      on_axis=on_axis, evidence=evidence)
        rows.append(record)
    return pd.DataFrame(rows)


def overlap(labels: pd.DataFrame, stations: list[str]) -> pd.DataFrame:
    complete = labels[labels.status.eq("COMPLETE") & labels.station.isin(stations)].copy()
    complete["dry_season"] = complete.observation_date.map(common.dry_season)
    per_day = complete.groupby(["dry_season", "observation_date"]).station.nunique()
    out = []
    for season, counts in per_day.groupby(level=0):
        out.append({"dry_season": season, "n_days_any": len(counts), "n_days_ge2": int((counts >= 2).sum()),
                    "n_days_ge3": int((counts >= 3).sum()), "n_days_ge4": int((counts >= 4).sum()),
                    "max_stations_same_day": int(counts.max())})
    return pd.DataFrame(out)


def lagged_corr(labels: pd.DataFrame, inner: list[str], outer="VAM_KENH", max_lag=5) -> pd.DataFrame:
    complete = labels[labels.status.eq("COMPLETE")]
    series = {s: complete[complete.station.eq(s)].set_index(pd.to_datetime(complete[complete.station.eq(s)].observation_date)).label
              for s in [outer, *inner]}
    rows = []
    for station in inner:
        for lag in range(max_lag + 1):
            shifted = series[outer].copy()
            shifted.index = shifted.index.shift(lag, freq="D")
            joined = pd.concat([shifted.rename("outer"), series[station].rename("inner")], axis=1, join="inner")
            n = len(joined)
            pearson = joined.outer.corr(joined.inner) if n >= 3 else np.nan
            spearman = joined.outer.rank().corr(joined.inner.rank()) if n >= 3 else np.nan
            rows.append({"outer_station": outer, "inner_station": station, "lag_days": lag, "n": n,
                         "pearson": pearson, "spearman": spearman,
                         "note": "statistical association on simultaneous COMPLETE days; not a salt travel time"})
    return pd.DataFrame(rows)


def main() -> None:
    common.utf8_stdout()
    lines = load_lines()
    axis = axis_classification(lines)
    ec = common.load_ec()
    labels = common.daily_label_status(ec)
    proposed = axis[axis.on_axis.eq("true")].station.tolist()
    unknown = axis[axis.on_axis.eq("unknown")].station.tolist()
    sets = {"current_axis": list(CURRENT_AXIS), "current_plus_true": list(CURRENT_AXIS) + proposed,
            "current_plus_true_and_unknown": list(CURRENT_AXIS) + proposed + unknown}
    frames = []
    for name, stations in sets.items():
        part = overlap(labels, stations)
        part.insert(0, "station_set", name)
        part.insert(1, "stations", ";".join(stations))
        frames.append(part)
    report = pd.concat(frames, ignore_index=True)
    axis.to_csv(common.OUT / "axis_classification.csv", index=False, lineterminator="\n")
    report.to_csv(common.OUT / "spatial_overlap_report.csv", index=False, lineterminator="\n")
    inner = [s for s in ["LONG_HAI", "VAM_GIONG", "HOA_DINH", "XUAN_HOA", "TAN_MY_CHANH", "DONG_TAM", "RACH_MUONG"]
             if s in set(labels.station)]
    corr = lagged_corr(labels, inner)
    corr.to_csv(common.OUT / "vam_kenh_lag_correlation.csv", index=False, lineterminator="\n")
    complete = labels[labels.status.eq("COMPLETE")]
    per_station = complete[complete.station.isin(sets["current_plus_true_and_unknown"])].groupby("station").size()
    per_station.to_csv(common.OUT / "axis_station_complete_days.csv", lineterminator="\n")
    print(axis.drop(columns=["evidence"]).to_string(index=False))
    print(axis[["station", "on_axis", "evidence"]].to_string(index=False))
    print(report.drop(columns=["stations"]).to_string(index=False))
    print(per_station.to_string())
    print(corr.drop(columns=["note"]).to_string(index=False))


if __name__ == "__main__":
    main()
