"""Add astronomical tide (FES2022b) to the My Tho frozen-EC model.

Tide is deterministic, so target-month tide is legitimately computable at issue
time. Two sampling assumptions are compared:
  * DAY15: tide on the 15th of the target month (428/463 samples were taken on
    day 15; a fixed schedule is knowable in advance) - deployable.
  * SAMPLEDAY: tide on the recorded sample date (time of day unknown; all
    timestamps are 00:00) - upper bound if the sampling date is known.
Features per month: daily range, daily max/mean on the sample day, spring-neap
phase (sample-day range / max daily range in the month), monthly mean range,
monthly max high water, plus interactions with low-flow deficit.
Same frozen protocol and RF as the serving model. Writes only to
outputs/frozen_ec_tide_20261125/. FES2022b is a retrospective atlas.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pyfes
from sklearn.ensemble import RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.pipeline import make_pipeline

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.domain.multivariate_ec import FEATURES  # noqa: E402
from scripts.evaluate_frozen_ec_gap import EXPERIMENTS, freeze_training  # noqa: E402
from scripts.experiment_fes_ec import ATLAS, CONFIG  # noqa: E402
from scripts.experiment_frozen_ec_tuning_20261125 import HYDRO, INNER, TARGET, add_features, score  # noqa: E402
from tools.feature_building import data_matrix  # noqa: E402

OUTPUT = ROOT / "outputs/frozen_ec_tide_20261125"
CACHE = OUTPUT / "fes_hourly_mytho_1985_2023.csv.gz"
POINT = (106.78333333333333, 10.05)
EC_RAW = ROOT / "data/raw/ec/mrc/Conductivity.Water Quality@VN_019805_[My Tho].csv"
WH = FEATURES + HYDRO


def hourly_tide():
    if CACHE.exists():
        return pd.read_csv(CACHE, parse_dates=["time"])
    os.environ["FES_DATA"] = str(ATLAS.resolve())
    config = pyfes.config.load(CONFIG, bbox=(POINT[0] - .2, POINT[1] - .2, POINT[0] + .2, POINT[1] + .2))
    parts = []
    for year in range(1985, 2024):
        local = pd.date_range(f"{year}-01-01", f"{year + 1}-01-01", freq="h", inclusive="left",
                              tz="Asia/Ho_Chi_Minh")
        utc = local.tz_convert("UTC").tz_localize(None).to_numpy(dtype="datetime64[s]")
        tide, lp, flags = pyfes.evaluate_tide(config.models["tide"], utc, np.full(len(utc), POINT[0]),
                                              np.full(len(utc), POINT[1]), settings=config.settings)
        if not (np.isfinite(tide).all() and np.all(flags == 4)):
            raise ValueError(f"Incomplete FES {year}")
        parts.append(pd.DataFrame({"time": local.tz_localize(None), "tide_cm": tide + lp}))
        print("FES", year, flush=True)
    out = pd.concat(parts, ignore_index=True)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    out.to_csv(CACHE, index=False)
    return out


def tide_features(hourly):
    h = hourly.copy()
    h["date"] = h.time.dt.normalize()
    daily = h.groupby("date").tide_cm.agg(d_max="max", d_min="min", d_mean="mean")
    daily["d_range"] = daily.d_max - daily.d_min
    daily["month_start"] = daily.index.to_period("M").to_timestamp()
    monthly = daily.groupby("month_start").agg(m_range_mean=("d_range", "mean"), m_range_max=("d_range", "max"),
                                               m_hw_max=("d_max", "max"), m_mean_level=("d_mean", "mean"))
    raw = pd.read_csv(EC_RAW)
    sample_day = pd.to_datetime(raw["Timestamp (UTC+07:00)"].str[:10])
    sd = pd.DataFrame({"month_start": sample_day.dt.to_period("M").dt.to_timestamp(), "sample_date": sample_day})
    sd = sd.drop_duplicates("month_start")
    rows = []
    for m in monthly.index:
        rec = {"month_start": m}
        actual = sd.loc[sd.month_start == m, "sample_date"]
        for tag, day in (("d15", m + pd.Timedelta(days=14)),
                         ("sd", actual.iloc[0] if len(actual) else m + pd.Timedelta(days=14))):
            d = daily.loc[day]
            rec[f"{tag}_range"] = d.d_range
            rec[f"{tag}_hw"] = d.d_max
            rec[f"{tag}_mean"] = d.d_mean
            rec[f"{tag}_spring_phase"] = d.d_range / monthly.loc[m, "m_range_max"]
            win = daily.loc[day - pd.Timedelta(days=3): day]
            rec[f"{tag}_hw_max_3d"] = win.d_max.max()
        rows.append(rec)
    feat = pd.DataFrame(rows).merge(monthly.reset_index(), on="month_start")
    return feat


MONTHLY = ["m_range_mean", "m_hw_max", "m_mean_level"]


def tide_set(tag):
    return [f"{tag}_range", f"{tag}_hw", f"{tag}_mean", f"{tag}_spring_phase", f"{tag}_hw_max_3d"]


def run():
    frame = add_features(data_matrix(5)).merge(tide_features(hourly_tide()), on="month_start",
                                                how="left", validate="one_to_one")
    for tag in ("d15", "sd"):
        frame[f"{tag}_hw_x_deficit"] = frame[f"{tag}_hw"] * (-frame.log_q_ratio_t2).clip(lower=0)
        frame[f"{tag}_hw_x_invq"] = frame[f"{tag}_hw"] * 1e4 / frame.kratie_q3_t2
    cands = {
        "WH (serving)": WH,
        "WH+tide_monthly": WH + MONTHLY,
        "WH+tide_day15": WH + tide_set("d15"),
        "WH+tide_day15+inter": WH + tide_set("d15") + ["d15_hw_x_deficit", "d15_hw_x_invq"],
        "WH+tide_day15+monthly": WH + tide_set("d15") + MONTHLY,
        "WH+tide_sampleday": WH + tide_set("sd"),
        "WH+tide_sampleday+inter": WH + tide_set("sd") + ["sd_hw_x_deficit", "sd_hw_x_invq"],
    }
    parts = []
    for wname, (start, end) in {**INNER, **EXPERIMENTS}.items():
        known = freeze_training(frame, start, 5).dropna(subset=["kratie_q_t2", "kratie_q3_t2"])
        future = frame[frame.month_start.between(start, end)].copy()
        assert known.month_start.max() < future.month_start.min()
        r = pd.DataFrame({"window": wname, "kind": "inner" if wname in INNER else "reported",
                          "target_month": future.month_start.to_numpy(), "actual": future[TARGET].to_numpy(),
                          "Persistence": float(known[TARGET].iloc[-1])})
        for name, cols in cands.items():
            if future[cols].isna().any().any():
                raise ValueError(f"Missing {name} inputs in {wname}")
            m = make_pipeline(SimpleImputer(strategy="median"), RandomForestRegressor(
                n_estimators=300, max_depth=8, min_samples_leaf=3, random_state=42, n_jobs=-1))
            r[name] = m.fit(known[cols], known[TARGET]).predict(future[cols])
        parts.append(r)
        print(wname, flush=True)
    pred = pd.concat(parts, ignore_index=True)
    models = list(cands) + ["Persistence"]
    met = pd.DataFrame([dict(window=w, kind=g.kind.iloc[0], model=m, **score(g.actual.to_numpy(), g[m].to_numpy()))
                        for w, g in pred.groupby("window") for m in models])
    pred.to_csv(OUTPUT / "predictions.csv", index=False)
    met.to_csv(OUTPUT / "metrics.csv", index=False)
    # Correlation check on all data: does tide explain EC beyond flow?
    corr = frame[["conductivity_mS_per_m"] + tide_set("d15") + tide_set("sd") + MONTHLY].corr(method="spearman")
    corr.iloc[:, :1].to_csv(OUTPUT / "spearman_ec_vs_tide.csv")
    return pred, met, corr


if __name__ == "__main__":
    pred, met, corr = run()
    pd.set_option("display.width", 220)
    t = met.pivot_table(index="model", columns="window", values=["mae", "rmse"]).round(2)
    print(t.to_string())
    print(met.groupby(["model", "kind"])[["missed_high_100", "false_alerts_100"]].sum().unstack().to_string())
    print(corr.iloc[:, :1].round(3).to_string())
    p = pred[pred.window == "gap_2019_2021"]
    print(p[p.target_month.astype(str).str[:7].isin(["2020-02", "2020-03", "2020-04", "2020-05"])].round(1).to_string(index=False))
