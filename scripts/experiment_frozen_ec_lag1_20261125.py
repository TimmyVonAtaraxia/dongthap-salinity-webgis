"""Does using month t-1 inputs instead of t-2 reduce My Tho frozen-EC error?

Same frozen EC training set as the serving protocol (EC through the same month),
same RF (300 trees, depth 8, leaf 3, seed 42). Only the weather/hydrology lag
changes. Using t-1 means the forecast is issued after month t-1 is complete
(about day 5-6 of the target month), so lead time shrinks from ~1 month to ~0.
Writes only to outputs/frozen_ec_lag1_20261125/.
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.impute import SimpleImputer
from sklearn.pipeline import make_pipeline

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.domain.multivariate_ec import FEATURES  # noqa: E402
from backend.repositories.multivariate_inputs import get_monthly_weather  # noqa: E402
from scripts.evaluate_frozen_ec_gap import EXPERIMENTS, freeze_training  # noqa: E402
from scripts.experiment_frozen_ec_tuning_20261125 import INNER, TARGET, score  # noqa: E402
from tools.feature_building import data_matrix, monthly_kratie_flow, monthly_stage  # noqa: E402

OUTPUT = ROOT / "outputs/frozen_ec_lag1_20261125"
W = ["rainfall_mm", "temperature_degC", "wind_source_units"]
H = ["kratie_q_t2", "kratie_q3_t2", "kratie_q_ratio_t2", "tc_stage_t2", "tc_stage3_t2"]
CAL = ["month_sin", "month_cos"]


def lag1_inputs():
    weather = pd.DataFrame(get_monthly_weather("MYTHO", require_verified_wind=True))
    weather["src"] = pd.to_datetime(weather.input_month)
    weather = weather[["src"] + W]
    hydro = monthly_kratie_flow().merge(monthly_stage("019803", "tc"), on="weather_month")
    hydro = hydro.rename(columns={"weather_month": "src"})
    lag1 = weather.merge(hydro, on="src", how="outer")
    lag1["month_start"] = lag1.src + pd.DateOffset(months=1)
    return lag1.drop(columns="src").rename(columns={c: c.replace("_t2", "_t1") for c in H} |
                                           {c: c + "_t1" for c in W})


W1 = [c + "_t1" for c in W]
H1 = [c.replace("_t2", "_t1") for c in H]
CANDIDATES = {
    "t2_WH (serving)": W + CAL + H,
    "t1_WH": W1 + CAL + H1,
    "t1_hydro_t2_weather": W + CAL + H1,
    "t1+t2_WH": W + W1 + CAL + H + H1,
}


def run():
    frame = data_matrix(5).merge(lag1_inputs(), on="month_start", how="left", validate="one_to_one")
    parts = []
    for wname, (start, end) in {**INNER, **EXPERIMENTS}.items():
        known = freeze_training(frame, start, 5).dropna(subset=["kratie_q_t2", "kratie_q_t1"])
        future = frame[frame.month_start.between(start, end)].copy()
        assert known.month_start.max() < future.month_start.min()
        r = pd.DataFrame({"window": wname, "kind": "inner" if wname in INNER else "reported",
                          "target_month": future.month_start.to_numpy(), "actual": future[TARGET].to_numpy(),
                          "Persistence": float(known[TARGET].iloc[-1])})
        for name, cols in CANDIDATES.items():
            if future[cols].isna().any().any():
                raise ValueError(f"Missing inputs for {name} in {wname}")
            m = make_pipeline(SimpleImputer(strategy="median"), RandomForestRegressor(
                n_estimators=300, max_depth=8, min_samples_leaf=3, random_state=42, n_jobs=-1))
            r[name] = m.fit(known[cols], known[TARGET]).predict(future[cols])
        parts.append(r)
    pred = pd.concat(parts, ignore_index=True)
    models = list(CANDIDATES) + ["Persistence"]
    met = pd.DataFrame([dict(window=w, kind=g.kind.iloc[0], model=m, **score(g.actual.to_numpy(), g[m].to_numpy()),
                             actual_peak=float(g.actual.max()), predicted_peak=float(g[m].max()))
                        for w, g in pred.groupby("window") for m in models])
    OUTPUT.mkdir(parents=True, exist_ok=True)
    pred.to_csv(OUTPUT / "predictions.csv", index=False)
    met.to_csv(OUTPUT / "metrics.csv", index=False)
    return pred, met


if __name__ == "__main__":
    pred, met = run()
    pd.set_option("display.width", 220)
    print(met[["window", "model", "mae", "rmse", "bias", "false_alerts_100", "missed_high_100",
               "predicted_peak"]].round(2).to_string(index=False))
    p = pred[pred.window == "gap_2019_2021"]
    print(p[p.target_month.astype(str).str[:7].isin(["2020-02", "2020-03", "2020-04", "2020-05"])]
          [["target_month", "actual"] + list(CANDIDATES)].round(1).to_string(index=False))
