"""Spatial benchmark B0-prime: B0 with the same-route rule and the log-linear method.

Versions (protocol outputs/spatial/spatial_b0prime_20261201/protocol.json, committed before any prediction):
  TOPOLOGY - the 11 B0 stations and coordinates, route rule; exploratory (includes REJECTED Hoa Dinh).
  CLEAN    - TOPOLOGY minus stations whose current coordinate is REJECTED (HOA_DINH; XUAN_HOA is not in the set).
B0 itself is not modified. Reads the same frozen inputs as B0; writes only outputs/spatial/spatial_b0prime_20261201/.
  D:\\Study\\TLCN\\.venv\\Scripts\\python.exe -I scripts/spatial/b0prime.py
"""
from __future__ import annotations

import hashlib
import itertools
import json
import math
import platform
import subprocess
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

WORKTREE = Path(__file__).resolve().parents[2]
if str(WORKTREE) not in sys.path:
    sys.path.insert(0, str(WORKTREE))
from scripts.spatial import b0_benchmark as b0  # noqa: E402
from scripts.spatial import grit_network as gn  # noqa: E402
from scripts.spatial import routes as rt  # noqa: E402

OUT = WORKTREE / "outputs/spatial/spatial_b0prime_20261201"
PROTOCOL = OUT / "protocol.json"
METHODS = ["NN_ROUTE", "LIN_ROUTE", "LOGLIN_ROUTE", "IDW_ROUTE", "IDW_EUC"]
DENSITY_MIN_ANCHORS = 3
THRESHOLDS = (156.25, 625.0)
LOG_C = 1.0


# ---------------- pure functions ----------------
def route_dist(s, a, pos):
    """Smallest chainage difference over routes that carry both points, else None."""
    d = [abs(p[s] - p[a]) for p in pos.values() if s in p and a in p]
    return min(d) if d else None


def classify_route(s, anchors, pos):
    if not anchors:
        return "NO_ANCHOR", None
    routes = [r for r, p in pos.items() if s in p]
    if not routes:
        return "OFF_ROUTE", None
    on = sorted({a for a in anchors for r in routes if a in pos[r]})
    if not on:
        return "NO_ROUTE_ANCHOR", None
    if len(on) == 1:
        return "ONE_ROUTE_ANCHOR", None
    best = None
    for r in sorted(routes):
        p, x = pos[r], pos[r][s]
        below = [a for a in anchors if a in p and p[a] < x]
        above = [a for a in anchors if a in p and p[a] > x]
        if below and above:
            a = max(below, key=lambda k: (p[k], k))
            b = min(above, key=lambda k: (p[k], k))
            key = (p[b] - p[a], r)
            if best is None or key < best[0]:
                best = (key, (r, a, b))
    return ("INTERIOR_ROUTE", best[1]) if best else ("ONE_SIDED_ROUTE", None)


def _idw(pairs):
    exact = [v for d, v in pairs if d <= 1e-9]
    if exact:
        return float(np.mean(exact))
    w = [1.0 / (d * d) for d, _ in pairs]
    return float(sum(wi * v for wi, (_, v) in zip(w, pairs)) / sum(w))


def predict_route(method, s, anchors, values, pos, euclid, bracket):
    on = [(route_dist(s, a, pos), a) for a in anchors]
    on = [(d, a) for d, a in on if d is not None]
    if method == "NN_ROUTE":
        if not on:
            return None
        dmin = min(d for d, _ in on)
        return float(np.mean([values[a] for d, a in on if d - dmin <= 1e-9]))
    if method in ("LIN_ROUTE", "LOGLIN_ROUTE"):
        if bracket is None:
            return None
        r, a, b = bracket
        p = pos[r]
        if method == "LIN_ROUTE":
            return values[a] + (values[b] - values[a]) * (p[s] - p[a]) / (p[b] - p[a])
        return rt.loglin(values[a], values[b], p[a], p[b], p[s], c=LOG_C)
    if method == "IDW_ROUTE":
        return _idw([(d, values[a]) for d, a in on]) if on else None
    if method == "IDW_EUC":
        return _idw([(euclid(s, a), values[a]) for a in anchors]) if anchors else None
    raise ValueError(method)


def build_cases(typ, values, stations, pos, euclid, b0_category, version="TOPOLOGY"):
    by_day = {}
    for (d, s), v in values.items():
        if s in stations:
            by_day.setdefault(d, {})[s] = v
    cases = []
    for d in sorted(by_day):
        day = by_day[d]
        for s in sorted(day):
            anchors = sorted(a for a in day if a != s)  # hidden station removed first
            vals = {a: day[a][0] for a in anchors}
            cat, br = classify_route(s, anchors, pos)
            route_anchors = sorted(a for a in anchors if route_dist(s, a, pos) is not None)
            nn = min(route_anchors, key=lambda a: (route_dist(s, a, pos), a)) if route_anchors else None
            cid = f"{typ}|{d}|{s}"
            c = dict(case_id=cid, version=version, type=typ, date=d, station=s, observed=day[s][0],
                     multi_value_day=day[s][1] or any(day[a][1] for a in anchors), anchors=anchors,
                     route_anchors=route_anchors, n_anchors=len(anchors), n_route_anchors=len(route_anchors),
                     category=cat, b0_category=b0_category(cid),
                     bracket_route=br[0] if br else None, bracket_a=br[1] if br else None,
                     bracket_b=br[2] if br else None,
                     bracket_span_km=(pos[br[0]][br[2]] - pos[br[0]][br[1]]) if br else None,
                     nn_route_anchor=nn, nn_route_km=route_dist(s, nn, pos) if nn else None,
                     on_routes=";".join(sorted(r for r, p in pos.items() if s in p)))
            for m in METHODS:
                c[f"pred_{m}"] = predict_route(m, s, anchors, vals, pos, euclid, br)
            cases.append(c)
    return cases


def density(cases, values, pos, euclid):
    rows = []
    for c in cases:
        if c["category"] != "INTERIOR_ROUTE" or len(c["route_anchors"]) < DENSITY_MIN_ANCHORS:
            continue
        for m in range(1, DENSITY_MIN_ANCHORS + 1):
            for sub in itertools.combinations(c["route_anchors"], m):
                vals = {a: values[(c["date"], a)][0] for a in sub}
                cat, br = classify_route(c["station"], list(sub), pos)
                for meth in METHODS:
                    if meth == "IDW_EUC":
                        continue
                    p = predict_route(meth, c["station"], list(sub), vals, pos, euclid, br)
                    rows.append(dict(case_id=c["case_id"], version=c["version"], type=c["type"],
                                     station=c["station"], m_anchors=m, subset=";".join(sub), category=cat,
                                     method=meth, pred=p, abs_err=None if p is None else abs(p - c["observed"])))
    return pd.DataFrame(rows)


def metrics(observed, pred, n_cases):
    out = b0.metrics(observed, pred, n_cases)
    o = pd.Series(observed, dtype=float).reset_index(drop=True)
    p = pd.Series(pred, dtype=float).reset_index(drop=True)
    ok = p.notna()
    o, p = o[ok], p[ok]
    for t in THRESHOLDS:
        tag = f"{int(t)}"
        hi, lo = o >= t, o < t
        out[f"recall_ge_{tag}"] = float((hi & (p >= t)).sum() / hi.sum()) if hi.sum() else None
        out[f"false_alarm_rate_ge_{tag}"] = float((lo & (p >= t)).sum() / lo.sum()) if lo.sum() else None
    return out


# ---------------- run ----------------
def committed_protocol() -> bytes:
    rel = PROTOCOL.relative_to(WORKTREE).as_posix()
    blob = subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=WORKTREE, capture_output=True).stdout
    dirty = subprocess.run(["git", "status", "--porcelain", "--", rel], cwd=WORKTREE, capture_output=True,
                           text=True).stdout.strip()
    if not blob or dirty or blob != PROTOCOL.read_bytes().replace(b"\r\n", b"\n"):
        raise SystemExit("protocol.json must be committed and unchanged before the run")
    return blob


def main():
    started = datetime.now(b0.TZ).isoformat()
    blob = committed_protocol()
    proto = json.loads(blob)
    paths = {k: Path(v["path"]) for k, v in proto["inputs"].items()}
    for k, v in proto["inputs"].items():
        if hashlib.sha256(paths[k].read_bytes()).hexdigest() != v["sha256"]:
            raise SystemExit(f"input {k} hash differs from protocol")
    ec = pd.read_csv(paths["ec_unified"])
    master = pd.read_csv(paths["station_master"], encoding="utf-8-sig")
    rank = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}
    coords, conf = {}, {}
    for s in proto["candidate_stations"]:
        m = master[(master.canonical_station == s) & master.latitude.notna()].copy()
        m["r"] = m.coordinate_confidence.map(rank).fillna(9)
        best = m.sort_values("r").iloc[0]
        coords[s], conf[s] = (float(best.longitude), float(best.latitude)), best.coordinate_confidence
    euclid = lambda a, b: gn.km(*coords[a], *coords[b])  # noqa: E731
    lines, _ = gn.load_grit(paths["grit_gpkg"], length_mode="attribute")
    routes = rt.build_routes(lines)
    snaps = {s: dict(zip(("offset_km", "line", "along_km"), gn.snap(lines, *coords[s]))) for s in coords}
    if any(v["offset_km"] > proto["snap_max_km"] for v in snaps.values()):
        raise SystemExit("a candidate station is beyond snap_max_km")
    pos = rt.positions(routes, snaps)
    b0cases = pd.read_csv(paths["b0_cases"])
    b0map = dict(zip(b0cases[b0cases.variant == "base"].case_id, b0cases[b0cases.variant == "base"].category))
    rejected = set(proto["versions"]["CLEAN"]["excluded_stations"])
    all_cases, dens = [], []
    for version, spec in proto["versions"].items():
        stations = set(proto["candidate_stations"]) - set(spec["excluded_stations"])
        vpos = {r: {s: x for s, x in p.items() if s in stations} for r, p in pos.items()}
        for typ in proto["types"]:
            vals = b0.station_values(ec, typ)
            vals = {k: v for k, v in vals.items() if k[1] in stations}
            cases = build_cases(typ, vals, stations, vpos, euclid, b0map.get, version)
            all_cases += cases
            dens.append(density(cases, vals, vpos, euclid))
    b0proto = json.loads(b0.PROTOCOL.read_text(encoding="utf-8"))  # "APP: as B0" -> B0's committed config
    app = b0.app_comparator(dict(app_comparator=b0proto["app_comparator"]),
                            [dict(c, variant="base") for c in all_cases if c["version"] == "TOPOLOGY"], coords)
    cdf = pd.DataFrame(all_cases)
    cdf["season"] = cdf.date.map(b0.season)
    low = {s for s, c in conf.items() if c not in ("HIGH", "MEDIUM")}
    cdf["low_confidence_involved"] = cdf.apply(lambda r: r.station in low or bool(set(r.anchors) & low), axis=1)
    cdf["rejected_coordinate_involved"] = cdf.apply(lambda r: r.station in rejected or bool(set(r.anchors) & rejected),
                                                    axis=1)
    cdf["evaluation_status"] = "exploratory_b0prime"
    for col in ("pred_APP", "app_basis", "app_uses_estuary_boundary", "app_mixed_aggregation"):
        cdf[col] = [app.get(k, {}).get(col) if v == "TOPOLOGY" else None for k, v in zip(cdf.case_id, cdf.version)]
    cdf["pred_APP"] = pd.to_numeric(cdf.pred_APP)
    cdf["anchors"] = cdf.anchors.map(";".join)
    cdf["route_anchors"] = cdf.route_anchors.map(";".join)
    OUT.mkdir(parents=True, exist_ok=True)
    meths = METHODS + ["APP"]
    cdf[[c for c in cdf.columns if not c.startswith("pred_")]].to_csv(OUT / "cases.csv", index=False,
                                                                       lineterminator="\n", float_format="%.4f")
    pred = cdf.melt(id_vars=["case_id", "version", "type", "date", "season", "station", "observed", "category",
                             "b0_category"], value_vars=[f"pred_{m}" for m in meths], var_name="method",
                    value_name="pred")
    pred["method"] = pred.method.str[5:]
    pred = pred[~((pred.method == "APP") & (pred.version != "TOPOLOGY"))]
    pred["abs_err"] = (pred.pred - pred.observed).abs()
    pred.to_csv(OUT / "predictions.csv", index=False, lineterminator="\n", float_format="%.4f")
    cdf["common"] = cdf[[f"pred_{m}" for m in METHODS]].notna().all(axis=1)

    def table(keys, versions=("TOPOLOGY", "CLEAN")):
        rows = []
        for ver in versions:
            for scope in ("COMMON_ROUTE_METHODS", "ALL_CASES"):
                d0 = cdf[(cdf.version == ver) & (cdf.common if scope == "COMMON_ROUTE_METHODS" else True)]
                for kv, g in d0.groupby(["type"] + keys):
                    kv = kv if isinstance(kv, tuple) else (kv,)
                    for m in meths:
                        if m == "APP" and ver != "TOPOLOGY":
                            continue
                        rows.append(dict(version=ver, scope=scope, **dict(zip(["type"] + keys, kv)), method=m,
                                         **metrics(g.observed, g[f"pred_{m}"], len(g))))
        return pd.DataFrame(rows)
    table(["station"]).to_csv(OUT / "metrics_by_station.csv", index=False, lineterminator="\n", float_format="%.4f")
    pd.concat([table(["season"]), table([]).assign(season="ALL")]).to_csv(
        OUT / "metrics_by_season.csv", index=False, lineterminator="\n", float_format="%.4f")
    cov = []
    for (ver, typ), g in cdf.groupby(["version", "type"]):
        for m in meths:
            if m == "APP" and ver != "TOPOLOGY":
                continue
            for cat, gc in list(g.groupby("category")) + [("ALL", g)]:
                cov.append(dict(version=ver, type=typ, method=m, category=cat, n_cases=len(gc),
                                n_pred=int(gc[f"pred_{m}"].notna().sum()),
                                coverage=float(gc[f"pred_{m}"].notna().mean())))
    pd.DataFrame(cov).to_csv(OUT / "coverage_by_method.csv", index=False, lineterminator="\n", float_format="%.4f")

    # impact 1: route rule, on B0 INTERIOR cases (TOPOLOGY vs B0 predictions, same cases)
    b0pred = pd.read_csv(paths["b0_predictions"])
    b0pred = b0pred[b0pred.variant == "base"]
    top = cdf[cdf.version == "TOPOLOGY"]
    imp = []
    for typ, g in top[top.b0_category == "INTERIOR"].groupby("type"):
        b0lin = b0pred[(b0pred.method == "LIN_NET")].set_index("case_id").pred
        for label, sub in (("ALL_B0_INTERIOR", g), ("STILL_INTERIOR_ROUTE", g[g.category == "INTERIOR_ROUTE"]),
                           ("CROSS_DISTRIBUTARY", g[g.category != "INTERIOR_ROUTE"])):
            imp.append(dict(type=typ, subset=label, method="B0_LIN_NET",
                            **metrics(sub.observed, sub.case_id.map(b0lin), len(sub))))
            for m in ("LIN_ROUTE", "LOGLIN_ROUTE", "NN_ROUTE", "IDW_ROUTE"):
                imp.append(dict(type=typ, subset=label, method=m, **metrics(sub.observed, sub[f"pred_{m}"], len(sub))))
    pd.DataFrame(imp).to_csv(OUT / "impact_route_rule.csv", index=False, lineterminator="\n", float_format="%.4f")

    # impact 2: coordinate quality (TOPOLOGY vs CLEAN on the same test cases, Hoa Dinh excluded from both)
    cl = cdf[cdf.version == "CLEAN"].set_index("case_id")
    tp = top[~top.station.isin(rejected)].set_index("case_id")
    common_ids = tp.index.intersection(cl.index)
    ic = []
    for typ in proto["types"]:
        ids = [i for i in common_ids if i.startswith(typ + "|")]
        for m in METHODS:
            for ver, df in (("TOPOLOGY", tp), ("CLEAN", cl)):
                sub = df.loc[ids]
                ic.append(dict(type=typ, version=ver, method=m, n_common_test_cases=len(ids),
                               n_interior_route=int((sub.category == "INTERIOR_ROUTE").sum()),
                               **metrics(sub.observed, sub[f"pred_{m}"], len(sub))))
    lost = top[top.station.isin(rejected)].groupby(["type", "category"]).size().rename("n").reset_index()
    pd.DataFrame(ic).to_csv(OUT / "impact_coordinate_quality.csv", index=False, lineterminator="\n",
                            float_format="%.4f")
    lost.to_csv(OUT / "impact_coordinate_quality_lost_cases.csv", index=False, lineterminator="\n")

    # impact 3: density (fixed case sets per version)
    dd = pd.concat(dens, ignore_index=True)
    if len(dd):
        dc = []
        for (ver, typ, m, meth), g in dd.groupby(["version", "type", "m_anchors", "method"]):
            pc = g.groupby("case_id").agg(cov=("pred", lambda x: x.notna().mean()), mae=("abs_err", "mean"))
            dc.append(dict(version=ver, type=typ, m_anchors=m, method=meth, n_cases=len(pc), n_subsets=len(g),
                           mean_coverage=float(pc["cov"].mean()), mae_case_mean=float(pc.mae.mean())))
        pd.DataFrame(dc).to_csv(OUT / "density_curve.csv", index=False, lineterminator="\n", float_format="%.4f")
        wide = dd.pivot_table(index=["version", "type", "case_id", "m_anchors", "subset"], columns="method",
                              values="abs_err", aggfunc="first").dropna().reset_index()
        agg = wide.groupby(["version", "type", "m_anchors"])[[m for m in METHODS if m != "IDW_EUC"]].mean()
        agg["n_subsets"] = wide.groupby(["version", "type", "m_anchors"]).size()
        agg.reset_index().to_csv(OUT / "density_curve_common_subsets.csv", index=False, lineterminator="\n",
                                 float_format="%.4f")

    # convexity on same-day, same-type, same-route profiles (sign of observed minus linear)
    from scipy.stats import binomtest
    cv = []
    for (ver, typ), g in cdf[cdf.category == "INTERIOR_ROUTE"].groupby(["version", "type"]):
        for st, gs in list(g.groupby("station")) + [("ALL", g)]:
            diff = gs.observed - gs.pred_LIN_ROUTE
            below, above = int((diff < 0).sum()), int((diff > 0).sum())
            cv.append(dict(version=ver, type=typ, station=st, n=len(gs), observed_below_linear=below,
                           observed_above_linear=above, ties=int((diff == 0).sum()),
                           share_below=below / max(1, below + above),
                           sign_test_p=binomtest(below, below + above, 0.5).pvalue if below + above else None,
                           median_obs_minus_linear=float(diff.median())))
    pd.DataFrame(cv).to_csv(OUT / "convexity_same_day.csv", index=False, lineterminator="\n", float_format="%.4f")

    bins = [0, 5, 10, 20, math.inf]
    eb = cdf.copy()
    eb["nn_bin"] = pd.cut(eb.nn_route_km, bins=bins, labels=["0-5", "5-10", "10-20", ">20"], right=False) \
        .astype(str).replace("nan", "NO_ROUTE_ANCHOR")
    ed = []
    for (ver, typ, bn), g in eb.groupby(["version", "type", "nn_bin"]):
        for m in meths:
            if m == "APP" and ver != "TOPOLOGY":
                continue
            ed.append(dict(version=ver, type=typ, nn_route_km_bin=bn, method=m,
                           **metrics(g.observed, g[f"pred_{m}"], len(g))))
    pd.DataFrame(ed).to_csv(OUT / "error_by_distance.csv", index=False, lineterminator="\n", float_format="%.4f")
    pd.DataFrame([dict(route=r, station=s, chainage_km=x) for r, p in pos.items() for s, x in sorted(p.items())]) \
        .to_csv(OUT / "route_positions.csv", index=False, lineterminator="\n", float_format="%.4f")
    import scipy
    manifest = dict(protocol_sha256=hashlib.sha256(blob).hexdigest(), started_at_local=started,
                    finished_at_local=datetime.now(b0.TZ).isoformat(),
                    git_head=subprocess.run(["git", "rev-parse", "HEAD"], cwd=WORKTREE, capture_output=True,
                                            text=True).stdout.strip(),
                    inputs={k: v["sha256"] for k, v in proto["inputs"].items()},
                    python=platform.python_version(), numpy=np.__version__, pandas=pd.__version__,
                    scipy=scipy.__version__,
                    n_cases={f"{a}|{b}": int(n) for (a, b), n in cdf.groupby(["version", "type"]).size().items()})
    (OUT / "run_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest["n_cases"]))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
