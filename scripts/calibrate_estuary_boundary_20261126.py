"""Calibrate the uncalibrated estuary boundary EC against Son Doc salinity (proxy).

Current rule (backend/services/spatial_simulation.py::_anchors):
    estuary = MyTho * (6.0 dry | 1.5 wet) + 0.4 * max(0, MyTho - TanChau)
Proxy target: GFZ Apel et al. 2024 Son Doc hourly salinity 1996-2016 (Ham Luong
branch near the sea), mean over days 13-17 of each month (MRC samples are mostly
day 15), converted with the same reference g/L ~= 0.0064 * EC (mS/m).
Validation: leave-one-year-out. Research only; does not change the backend.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "outputs/estuary_boundary_calibration_20261126"
SAL = ROOT / "data/external/new_data_search_20261029/gfz_apel_2024/sondoc_salinity_preserved.csv"
G_PER_L_PER_MS_M = 0.0064
DRY = {12, 1, 2, 3, 4}


def table():
    s = pd.read_csv(SAL, parse_dates=["DATETIME"])
    s = s[~s.duplicate_timestamp & s.salinity_g_l.notna()]
    s["month_start"] = s.DATETIME.dt.to_period("M").dt.to_timestamp()
    win = s[s.DATETIME.dt.day.between(13, 17)]
    g = win.groupby("month_start").salinity_g_l.agg(sal15="mean", n15="count")
    ec = pd.read_csv(ROOT / "data/research/mrc_ec_monthly_samples.csv", parse_dates=["month_start"])
    p = ec.pivot(index="month_start", columns="station", values="conductivity_mS_per_m")
    t = g[g.n15 >= 10].join(p[["MYTHO", "TANCHAU"]], how="inner").dropna()
    t = t[t.sal15 > 0]
    t["target_ec"] = t.sal15 / G_PER_L_PER_MS_M
    t["dry"] = t.index.month.isin(DRY).astype(float)
    t["year"] = t.index.year
    return t


def current(t):
    amp = np.where(t.dry == 1, 6.0, 1.5)
    return t.MYTHO * amp + 0.4 * (t.MYTHO - t.TANCHAU).clip(lower=0)


def design(t):
    return np.column_stack([np.ones(len(t)), np.log(t.MYTHO), t.dry, t.dry * np.log(t.MYTHO),
                            np.sin(2 * np.pi * t.index.month / 12), np.cos(2 * np.pi * t.index.month / 12)])


def fit_loglinear(train):
    X, y = design(train), np.log(train.target_ec)
    beta, *_ = np.linalg.lstsq(X, y, rcond=None)
    smear = np.mean(np.exp(y - X @ beta))
    return beta, smear


def fit_scale(train):
    """Keep the current proportional form; refit only the dry/wet multipliers (median ratio)."""
    r = train.target_ec / train.MYTHO
    return {d: float(r[train.dry == d].median()) for d in (0.0, 1.0)}


def score(a, p):
    e = p - a
    la, lp = np.log(a), np.log(np.clip(p, 1e-6, None))
    return dict(mae=float(np.abs(e).mean()), rmse=float(np.sqrt((e ** 2).mean())), bias=float(e.mean()),
                median_abs_log_ratio=float(np.median(np.abs(lp - la))),
                within_factor2=float(np.mean(np.abs(lp - la) <= np.log(2))),
                spearman=float(pd.Series(a).corr(pd.Series(p), method="spearman")))


def run():
    t = table()
    pred = pd.DataFrame(index=t.index)
    pred["actual"] = t.target_ec
    pred["current"] = current(t)
    pred["scaled_loyo"] = np.nan
    pred["loglinear_loyo"] = np.nan
    for y in sorted(t.year.unique()):
        tr, te = t[t.year != y], t[t.year == y]
        sc = fit_scale(tr)
        pred.loc[te.index, "scaled_loyo"] = (te.MYTHO * te.dry.map(sc)).to_numpy()
        beta, smear = fit_loglinear(tr)
        pred.loc[te.index, "loglinear_loyo"] = np.exp(design(te) @ beta) * smear
    beta, smear = fit_loglinear(t)
    sc = fit_scale(t)
    rows = []
    for name in ("current", "scaled_loyo", "loglinear_loyo"):
        for cohort, mask in (("all", np.ones(len(t), bool)), ("dry_DecApr", (t.dry == 1).to_numpy()),
                             ("wet", (t.dry == 0).to_numpy())):
            part = pred[mask]
            rows.append(dict(method=name, cohort=cohort, n=len(part),
                             **score(part.actual.to_numpy(), part[name].to_numpy())))
    met = pd.DataFrame(rows)
    OUT.mkdir(parents=True, exist_ok=True)
    pred.join(t[["sal15", "MYTHO", "TANCHAU", "dry"]]).to_csv(OUT / "predictions.csv")
    met.to_csv(OUT / "metrics.csv", index=False)
    (OUT / "fitted_parameters.json").write_text(json.dumps(dict(
        target="Son Doc salinity mean days 13-17 / 0.0064 -> EC mS/m (proxy, Ham Luong branch)",
        months=len(t), years=[int(t.year.min()), int(t.year.max())],
        scaled_multipliers=dict(wet=sc[0.0], dry=sc[1.0]),
        loglinear=dict(columns=["intercept", "log_mytho", "dry", "dry_x_log_mytho", "month_sin", "month_cos"],
                       beta=[float(b) for b in beta], smearing=float(smear)),
        current_rule=dict(dry=6.0, wet=1.5, gradient=0.4)), indent=2) + "\n", "utf-8")
    return met, sc, beta, smear, t


if __name__ == "__main__":
    met, sc, beta, smear, t = run()
    print("months", len(t), "month set", sorted(set(t.index.month)))
    print(met.round(3).to_string(index=False))
    print("refit multipliers (all data):", {k: round(v, 2) for k, v in sc.items()})
    print("loglinear beta", np.round(beta, 3), "smear", round(smear, 3))
