"""Spatial interpolation benchmark B0 (Leave-One-Station-Out) on the frozen unified EC set.

Protocol: outputs/spatial/spatial_b0_20261201/protocol.json, committed before any prediction is computed.
Reads (read-only): data/derived/ec_unified_20261129/ec_unified.csv, data/metadata/station_master_v2.csv,
the GRIT GPKG in the main checkout and, for the APP comparator only, the running backend code of the main
checkout (D:\\Study\\TLCN) in postgres mode through the read-only role. Writes only outputs/spatial/spatial_b0_20261201/.
  D:\\Study\\TLCN\\.venv\\Scripts\\python.exe -I scripts/spatial/b0_benchmark.py
"""
from __future__ import annotations

import hashlib
import itertools
import json
import math
import os
import platform
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

WORKTREE = Path(__file__).resolve().parents[2]
if str(WORKTREE) not in sys.path:
    sys.path.insert(0, str(WORKTREE))
from scripts.spatial import grit_network as gn  # noqa: E402

OUT = WORKTREE / "outputs/spatial/spatial_b0_20261201"
PROTOCOL = OUT / "protocol.json"
NETWORK_METHODS = ["NN_NET", "LIN_NET", "IDW_NET", "IDW_EUC"]
DENSITY_MIN_ANCHORS = 4
THRESHOLDS = (156.25, 625.0)
TZ = ZoneInfo("Asia/Ho_Chi_Minh")


# ---------------- pure functions (unit-tested) ----------------
def station_values(ec: pd.DataFrame, typ: str) -> dict:
    """{(date, station): (value, multi_valued_day)} for one observation type; types are never mixed."""
    out = {}
    if typ == "daily_max_2peaks":
        peaks = ec[ec.aggregation.isin(["tidal_peak_am", "tidal_peak_pm"])]
        for (s, d), g in peaks.groupby(["station", "observation_date"]):
            if set(g.aggregation) == {"tidal_peak_am", "tidal_peak_pm"}:
                out[(d, s)] = (float(g.ec_mS_m.max()), bool(g.aggregation.duplicated().any()))
        return out
    sub = ec[ec.aggregation == typ]
    for (s, d), g in sub.groupby(["station", "observation_date"]):
        out[(d, s)] = (float(g.ec_mS_m.max()), len(g) > 1)
    return out


def classify(s, anchors, dist, comp, tol_km):
    if not anchors:
        return "NO_ANCHOR", None
    same = [a for a in anchors if comp.get(a) == comp.get(s) and math.isfinite(dist(s, a))]
    if not same:
        return "CROSS_ROUTE_ONLY", None
    if len(same) == 1:
        return "ONE_ANCHOR", None
    pairs = []
    for a, b in itertools.combinations(sorted(same), 2):
        dab = dist(a, b)
        if dist(a, s) + dist(s, b) - dab <= tol_km:
            pairs.append((dab, a, b))
    if pairs:
        _, a, b = min(pairs)
        return "INTERIOR", (a, b)
    return "ONE_SIDED", None


def _idw(pairs):
    exact = [v for d, v in pairs if d <= 1e-9]
    if exact:
        return float(np.mean(exact))
    w = [1.0 / (d * d) for d, _ in pairs]
    return float(sum(wi * v for wi, (_, v) in zip(w, pairs)) / sum(w))


def predict(method, s, anchors, values, dist, euclid, comp, pair):
    same = [a for a in anchors if comp.get(a) == comp.get(s) and math.isfinite(dist(s, a))]
    if method == "NN_NET":
        if not same:
            return None
        dmin = min(dist(s, a) for a in same)
        return float(np.mean([values[a] for a in same if dist(s, a) - dmin <= 1e-9]))
    if method == "LIN_NET":
        if pair is None:
            return None
        a, b = pair
        return values[a] + (values[b] - values[a]) * dist(a, s) / dist(a, b)
    if method == "IDW_NET":
        return _idw([(dist(s, a), values[a]) for a in same]) if same else None
    if method == "IDW_EUC":
        return _idw([(euclid(s, a), values[a]) for a in anchors]) if anchors else None
    raise ValueError(method)


def build_cases(typ, values, stations, dist, euclid, comp, tol_km, variant="base"):
    by_day = {}
    for (d, s), v in values.items():
        if s in stations and s in comp:
            by_day.setdefault(d, {})[s] = v
    cases = []
    for d in sorted(by_day):
        day = by_day[d]
        for s in sorted(day):
            anchors = sorted(a for a in day if a != s)  # the hidden station is removed before anything else
            vals = {a: day[a][0] for a in anchors}
            cat, pair = classify(s, anchors, dist, comp, tol_km)
            same = [a for a in anchors if comp.get(a) == comp.get(s) and math.isfinite(dist(s, a))]
            nn = min(same, key=lambda a: (dist(s, a), a)) if same else None
            c = dict(case_id=f"{typ}|{d}|{s}", variant=variant, type=typ, date=d, station=s, observed=day[s][0],
                     multi_value_day=day[s][1] or any(day[a][1] for a in anchors), anchors=anchors,
                     n_anchors=len(anchors), n_anchors_same_route=len(same), category=cat,
                     bracket_a=pair[0] if pair else None, bracket_b=pair[1] if pair else None,
                     bracket_span_km=dist(*pair) if pair else None, nn_anchor=nn,
                     nn_net_km=dist(s, nn) if nn else None,
                     nn_euc_km=min(euclid(s, a) for a in anchors) if anchors else None)
            for m in NETWORK_METHODS:
                c[f"pred_{m}"] = predict(m, s, anchors, vals, dist, euclid, comp, pair)
            cases.append(c)
    return cases


def density(cases, values, dist, euclid, comp, tol_km):
    """Thin the anchors of a FIXED case set (INTERIOR cases with >= DENSITY_MIN_ANCHORS anchors)."""
    rows = []
    for c in cases:
        if c["category"] != "INTERIOR" or len(c["anchors"]) < DENSITY_MIN_ANCHORS:
            continue
        for m in range(1, DENSITY_MIN_ANCHORS + 1):
            for sub in itertools.combinations(c["anchors"], m):
                vals = {a: values[(c["date"], a)][0] for a in sub}
                cat, pair = classify(c["station"], list(sub), dist, comp, tol_km)
                for meth in NETWORK_METHODS:
                    p = predict(meth, c["station"], list(sub), vals, dist, euclid, comp, pair)
                    rows.append(dict(case_id=c["case_id"], type=c["type"], station=c["station"], m_anchors=m,
                                     subset=";".join(sub), category=cat, method=meth, pred=p,
                                     abs_err=None if p is None else abs(p - c["observed"])))
    return pd.DataFrame(rows)


def metrics(observed, pred, n_cases):
    obs = pd.Series(observed, dtype=float).reset_index(drop=True)
    pr = pd.Series(pred, dtype=float).reset_index(drop=True)
    ok = pr.notna()
    o, p = obs[ok], pr[ok]
    err = p - o
    out = dict(n_cases=int(n_cases), n_pred=int(ok.sum()), coverage=float(ok.sum() / n_cases) if n_cases else None,
               mae=float(err.abs().mean()) if len(err) else None,
               rmse=float(math.sqrt((err ** 2).mean())) if len(err) else None,
               bias=float(err.mean()) if len(err) else None)
    for t in THRESHOLDS:
        tag = f"{int(t)}"
        hit = o >= t
        out[f"n_obs_ge_{tag}"] = int(hit.sum())
        out[f"miss_ge_{tag}"] = int((hit & (p < t)).sum())
        out[f"miss_rate_ge_{tag}"] = float((hit & (p < t)).sum() / hit.sum()) if hit.sum() else None
    return out


def season(day: str) -> str:
    y, m = int(day[:4]), int(day[5:7])
    if m >= 11:
        return f"dry_{y}_{str(y + 1)[2:]}"
    if m <= 5:
        return f"dry_{y - 1}_{str(y)[2:]}"
    return f"wet_{y}"


# ---------------- run ----------------
def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def committed_protocol() -> bytes:
    rel = PROTOCOL.relative_to(WORKTREE).as_posix()
    blob = subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=WORKTREE, capture_output=True).stdout
    dirty = subprocess.run(["git", "status", "--porcelain", "--", rel], cwd=WORKTREE, capture_output=True,
                           text=True).stdout.strip()
    if not blob or dirty or blob != PROTOCOL.read_bytes().replace(b"\r\n", b"\n"):
        raise SystemExit("protocol.json must be committed and unchanged before the benchmark runs")
    return blob


def app_comparator(proto, cases, coords):
    """Current app daily method (spatial_simulation) with the hidden station removed from its daily rows."""
    main = Path(proto["app_comparator"]["code_root"])
    sys.path.insert(0, str(main))
    import run_webgis  # noqa: E402
    run_webgis.load_local_env()
    os.environ["WEBGIS_RESEARCH_MODE"] = proto["app_comparator"]["research_mode"]
    from backend.services import spatial_simulation as sim  # noqa: E402
    axis = sim.RiverAxis(sim._read_corridor()[1])
    positions = sim._daily_positions()
    out = {}
    for c in cases:
        if c["variant"] != "base":
            continue
        rec = dict(app_error=None)
        try:
            month = sim._month(c["date"][:7])
            anchors, _, _ = sim._anchors(month)
        except Exception as exc:  # noqa: BLE001
            rec.update(app_error=f"{type(exc).__name__}: {getattr(exc, 'detail', exc)}")
            out[c["case_id"]] = rec
            continue
        rows = [r for r in positions.get(c["date"], []) if r["station"] != c["station"]]
        cand = sim._candidate_anchors(rows)
        daily = {}
        for r in cand:
            if r["chainage_km"] not in daily or r["ec_mS_m"] > daily[r["chainage_km"]]["ec_mS_m"]:
                daily[r["chainage_km"]] = r
        if daily:
            anchors = sorted(anchors[:-1] + [(km, r["ec_mS_m"]) for km, r in daily.items()])
        ch = axis.project(list(coords[c["station"]]))["chainage_km"]
        pred = sim.interpolate_anchors(ch, anchors)
        model_month = c["date"][:7] >= "2024-01"

        def kind(x):
            if x in daily:
                return f"DAILY:{daily[x]['station']}:{daily[x]['aggregation']}"
            if x == 175.0:
                return "ESTUARY_BOUNDARY_V2"
            return "MONTHLY_MODEL_ESTIMATE" if model_month else "MONTHLY_OBSERVED_MEAN"
        xs = [x for x, _ in anchors]
        if ch < xs[0] or ch > xs[-1]:
            left = right = kind(xs[0] if ch < xs[0] else xs[-1]); basis = "EXTRAPOLATED_CONSTANT"
        else:
            i = max(j for j in range(len(xs) - 1) if xs[j] <= ch)
            left, right = kind(xs[i]), kind(xs[i + 1])
            basis = "BOTH_DAILY" if left.startswith("DAILY") and right.startswith("DAILY") else "MIXED_OR_MODEL"
        aggs = sorted({r["aggregation"] for r in daily.values()})
        allowed = {"daily_max_2peaks": {"tidal_peak_am", "tidal_peak_pm"}, "at_07h": {"at_07h"}}[c["type"]]
        rec.update(pred_APP=pred, app_chainage_km=ch, app_left=left, app_right=right, app_basis=basis,
                   app_uses_estuary_boundary=not daily, app_month_model_estimate=model_month,
                   app_daily_aggregations=";".join(aggs), app_mixed_aggregation=bool(set(aggs) - allowed))
        out[c["case_id"]] = rec
    return out


def main():
    started = datetime.now(TZ).isoformat()
    blob = committed_protocol()
    proto = json.loads(blob)
    inputs = {k: Path(v["path"]) for k, v in proto["inputs"].items()}
    for k, v in proto["inputs"].items():
        got = sha(inputs[k].read_bytes())
        if got != v["sha256"]:
            raise SystemExit(f"input {k} hash {got} differs from protocol {v['sha256']}")
    ec = pd.read_csv(inputs["ec_unified"])
    master = pd.read_csv(inputs["station_master"], encoding="utf-8-sig")
    rank = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
    coords, conf = {}, {}
    for s in proto["candidate_stations"]:
        m = master[(master.canonical_station == s) & master.latitude.notna()].copy()
        m["r"] = m.coordinate_confidence.map(rank).fillna(9)
        best = m.sort_values("r").iloc[0]
        coords[s], conf[s] = (float(best.longitude), float(best.latitude)), best.coordinate_confidence
    euclid = lambda a, b: gn.km(*coords[a], *coords[b])  # noqa: E731
    tol = proto["interior_tolerance_km"]
    all_cases, snaps_out, dens_all = [], {}, []
    for variant, mode in proto["network_variants"].items():
        lines, _ = gn.load_grit(inputs["grit_gpkg"], length_mode=mode)
        snaps, dist, comp = gn.station_network(lines, coords, proto["snap_max_km"])
        if set(comp) != set(proto["candidate_stations"]):
            raise SystemExit(f"stations not placeable under {variant}: {set(coords) - set(comp)}")
        snaps_out[variant] = snaps
        for typ in proto["types"]:
            vals = station_values(ec, typ)
            cases = build_cases(typ, vals, set(proto["candidate_stations"]), dist, euclid, comp, tol, variant)
            all_cases += cases
            if variant == "base":
                dens_all.append(density(cases, vals, dist, euclid, comp, tol))
    app = app_comparator(proto, all_cases, coords)
    low = {s for s, c in conf.items() if c not in ("HIGH", "MEDIUM")}
    cdf = pd.DataFrame(all_cases)
    cdf["season"] = cdf.date.map(season)
    cdf["station_confidence"] = cdf.station.map(conf)
    cdf["low_confidence_involved"] = cdf.apply(lambda r: r.station in low or bool(set(r.anchors) & low), axis=1)
    cdf["evaluation_status"] = "exploratory_b0"
    cdf["anchors"] = cdf.anchors.map(";".join)
    for col in ("pred_APP", "app_chainage_km", "app_left", "app_right", "app_basis", "app_uses_estuary_boundary",
                "app_month_model_estimate", "app_daily_aggregations", "app_mixed_aggregation", "app_error"):
        cdf[col] = cdf.case_id.map(lambda k, col=col: app.get(k, {}).get(col))
        cdf.loc[cdf.variant != "base", col] = None
    methods = NETWORK_METHODS + ["APP"]
    case_cols = [c for c in cdf.columns if not c.startswith("pred_")]
    OUT.mkdir(parents=True, exist_ok=True)
    cdf[case_cols].to_csv(OUT / "cases.csv", index=False, lineterminator="\n", float_format="%.4f")
    pred = cdf.melt(id_vars=["case_id", "variant", "type", "date", "season", "station", "observed", "category"],
                    value_vars=[f"pred_{m}" for m in methods], var_name="method", value_name="pred")
    pred["method"] = pred.method.str[5:]
    pred = pred[~((pred.method == "APP") & (pred.variant != "base"))]
    pred["abs_err"] = (pred.pred - pred.observed).abs()
    pred.to_csv(OUT / "predictions.csv", index=False, lineterminator="\n", float_format="%.4f")

    # comparison sets
    cdf["common4"] = cdf[[f"pred_{m}" for m in NETWORK_METHODS]].notna().all(axis=1)
    subsets = {"base": cdf.variant == "base",
               "excl_multi_value_days": (cdf.variant == "base") & ~cdf.multi_value_day,
               "excl_low_confidence": (cdf.variant == "base") & ~cdf.low_confidence_involved,
               "geodesic_length": cdf.variant == "geodesic_length"}

    def table(keys):
        rows = []
        for sub_name, mask in subsets.items():
            for scope in ("COMMON_4_METHODS", "ALL_CASES"):
                d0 = cdf[mask & (cdf.common4 if scope == "COMMON_4_METHODS" else True)]
                for key_vals, g in d0.groupby(["type"] + keys) if keys else d0.groupby(["type"]):
                    key_vals = key_vals if isinstance(key_vals, tuple) else (key_vals,)
                    for m in methods:
                        if m == "APP" and sub_name == "geodesic_length":
                            continue
                        rows.append(dict(subset=sub_name, scope=scope, **dict(zip(["type"] + keys, key_vals)),
                                         method=m, **metrics(g.observed, g[f"pred_{m}"], len(g))))
        return pd.DataFrame(rows)
    table(["station"]).to_csv(OUT / "metrics_by_station.csv", index=False, lineterminator="\n", float_format="%.4f")
    by_season = pd.concat([table(["season"]), table([]).assign(season="ALL")], ignore_index=True)
    by_season.to_csv(OUT / "metrics_by_season.csv", index=False, lineterminator="\n", float_format="%.4f")

    cov = []
    base = cdf[cdf.variant == "base"]
    for typ, g in base.groupby("type"):
        for m in methods:
            for cat, gc in list(g.groupby("category")) + [("ALL", g)]:
                cov.append(dict(type=typ, method=m, category=cat, n_cases=len(gc),
                                n_pred=int(gc[f"pred_{m}"].notna().sum()),
                                coverage=float(gc[f"pred_{m}"].notna().mean())))
    pd.DataFrame(cov).to_csv(OUT / "coverage_by_method.csv", index=False, lineterminator="\n", float_format="%.4f")

    dens = pd.concat(dens_all, ignore_index=True)
    dc = []
    for (typ, m, meth), g in dens.groupby(["type", "m_anchors", "method"]):
        per_case = g.groupby("case_id").agg(cov=("pred", lambda x: x.notna().mean()), mae=("abs_err", "mean"))
        common = g.pivot_table(index=["case_id", "subset"], columns="method", values="abs_err", aggfunc="first")
        dc.append(dict(type=typ, m_anchors=m, method=meth, n_cases=per_case.shape[0], n_subsets=len(g),
                       mean_coverage=float(per_case["cov"].mean()), mae_case_mean=float(per_case.mae.mean()),
                       n_cases_with_pred=int(per_case.mae.notna().sum())))
    dcd = pd.DataFrame(dc)
    full = []
    dset = set(dens.case_id)
    for typ, g in base[base.case_id.isin(dset)].groupby("type"):
        for meth in NETWORK_METHODS:
            e = (g[f"pred_{meth}"] - g.observed).abs()
            full.append(dict(type=typ, m_anchors="all", method=meth, n_cases=len(g), n_subsets=len(g),
                             mean_coverage=float(g[f"pred_{meth}"].notna().mean()), mae_case_mean=float(e.mean()),
                             n_cases_with_pred=int(e.notna().sum())))
    pd.concat([dcd, pd.DataFrame(full)], ignore_index=True).to_csv(OUT / "density_curve.csv", index=False,
                                                                     lineterminator="\n", float_format="%.4f")
    # common-subset density (all four methods available on the same subset)
    wide = dens.pivot_table(index=["type", "case_id", "m_anchors", "subset"], columns="method", values="abs_err",
                            aggfunc="first").dropna()
    wide.reset_index().groupby(["type", "m_anchors"])[NETWORK_METHODS].mean().reset_index().assign(
        n_subsets=wide.reset_index().groupby(["type", "m_anchors"]).size().values).to_csv(
        OUT / "density_curve_common_subsets.csv", index=False, lineterminator="\n", float_format="%.4f")

    bins = [0, 5, 10, 20, math.inf]
    labels = ["0-5", "5-10", "10-20", ">20"]
    eb = base.copy()
    eb["nn_bin"] = pd.cut(eb.nn_net_km, bins=bins, labels=labels, right=False).astype(str).replace("nan", "NO_ROUTE_ANCHOR")
    ed = []
    for (typ, b), g in eb.groupby(["type", "nn_bin"]):
        for m in methods:
            ed.append(dict(type=typ, nn_network_km_bin=b, method=m, **metrics(g.observed, g[f"pred_{m}"], len(g))))
    pd.DataFrame(ed).to_csv(OUT / "error_by_distance.csv", index=False, lineterminator="\n", float_format="%.4f")

    snap_rows = [dict(variant=v, station=s, confidence=conf[s], lon=coords[s][0], lat=coords[s][1], **x)
                 for v, sn in snaps_out.items() for s, x in sn.items()]
    pd.DataFrame(snap_rows).to_csv(OUT / "station_snaps.csv", index=False, lineterminator="\n", float_format="%.5f")
    import scipy
    manifest = dict(protocol_sha256=sha(blob), started_at_local=started,
                    finished_at_local=datetime.now(TZ).isoformat(),
                    git_head=subprocess.run(["git", "rev-parse", "HEAD"], cwd=WORKTREE, capture_output=True,
                                            text=True).stdout.strip(),
                    inputs={k: v["sha256"] for k, v in proto["inputs"].items()},
                    python=platform.python_version(), numpy=np.__version__, pandas=pd.__version__,
                    scipy=scipy.__version__,
                    n_cases={f"{a}|{b}": int(n) for (a, b), n in cdf.groupby(["variant", "type"]).size().items()})
    (OUT / "run_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest["n_cases"]))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
