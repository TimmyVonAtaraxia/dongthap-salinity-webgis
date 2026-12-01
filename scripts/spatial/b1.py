"""Spatial benchmark B1: approved station_location_v4 anchors, legacy vs corrected daily peak labels, sensitivity.

Protocol: outputs/spatial/spatial_b1_20261201/protocol.json (committed before any prediction). Exploratory; not an independent
validation. B0 and B0-prime outputs are read, never written. Writes only outputs/spatial/spatial_b1_20261201/.
  python -I scripts/spatial/b1.py
"""
from __future__ import annotations

import hashlib
import json
import math
import platform
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pandas as pd

WORKTREE = Path(__file__).resolve().parents[2]
if str(WORKTREE) not in sys.path:
    sys.path.insert(0, str(WORKTREE))
from scripts.spatial import b0_benchmark as b0  # noqa: E402
from scripts.spatial import b0prime as bp  # noqa: E402
from scripts.spatial import grit_network as gn  # noqa: E402
from scripts.spatial import routes as rt  # noqa: E402

OUT = WORKTREE / "outputs/spatial/spatial_b1_20261201"
PROTOCOL = OUT / "protocol.json"
METHODS = bp.METHODS
THRESHOLDS = (156.25, 625.0)
EXTRA_STATION = "CAU_TRUONG_CHINH_TRI"
EXTRA_LOCATION = "LV3_CAU_TRUONG_CHINH_TRI__CAT"


# ---------------- pure functions ----------------
def metrics_b1(observed, pred, n_cases):
    o_all = pd.Series(list(observed), dtype=float).reset_index(drop=True)
    p_all = pd.Series(list(pred), dtype=float).reset_index(drop=True)
    ok = p_all.notna()
    o, p = o_all[ok], p_all[ok]
    err = p - o
    out = dict(n_cases=int(n_cases), n_pred=int(ok.sum()), coverage=float(ok.sum() / n_cases) if n_cases else None,
               mae=float(err.abs().mean()) if len(err) else None,
               rmse=float(math.sqrt((err ** 2).mean())) if len(err) else None,
               bias=float(err.mean()) if len(err) else None)
    for t in THRESHOLDS:
        k = f"{int(t)}"
        tp, fn = int(((o >= t) & (p >= t)).sum()), int(((o >= t) & (p < t)).sum())
        fp, tn = int(((o < t) & (p >= t)).sum()), int(((o < t) & (p < t)).sum())
        out.update({f"n_obs_ge_{k}": tp + fn, f"tp_{k}": tp, f"fn_{k}": fn, f"fp_{k}": fp, f"tn_{k}": tn,
                    f"recall_ge_{k}": tp / (tp + fn) if tp + fn else None,
                    f"false_alarm_rate_pofd_ge_{k}": fp / (fp + tn) if fp + tn else None,
                    f"false_alarm_ratio_ge_{k}": fp / (tp + fp) if tp + fp else None})
    return out


def classify_limited(s, anchors, pos, limit):
    cat, br = bp.classify_route(s, anchors, pos)
    if cat == "INTERIOR_ROUTE" and limit is not None:
        r, a, b = br
        if pos[r][b] - pos[r][a] > limit:
            return "INSUFFICIENT_SPATIAL_SUPPORT", None
    return cat, br


def predict_limited(method, s, anchors, vals, pos, euclid, bracket, limit):
    if limit is not None and method in ("NN_ROUTE", "IDW_ROUTE"):
        anchors = [a for a in anchors if (d := bp.route_dist(s, a, pos)) is not None and d <= limit]
    return bp.predict_route(method, s, anchors, vals, pos, euclid, bracket)


def legacy_values(ec, scope, typ):
    keep = np.zeros(len(ec), dtype=bool)
    for st, (srcs, aggs) in scope.items():
        keep |= (ec.station.eq(st) & ec.source_id.isin(srcs) & ec.aggregation.isin(aggs)).to_numpy()
    return b0.station_values(ec[keep], typ)


def corrected_values(daily, stations):
    d = daily[daily.status.eq("COMPLETE") & daily.station.isin(stations)]
    return {(r.date, r.station): (float(r.ec_max_first_published), False) for r in d.itertuples()}


def supported_length(chainages, limit):
    xs = sorted(chainages)
    return float(sum(b - a for a, b in zip(xs, xs[1:]) if limit is None or b - a <= limit))


def shift_positions(pos, station, delta):
    return {r: {s: x + (delta if s == station else 0.0) for s, x in p.items()} for r, p in pos.items()}


def physical_count(stations):
    return len(set(stations))


def block_signs(df):
    """df: route, date, diff (observed - linear). Blocks = route x ISO week; block sign = sign of the block median."""
    from scipy.stats import binomtest
    wk = df.date.map(lambda d: "%d-W%02d" % date.fromisoformat(d).isocalendar()[:2])
    med = df.assign(week=wk).groupby(["route", "week"])["diff"].median()
    below, above = int((med < 0).sum()), int((med > 0).sum())
    return dict(blocks=int(len(med)), blocks_below=below, blocks_above=above,
                block_sign_test_p=binomtest(below, below + above, 0.5).pvalue if below + above else None)


def build_cases(typ, values, stations, pos, euclid, config, limit=None):
    by_day = {}
    for (d, s), v in values.items():
        if s in stations:
            by_day.setdefault(d, {})[s] = v
    cases = []
    for d in sorted(by_day):
        day = by_day[d]
        for s in sorted(day):
            anchors = sorted(a for a in day if a != s)
            vals = {a: day[a][0] for a in anchors}
            cat, br = classify_limited(s, anchors, pos, limit)
            ref_cat, ref_br = bp.classify_route(s, anchors, pos)
            route_anchors = sorted(a for a in anchors if bp.route_dist(s, a, pos) is not None)
            c = dict(case_id=f"{typ}|{d}|{s}", config=config, type=typ, date=d, station=s, observed=day[s][0],
                     anchors=";".join(anchors), n_physical_anchors=physical_count(anchors),
                     route_anchors=";".join(route_anchors), category=cat, category_no_limit=ref_cat,
                     bracket_route=ref_br[0] if ref_br else None, bracket_a=ref_br[1] if ref_br else None,
                     bracket_b=ref_br[2] if ref_br else None,
                     bracket_span_km=(pos[ref_br[0]][ref_br[2]] - pos[ref_br[0]][ref_br[1]]) if ref_br else None,
                     spacing_limit_km=limit)
            for m in METHODS:
                c[f"pred_{m}"] = predict_limited(m, s, anchors, vals, pos, euclid, br, limit)
            cases.append(c)
    return cases


# ---------------- run ----------------
def committed_protocol() -> bytes:
    rel = PROTOCOL.relative_to(WORKTREE).as_posix()
    blob = subprocess.run(["git", "show", f"HEAD:{rel}"], cwd=WORKTREE, capture_output=True).stdout
    dirty = subprocess.run(["git", "status", "--porcelain", "--", rel], cwd=WORKTREE, capture_output=True,
                           text=True).stdout.strip()
    if not blob or dirty or blob != PROTOCOL.read_bytes().replace(b"\r\n", b"\n"):
        raise SystemExit("protocol.json must be committed and unchanged before the run")
    return blob


def table(df, keys, configs=None):
    rows = []
    for cfg, g0 in df.groupby("config"):
        if configs and cfg not in configs:
            continue
        for scope in ("COMMON_ROUTE_METHODS", "ALL_CASES"):
            g1 = g0[g0.common] if scope == "COMMON_ROUTE_METHODS" else g0
            for kv, g in g1.groupby(["type"] + keys):
                kv = kv if isinstance(kv, tuple) else (kv,)
                for m in METHODS:
                    rows.append(dict(config=cfg, scope=scope, **dict(zip(["type"] + keys, kv)), method=m,
                                     **metrics_b1(g.observed, g[f"pred_{m}"], len(g))))
    return pd.DataFrame(rows)


def frame(cases):
    df = pd.DataFrame(cases)
    df["season"] = df.date.map(b0.season)
    df["common"] = df[[f"pred_{m}" for m in METHODS]].notna().all(axis=1)
    return df


def write(df, name):
    df.to_csv(OUT / name, index=False, lineterminator="\n", float_format="%.4f")


def main():
    started = datetime.now(b0.TZ).isoformat()
    blob = committed_protocol()
    proto = json.loads(blob)
    paths = {k: Path(v["path"]) for k, v in proto["inputs"].items()}
    for k, v in proto["inputs"].items():
        if hashlib.sha256(paths[k].read_bytes()).hexdigest() != v["sha256"]:
            raise SystemExit(f"input {k} hash differs from protocol")
    ec = pd.read_csv(paths["ec_unified"])
    daily = pd.read_csv(paths["daily_peak_corrected"])
    loc = pd.read_csv(paths["station_location_v4"], dtype=str, keep_default_na=False)
    approved = loc[loc.review_state.eq("OWNER_APPROVED") & loc.research_use.eq("DAILY_ANCHOR_RESEARCH")]
    expected = proto["stations"]["expected"]
    if dict(zip(approved.canonical_station, approved.location_id)) != expected:
        raise SystemExit("approved station set differs from protocol")
    rows = {r.canonical_station: r for r in approved.itertuples()}
    rows[EXTRA_STATION] = next(loc[loc.location_id.eq(EXTRA_LOCATION)].itertuples())
    coords = {s: (float(r.lon), float(r.lat)) for s, r in rows.items()}
    unc_km = {s: float(r.uncertainty_m) / 1000.0 for s, r in rows.items()}
    scope = {s: (set(r.scope_source_ids.split(";")), set(r.scope_aggregations.split(";"))) for s, r in rows.items()}
    euclid = lambda a, b: gn.km(*coords[a], *coords[b])  # noqa: E731
    lines, _ = gn.load_grit(paths["grit_gpkg"], length_mode="attribute")
    rt.attach_widths(lines, paths["grit_gpkg"])
    routes = rt.build_routes(lines)
    braids = {rid: rt.braid_channels(lines, r) for rid, r in routes.items()}
    snaps = {s: dict(zip(("offset_km", "line", "along_km"), gn.snap(lines, *coords[s]))) for s in coords}
    if any(v["offset_km"] > proto["snap_max_km"] for v in snaps.values()):
        raise SystemExit("a station is beyond snap_max_km")
    base4 = sorted(expected)
    pos_routes = rt.positions(routes, {s: snaps[s] for s in base4})
    pos_ext = rt.positions_extended(routes, braids, snaps)
    exp = {("CUA_TIEU", "VAM_KENH"): 1.85, ("CUA_TIEU", "LONG_HAI"): 12.19, ("CUA_TIEU", "VAM_GIONG"): 24.47,
           ("CUA_TIEU", "TAN_MY_CHANH"): 42.89, ("CUA_DAI", "TAN_MY_CHANH"): 43.92}
    for (r, s), x in exp.items():
        if abs(pos_routes[r][s] - x) > 0.05 or abs(pos_ext[r][s] - x) > 0.05:
            raise SystemExit(f"position {r}/{s} differs from protocol")
    if sum(s in p for p in pos_routes.values() for s in [EXTRA_STATION]):
        raise SystemExit("CTCT unexpectedly on a shortest-path route")

    labels = {"LEGACY": lambda st: legacy_values(ec, {s: scope[s] for s in st}, "daily_max_2peaks"),
              "CORRECTED": lambda st: corrected_values(daily, st)}
    configs = {"B1_LEGACY": ("LEGACY", base4, pos_routes), "B1_CORRECTED": ("CORRECTED", base4, pos_routes),
               "B1_EXTENDED_LEGACY": ("LEGACY", base4 + [EXTRA_STATION], pos_ext),
               "B1_EXTENDED_CORRECTED": ("CORRECTED", base4 + [EXTRA_STATION], pos_ext)}
    OUT.mkdir(parents=True, exist_ok=True)
    cases, vals_cache = [], {}
    for cfg, (lab, st, pos) in configs.items():
        vals_cache[cfg] = labels[lab](set(st))
        cases += build_cases("daily_max_2peaks", vals_cache[cfg], set(st), pos, euclid, cfg)
        if lab == "LEGACY":
            v07 = legacy_values(ec, {s: scope[s] for s in st}, "at_07h")
            cases += build_cases("at_07h", v07, set(st), pos, euclid, cfg)
    df = frame(cases)
    write(df[[c for c in df.columns if not c.startswith("pred_")]], "cases.csv")
    pred = df.melt(id_vars=["case_id", "config", "type", "date", "season", "station", "observed", "category"],
                   value_vars=[f"pred_{m}" for m in METHODS], var_name="method", value_name="pred")
    pred["method"] = pred.method.str[5:]
    pred["abs_err"] = (pred.pred - pred.observed).abs()
    write(pred, "predictions.csv")
    met = pd.concat([table(df, []).assign(station="ALL", season="ALL"), table(df, ["station"]).assign(season="ALL"),
                     table(df, ["season"]).assign(station="ALL")], ignore_index=True)
    write(met, "metrics.csv")
    conf = met[(met.station == "ALL") & (met.season == "ALL")]
    conf_rows = []
    for r in conf.itertuples():
        for t in ("156", "625"):
            conf_rows.append(dict(config=r.config, scope=r.scope, type=r.type, method=r.method, threshold_mS_m=t,
                                  n_pred=r.n_pred, n_obs_ge=getattr(r, f"n_obs_ge_{t}"), tp=getattr(r, f"tp_{t}"),
                                  fn=getattr(r, f"fn_{t}"), fp=getattr(r, f"fp_{t}"), tn=getattr(r, f"tn_{t}"),
                                  recall=getattr(r, f"recall_ge_{t}"),
                                  false_alarm_rate_pofd=getattr(r, f"false_alarm_rate_pofd_ge_{t}"),
                                  false_alarm_ratio=getattr(r, f"false_alarm_ratio_ge_{t}")))
    write(pd.DataFrame(conf_rows), "confusion.csv")

    def interior(cfg, typ="daily_max_2peaks"):
        g = df[(df.config == cfg) & (df.type == typ) & (df.category == "INTERIOR_ROUTE")]
        return g.set_index(["date", "station"])

    # legacy vs corrected on the common interior cases
    lc = []
    for a, b in (("B1_LEGACY", "B1_CORRECTED"), ("B1_EXTENDED_LEGACY", "B1_EXTENDED_CORRECTED")):
        A, B = interior(a), interior(b)
        common = A.index.intersection(B.index)
        for cfg, X in ((a, A), (b, B)):
            for m in METHODS:
                lc.append(dict(pair=f"{a}~{b}", config=cfg, subset="COMMON_INTERIOR", method=m,
                               **metrics_b1(X.loc[common].observed, X.loc[common][f"pred_{m}"], len(common))))
            only = X.index.difference(common)
            lc.append(dict(pair=f"{a}~{b}", config=cfg, subset="ONLY_IN_THIS_CONFIG", method="LIN_ROUTE",
                           **metrics_b1(X.loc[only].observed, X.loc[only].pred_LIN_ROUTE, len(only))))
        diff_obs = (A.loc[common].observed - B.loc[common].observed).abs()
        lc.append(dict(pair=f"{a}~{b}", config="BOTH", subset="COMMON_OBSERVED_LABEL_CHANGED", method="",
                       n_cases=int((diff_obs > 1e-6).sum())))
    write(pd.DataFrame(lc), "legacy_vs_corrected.csv")

    # routes vs extended network
    re_ = []
    for a, b in (("B1_LEGACY", "B1_EXTENDED_LEGACY"), ("B1_CORRECTED", "B1_EXTENDED_CORRECTED")):
        A, B = interior(a), interior(b)
        common = A.index.intersection(B.index)
        added = B.index.difference(A.index)
        for cfg, X, idx, lab in ((a, A, common, "COMMON_INTERIOR"), (b, B, common, "COMMON_INTERIOR"),
                                 (b, B, added, "ADDED_INTERIOR")):
            for m in METHODS:
                re_.append(dict(pair=f"{a}~{b}", config=cfg, subset=lab, method=m,
                                **metrics_b1(X.loc[idx].observed, X.loc[idx][f"pred_{m}"], len(idx))))
        ca, cb = df[(df.config == a) & (df.type == "daily_max_2peaks")], df[(df.config == b) & (df.type == "daily_max_2peaks")]
        re_.append(dict(pair=f"{a}~{b}", config=b, subset="SUMMARY", method="",
                        n_cases=len(cb), n_cases_routes=len(ca), n_interior_routes=len(A), n_interior_extended=len(B),
                        n_added_interior=len(added),
                        added_interior_by_station=json.dumps(B.loc[added].reset_index().station.value_counts().to_dict()),
                        days_with_ctct=int(cb[cb.station.eq(EXTRA_STATION)].date.nunique()),
                        mean_physical_anchors_per_day_routes=float(ca.groupby("date").station.nunique().mean()),
                        mean_physical_anchors_per_day_extended=float(cb.groupby("date").station.nunique().mean())))
    write(pd.DataFrame(re_), "routes_vs_extended.csv")

    # sensitivity: spacing limits
    sp, spc = [], []
    for cfg in ("B1_CORRECTED", "B1_LEGACY", "B1_EXTENDED_CORRECTED"):
        lab, st, pos = configs[cfg]
        per_limit = {}
        for lim in proto["sensitivity"]["spacing_limits_km"]:
            g = frame(build_cases("daily_max_2peaks", vals_cache[cfg], set(st), pos, euclid, cfg, lim))
            per_limit[lim] = g.set_index(["date", "station"])
            for m in METHODS:
                sp.append(dict(config=cfg, spacing_limit_km=lim if lim is not None else "NONE", method=m,
                               n_insufficient=int(g.category.eq("INSUFFICIENT_SPATIAL_SUPPORT").sum()),
                               **metrics_b1(g.observed, g[f"pred_{m}"], len(g))))
        nonempty = [lim for lim, g in per_limit.items() if g.pred_LIN_ROUTE.notna().any()]
        common = None
        for lim in nonempty:
            idx = per_limit[lim].index[per_limit[lim].pred_LIN_ROUTE.notna()]
            common = idx if common is None else common.intersection(idx)
        for lim in nonempty:
            g = per_limit[lim].loc[common] if common is not None else per_limit[lim].iloc[:0]
            for m in ("LIN_ROUTE", "LOGLIN_ROUTE", "IDW_ROUTE", "NN_ROUTE"):
                spc.append(dict(config=cfg, spacing_limit_km=lim if lim is not None else "NONE", method=m,
                                limits_in_common_set=";".join("NONE" if x is None else str(x) for x in nonempty),
                                **metrics_b1(g.observed, g[f"pred_{m}"], len(g))))
    write(pd.DataFrame(sp), "sensitivity_spacing.csv")
    write(pd.DataFrame(spc), "sensitivity_spacing_common.csv")

    # sensitivity: coordinate uncertainty and dropping one station
    sc, sd = [], []
    for cfg in ("B1_CORRECTED", "B1_LEGACY"):
        lab, st, pos = configs[cfg]
        for s in base4:
            for sign in (-1, 1):
                g = frame(build_cases("daily_max_2peaks", vals_cache[cfg], set(st), shift_positions(pos, s, sign * unc_km[s]),
                                      euclid, cfg))
                for m in ("LIN_ROUTE", "LOGLIN_ROUTE"):
                    sc.append(dict(config=cfg, shifted_station=s, shift_km=sign * unc_km[s], method=m,
                                   n_interior=int(g.category.eq("INTERIOR_ROUTE").sum()),
                                   **metrics_b1(g.observed, g[f"pred_{m}"], len(g))))
        for s in ["VAM_GIONG"] + [x for x in base4 if x != "VAM_GIONG"]:
            keep = set(st) - {s}
            g = frame(build_cases("daily_max_2peaks", {k: v for k, v in vals_cache[cfg].items() if k[1] in keep}, keep,
                                  {r: {k: x for k, x in p.items() if k in keep} for r, p in pos.items()}, euclid, cfg))
            for m in METHODS:
                sd.append(dict(config=cfg, dropped_station=s, method=m,
                               n_interior=int(g.category.eq("INTERIOR_ROUTE").sum()),
                               interior_by_station=json.dumps(g[g.category.eq("INTERIOR_ROUTE")].station.value_counts().to_dict()),
                               **metrics_b1(g.observed, g[f"pred_{m}"], len(g))))
    write(pd.DataFrame(sc), "sensitivity_coordinates.csv")
    write(pd.DataFrame(sd), "sensitivity_drop_station.csv")

    # coverage: simultaneous anchors and supported river length
    ca_rows, sl_rows = [], []
    for cfg, (lab, st, pos) in configs.items():
        v = vals_cache[cfg]
        by_day = {}
        for (d, s) in v:
            by_day.setdefault(d, []).append(s)
        for d, ss in sorted(by_day.items()):
            ca_rows.append(dict(config=cfg, date=d, season=b0.season(d), n_physical=physical_count(ss),
                                stations=";".join(sorted(ss)),
                                **{f"n_on_{r}": sum(s in p for s in ss) for r, p in pos.items()}))
            for r, p in pos.items():
                xs = sorted(p[s] for s in ss if s in p)
                for lim in proto["sensitivity"]["spacing_limits_km"]:
                    sl_rows.append(dict(config=cfg, date=d, route=r, spacing_limit_km=lim if lim is not None else "NONE",
                                        n_anchors=len(xs), supported_km=supported_length(xs, lim),
                                        spacings_km=";".join(f"{b - a:.2f}" for a, b in zip(xs, xs[1:]))))
    write(pd.DataFrame(ca_rows), "coverage_anchors_by_day.csv")
    write(pd.DataFrame(sl_rows), "coverage_supported_length.csv")

    # convexity robustness
    from scipy.stats import binomtest
    cv = []
    for (cfg, typ), g in df[df.category == "INTERIOR_ROUTE"].groupby(["config", "type"]):
        g = g.assign(diff=g.observed - g.pred_LIN_ROUTE, route=g.bracket_route)
        for key, sub in [("ALL", g)] + [(f"station={k}", x) for k, x in g.groupby("station")] + \
                [(f"season={k}", x) for k, x in g.groupby("season")]:
            below, above = int((sub["diff"] < 0).sum()), int((sub["diff"] > 0).sum())
            cv.append(dict(config=cfg, type=typ, group=key, n=len(sub), below=below, above=above,
                           share_below=below / max(1, below + above),
                           case_sign_test_p=binomtest(below, below + above, 0.5).pvalue if below + above else None,
                           median_obs_minus_linear=float(sub["diff"].median()), **block_signs(sub)))
    write(pd.DataFrame(cv), "convexity_robustness.csv")

    # B0-prime correction: TOPOLOGY vs CLEAN on the intersection of predicted cases
    bpc = pd.read_csv(paths["b0prime_cases"])
    bpp = pd.read_csv(paths["b0prime_predictions"])
    lin = bpp[bpp.method == "LIN_ROUTE"].pivot_table(index="case_id", columns="version", values="pred", aggfunc="first")
    obs = bpc.drop_duplicates("case_id").set_index("case_id").observed
    ids = lin.dropna().index
    ids = [i for i in ids if not i.split("|")[2] == "HOA_DINH"]
    bi = []
    for typ in ("daily_max_2peaks", "at_07h"):
        sel = [i for i in ids if i.startswith(typ + "|")]
        for m in ("LIN_ROUTE", "LOGLIN_ROUTE", "IDW_ROUTE", "NN_ROUTE"):
            pv = bpp[bpp.method == m].pivot_table(index="case_id", columns="version", values="pred", aggfunc="first")
            for ver in ("TOPOLOGY", "CLEAN"):
                bi.append(dict(type=typ, version=ver, method=m, subset="INTERSECTION_LIN_PREDICTED_BOTH",
                               **metrics_b1(obs.loc[sel], pv.loc[sel, ver], len(sel))))
    write(pd.DataFrame(bi), "b0prime_intersection.csv")

    write(pd.DataFrame([dict(network=n, route=r, station=s, chainage_km=x) for n, P in (("ROUTES", pos_routes),
                        ("ROUTES_PLUS_BRAIDS", pos_ext)) for r, p in P.items() for s, x in sorted(p.items())]),
          "route_positions.csv")
    import scipy
    manifest = dict(protocol_sha256=hashlib.sha256(blob).hexdigest(), started_at_local=started,
                    finished_at_local=datetime.now(b0.TZ).isoformat(),
                    git_head=subprocess.run(["git", "rev-parse", "HEAD"], cwd=WORKTREE, capture_output=True,
                                            text=True).stdout.strip(),
                    inputs={k: v["sha256"] for k, v in proto["inputs"].items()},
                    python=platform.python_version(), numpy=np.__version__, pandas=pd.__version__, scipy=scipy.__version__,
                    n_cases={f"{a}|{b}": int(n) for (a, b), n in df.groupby(["config", "type"]).size().items()},
                    n_interior={f"{a}|{b}": int(n) for (a, b), n in
                                df[df.category == "INTERIOR_ROUTE"].groupby(["config", "type"]).size().items()})
    (OUT / "run_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(manifest["n_interior"]))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
