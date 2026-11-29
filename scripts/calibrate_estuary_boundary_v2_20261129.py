"""Compare monthly Cửa Tiểu boundary candidates on a common cohort."""

import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.build_ec_unified_20261129 import sha

OUT = ROOT / "outputs/estuary_boundary_calibration_v2_20261129"
EC = ROOT / "data/derived/ec_unified_20261129/ec_unified.csv"
MONTHLY = ROOT / "data/research/mrc_ec_monthly_samples.csv"
CONFIG = ROOT / "data/models/estuary_boundary_v2.json"
DRY_MONTHS = [12, 1, 2, 3, 4]
CAP = 5468.75
GRADIENT = 0.4


def boundary_value(mytho: float, tanchau: float, month: int, dry: float, wet: float) -> float:
    return min(CAP, mytho * (dry if month in DRY_MONTHS else wet) + GRADIENT * max(0, mytho - tanchau))


def score(actual, predicted) -> dict:
    error = predicted - actual
    # Preserve zero observations in absolute errors. Multiplicative errors
    # have no meaning when the observed reference is zero.
    valid = actual > 0
    log_error = abs(np.log(np.maximum(predicted[valid], 1e-6) / actual[valid]))
    return {
        "mae": float(np.abs(error).mean()), "rmse": float(np.sqrt((error**2).mean())),
        "bias": float(error.mean()), "median_abs_log_ratio": float(np.median(log_error)) if len(log_error) else None,
        "within_factor2": float(np.mean(log_error <= np.log(2))) if len(log_error) else None,
    }


def fitted_factors(train: pd.DataFrame) -> tuple[float, float]:
    # Same median-ratio estimator as the Sơn Đốc study, with the fixed
    # upstream-gradient term removed before estimating the seasonal ratio.
    with_positive_ec = train[train.MYTHO.gt(0)]
    fixed_gradient = GRADIENT * (with_positive_ec.MYTHO - with_positive_ec.TANCHAU).clip(lower=0)
    ratio = ((with_positive_ec.target_ec - fixed_gradient) / with_positive_ec.MYTHO).clip(lower=0)
    medians = ratio.groupby(with_positive_ec.dry).median()
    return float(medians.get(True, 6.0)), float(medians.get(False, 1.5))


def calibrate() -> tuple[dict, pd.DataFrame, pd.DataFrame]:
    monthly = pd.read_csv(MONTHLY).pivot(index="month_start", columns="station", values="conductivity_mS_per_m")
    observed = pd.read_csv(EC)
    observed = observed[observed.station.isin(["VAM_KENH", "HOA_BINH"])].assign(
        month_start=lambda f: f.observation_date.str[:7] + "-01")
    maxima = observed.loc[observed.groupby(["station", "month_start"]).ec_mS_m.idxmax()].copy()
    pairs = maxima.join(monthly[["MYTHO", "TANCHAU"]], on="month_start", how="inner").dropna(
        subset=["MYTHO", "TANCHAU"]).rename(columns={"ec_mS_m": "target_ec"})
    pairs = pairs.sort_values(["station", "month_start"]).reset_index(drop=True)
    dates = pd.to_datetime(pairs.month_start)
    pairs["month"] = dates.dt.month
    pairs["dry"] = dates.dt.month.isin(DRY_MONTHS)
    pairs["season_year"] = dates.dt.year + dates.dt.month.eq(12)
    target = pairs[pairs.station.eq("VAM_KENH")]
    if target.season_year.nunique() < 2:
        raise ValueError("Vàm Kênh needs at least two seasons for held-season comparison")
    factors = {"current": (6., 1.5), "son_doc": (16., 11.), "vam_kenh_fit": fitted_factors(target)}
    for season, part in pairs.groupby("season_year"):
        fold = {**factors, "vam_kenh_fit": fitted_factors(target[target.season_year.ne(season)])}
        for method, (dry, wet) in fold.items():
            pairs.loc[part.index, method] = [
                boundary_value(row.MYTHO, row.TANCHAU, row.month, dry, wet)
                for row in part.itertuples(index=False)
            ]
    evaluations = []
    for station, part in pairs.groupby("station"):
        for method in factors:
            evaluations.append({"station": station, "method": method, "n": len(part),
                                **score(part.target_ec.to_numpy(), part[method].to_numpy())})
    metrics = pd.DataFrame(evaluations)
    scored = metrics[metrics.station.eq("VAM_KENH") & metrics.median_abs_log_ratio.notna()]
    winner = scored.sort_values("median_abs_log_ratio", kind="stable").iloc[0].method
    dry, wet = factors[winner]
    config = {
        "version": "ESTUARY_BOUNDARY_V2_20261129", "dry_months": DRY_MONTHS,
        "dry_factor": dry, "wet_factor": wet, "upstream_gradient_factor": GRADIENT,
        "cap_ec_mS_m": CAP, "chainage_km": 175, "calibration_target": "VAM_KENH",
        "n_pairs": len(target), "selected_method": winner,
        "n_wet_pairs": int((~target.dry).sum()),
        "metrics": metrics.replace({np.nan: None}).to_dict("records"),
        "sha256_inputs": {path.relative_to(ROOT).as_posix(): sha(path) for path in (EC, MONTHLY)},
    }
    return config, pairs, metrics


def main() -> None:
    config, pairs, metrics = calibrate()
    OUT.mkdir(parents=True, exist_ok=True)
    pairs.to_csv(OUT / "pairs.csv", index=False, lineterminator="\n")
    metrics.to_csv(OUT / "metrics.csv", index=False, lineterminator="\n")
    CONFIG.write_text(json.dumps(config, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8")
    readme = [
        "# Hiệu chuẩn thử biên Cửa Tiểu theo Vàm Kênh", "",
        "Mỗi cặp ghép mẫu EC tháng Mỹ Tho và Tân Châu với giá trị cao nhất quan sát được trong bộ EC hợp nhất tại Vàm Kênh. "
        "Độ mặn theo kỳ của ODM được quy đổi thành EC và tháng có thể thiếu nhiều ngày.", "",
        f"Có {config['n_pairs']} cặp Vàm Kênh, gồm {config['n_wet_pairs']} cặp mùa mưa. "
        "Đánh giá lần lượt bỏ một mùa. Nếu tập huấn luyện không có mùa mưa, phép fit dùng hệ số cũ 1,5 cho mùa mưa.", "",
        "| Trạm | Cách tính | n | MAE | RMSE | Bias | Trung vị sai lệch log | Trong hệ số 2 (%) |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in metrics.itertuples(index=False):
        readme.append(f"| {row.station} | {row.method} | {row.n} | {row.mae:.1f} | {row.rmse:.1f} | "
                      f"{row.bias:.1f} | {row.median_abs_log_ratio:.3f} | {100 * row.within_factor2:.1f} |".replace(".", ","))
    readme += ["", f"Chọn {config['selected_method']} theo sai lệch log trung vị trên các mùa bỏ ra. "
              f"Hệ số khô {config['dry_factor']:.3f}, mưa {config['wet_factor']:.3f}.".replace(".", ","),
              "Sai số tuyệt đối tính theo mS/m. Hòa Bình dùng để đối chiếu phụ."]
    (OUT / "README.md").write_text("\n".join(readme) + "\n", encoding="utf-8")
    print(metrics.to_string(index=False))


if __name__ == "__main__":
    main()
