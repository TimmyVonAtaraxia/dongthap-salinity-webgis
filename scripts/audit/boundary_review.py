"""Task 7: recompute boundary-review numbers from the estuary boundary outputs (read-only)."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

if __package__ in (None, ""):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.audit import common

CAL = common.SOURCE / "outputs/spatial/estuary_boundary_calibration_v2_20261129"
CMP = common.SOURCE / "outputs/spatial/estuary_boundary_comparison_20261129"
CEILING = 5468.75  # 35 g/L / 0.0064


def wet(month: int) -> bool:
    return month in (6, 7, 8, 9, 10, 11)


def main() -> dict:
    common.utf8_stdout()
    pairs = pd.read_csv(CAL / "pairs.csv")
    fit = pairs[pairs.station.eq("VAM_KENH")]
    pred = pd.read_csv(CMP / "predictions.csv")
    pred["month"] = pd.to_datetime(pred.month_start).dt.month
    pred["season"] = np.where(pred.month.map(wet), "wet_06_11", "dry_12_05")
    out = {
        "fit_pairs": fit[["observation_date", "month", "dry", "season_year", "target_ec", "vam_kenh_fit"]].to_dict("records"),
        "fit_months": sorted(fit.month.unique().tolist()), "fit_n_wet": int((~fit.dry).sum()),
        "fit_ceiling_hits": int(np.isclose(fit.vam_kenh_fit, CEILING).sum()),
        "comparison_n": len(pred), "comparison_rows_by_station": pred.station.value_counts().to_dict(),
        "boundary_ceiling_hits": int(np.isclose(pred.estuary_v2, CEILING).sum()),
        "boundary_ceiling_share": float(np.isclose(pred.estuary_v2, CEILING).mean()),
        "map_input_regime": pred.map_input_regime.value_counts().to_dict(),
        "aggregation": pred.aggregation.value_counts().to_dict(),
    }
    rows = []
    for (station, season), part in pred.groupby(["station", "season"]):
        for method in ("v2_linear", "v2_log"):
            err = part[method] - part.target_ec
            rows.append({"station": station, "season": season, "method": method, "n": len(part),
                         "mae": float(err.abs().mean()), "bias": float(err.mean()),
                         "ceiling_hits_boundary": int(np.isclose(part.estuary_v2, CEILING).sum())})
    for station, part in pred.groupby("station"):
        for method in ("v2_linear", "v2_log"):
            err = part[method] - part.target_ec
            rows.append({"station": station, "season": "all", "method": method, "n": len(part),
                         "mae": float(err.abs().mean()), "bias": float(err.mean()),
                         "ceiling_hits_boundary": int(np.isclose(part.estuary_v2, CEILING).sum())})
    table = pd.DataFrame(rows)
    vk = table[(table.station == "VAM_KENH") & (table.season == "all")].set_index("method").mae
    out["vam_kenh_mae_linear_minus_log"] = float(vk["v2_linear"] - vk["v2_log"])
    vk_rows = pred[pred.station.eq("VAM_KENH")]
    out["vam_kenh_paired_abs_err_diff_median"] = float(((vk_rows.v2_linear - vk_rows.target_ec).abs()
                                                       - (vk_rows.v2_log - vk_rows.target_ec).abs()).median())
    out["vam_kenh_rows_linear_equals_log"] = int(np.isclose(vk_rows.v2_linear, vk_rows.v2_log).sum())
    table.to_csv(common.OUT / "boundary_review_metrics.csv", index=False, lineterminator="\n")
    text = json.dumps(out, indent=2, ensure_ascii=False, default=float)
    (common.OUT / "boundary_review_summary.json").write_text(text + "\n", encoding="utf-8")
    print(text)
    print(table.to_string(index=False))
    return out


if __name__ == "__main__":
    main()
