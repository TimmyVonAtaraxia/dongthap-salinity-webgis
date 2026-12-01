"""Task 8: numbers for the EC conversion review (read-only)."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

if __package__ in (None, ""):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.audit import common, label_inventory

FACTOR = 0.0064


def main() -> dict:
    common.utf8_stdout()
    out = {}
    sens = pd.read_csv(common.SOURCE / "data/derived/ec_unified_20261129/sensitivity_pss78.csv")
    sens["pss78_over_linear"] = sens.pss78_ec25_mS_m / sens.linear_ec_mS_m
    out["pss78_over_linear_by_level"] = sens.groupby("reference_salinity_g_L").pss78_over_linear.agg(["min", "max"]).round(4).to_dict("index")
    out["pss78_threshold_shift_mS_m"] = sens.groupby("reference_salinity_g_L").apply(
        lambda p: float((p.pss78_ec25_mS_m - p.linear_ec_mS_m).iloc[0]), include_groups=False).round(2).to_dict()
    factor = pd.read_csv(common.SOURCE / "outputs/data_quality/salinity_ec_factor_check_20261129/pairs.csv")
    out["factor_check_pairs"] = len(factor)
    out["factor_check_ratio_to_plan"] = factor.ratio_to_plan_factor.round(3).tolist()
    # Ranking invariance: persistence vs climatology-free example on usable pairs.
    pairs = pd.read_csv(common.OUT / "usable_pairs.csv")
    rm = pairs[(pairs.station == "RACH_MUONG") & (pairs.h == 1)]
    mae_ms = float((rm.ec_last_published - rm.actual).abs().mean())
    mae_gl = float((rm.ec_last_published * FACTOR - rm.actual * FACTOR).abs().mean())
    out["rach_muong_h1_persistence_mae_mS_m"] = round(mae_ms, 3)
    out["rach_muong_h1_persistence_mae_g_L"] = round(mae_gl, 5)
    out["ratio_g_L_over_mS_m"] = round(mae_gl / mae_ms, 6)
    ec = common.load_ec()
    ec["converted"] = ec.source_id.map(label_inventory.converted)
    mix = ec.groupby("station").converted.agg(["any", "all", "size"])
    both = mix[mix["any"] & ~mix["all"]]
    out["stations_with_both_mrc_and_converted"] = {
        s: ec[ec.station.eq(s)].groupby(["source_id", "aggregation"]).size().to_dict() for s in both.index}
    out["stations_with_both_mrc_and_converted"] = {k: {f"{a}|{b}": int(v) for (a, b), v in d.items()}
                                                   for k, d in out["stations_with_both_mrc_and_converted"].items()}
    text = json.dumps(out, indent=2, ensure_ascii=False, default=float)
    (common.OUT / "ec_conversion_summary.json").write_text(text + "\n", encoding="utf-8")
    print(text)
    return out


if __name__ == "__main__":
    main()
