"""Compare monthly Cửa Tiểu boundary candidates on a common cohort."""

import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.processing.build_ec_unified_20261129 import sha
from backend.domain.river_interpolation import MY_THUAN_KM, interpolate_anchors

OUT = ROOT / "outputs/spatial/estuary_boundary_calibration_v2_20261129"
EC = ROOT / "data/derived/ec_unified_20261129/ec_unified.csv"
MONTHLY = ROOT / "data/research/mrc_ec_monthly_samples.csv"
CONFIG = ROOT / "data/models/estuary_boundary_v2.json"
STATIONS = ROOT / "data/metadata/station_master_v2.csv"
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
    observed = observed[observed.station.isin(["VAM_KENH", "HOA_BINH"])
                        & observed.source_id.eq("odm_salinity_20261129")
                        & observed.aggregation.eq("period_max")].assign(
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
        "calibration_source": "ODM_PERIOD_MAX",
        "n_wet_pairs": int((~target.dry).sum()),
        "metrics": metrics.replace({np.nan: None}).to_dict("records"),
        "sha256_inputs": {path.relative_to(ROOT).as_posix(): sha(path) for path in (EC, MONTHLY)},
    }
    return config, pairs, metrics


def score_fixed_boundary(config: dict, monthly=None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Score the final factors with the same piecewise profile used on the map."""
    stations = pd.read_csv(STATIONS)
    roles = stations.station_role.isin(["bulletin_station", "reported_station"])
    chainages = (stations[roles & stations.chainage_km.notna()]
                 .drop_duplicates("canonical_station").set_index("canonical_station").chainage_km.to_dict())
    # The ODM Hòa Bình estimate is for diagnostics because the GRIT
    # projection misses the 1 km threshold used for the map anchor.
    hoa_binh = stations[stations.source_station_id.eq("ODM_HOA_BINH")].iloc[0]
    chainages["HOA_BINH"] = 175 - float(hoa_binh.river_distance_to_mouth_km)
    observed = pd.read_csv(EC)
    observed = observed[observed.station.isin(chainages) & observed.source_id.str.startswith(
        ("tiengiang_", "odm_", "nchmf_", "new_data_search_"))].copy()
    observed["month_start"] = observed.observation_date.str[:7] + "-01"
    maxima = observed.loc[observed.groupby(["station", "month_start"]).ec_mS_m.idxmax()]
    if monthly is None:
        monthly = pd.read_csv(MONTHLY).pivot(index="month_start", columns="station", values="conductivity_mS_per_m")
    pairs = (maxima.join(monthly.reindex(columns=["MYTHO", "TANCHAU", "MYTHUAN"]), on="month_start")
             .dropna(subset=["MYTHO", "TANCHAU"]).rename(columns={"ec_mS_m": "target_ec"}).copy())
    pairs["chainage_km"] = pairs.station.map(chainages)
    pairs["estuary_v2"] = [
        boundary_value(row.MYTHO, row.TANCHAU, int(row.month_start[5:7]), config["dry_factor"], config["wet_factor"])
        for row in pairs.itertuples()
    ]
    values = []
    for row in pairs.itertuples():
        anchors = [(0.0, row.TANCHAU)]
        if pd.notna(row.MYTHUAN):
            anchors.append((MY_THUAN_KM, row.MYTHUAN))
        anchors.extend([(125.0, row.MYTHO), (175.0, row.estuary_v2)])
        values.append(interpolate_anchors(row.chainage_km, anchors))
    pairs["predicted_v2"] = values
    records = []
    for station, chainage in sorted(chainages.items()):
        part = pairs[pairs.station.eq(station)]
        grade = score(part.target_ec.to_numpy(), part.predicted_v2.to_numpy()) if len(part) else {}
        records.append({"station": station, "chainage_km": chainage, "n": len(part),
                        "n_wet": int((~pd.to_datetime(part.month_start).dt.month.isin(DRY_MONTHS)).sum()),
                        "source_ids": ", ".join(sorted(set(part.source_id))), **grade})
    return pairs.sort_values(["station", "month_start"]), pd.DataFrame(records)


def score_map_boundary(config):
    from backend.services.spatial_inputs import monthly_inputs

    series = pd.DataFrame([{
        "month_start": month + "-01", "MYTHO": item["my_tho_ec_mS_m"], "TANCHAU": item["tan_chau_ec_mS_m"],
        "MYTHUAN": item.get("my_thuan_ec_mS_m"), "map_input_regime": item.get("data_regime"),
    } for month, item in monthly_inputs().items() if month >= "2024-01"]).set_index("month_start")
    pairs, grades = score_fixed_boundary(config, series)
    pairs["map_input_regime"] = pairs.month_start.map(series.map_input_regime)
    pairs.to_csv(OUT / "fixed_v2_webgis_pairs.csv", index=False, lineterminator="\n")
    grades.to_csv(OUT / "fixed_v2_webgis_metrics.csv", index=False, lineterminator="\n")
    return grades


def write_map_boundary_section(grades):
    heading = "## Đối chiếu các tháng WebGIS từ 2024"
    lines = [heading, "", "Dùng đúng hệ số v2 đã chốt. Neo Tân Châu, Mỹ Thuận và Mỹ Tho lấy từ khung tháng WebGIS. "
             "Sai số gồm sai số của neo EC hồi cứu và phép nội suy đến trạm. "
             "Các cặp mùa mưa ở bảng này nằm ngoài sáu cặp dùng để fit.", "",
             "| Trạm | Số cặp | Số cặp mùa mưa | MAE (mS/m) | RMSE (mS/m) | Bias (mS/m) |",
             "| --- | ---: | ---: | ---: | ---: | ---: |"]
    for row in grades.itertuples(index=False):
        errors = [f"{getattr(row, key):.1f}".replace(".", ",") if row.n else "—" for key in ("mae", "rmse", "bias")]
        lines.append(f"| {row.station} | {row.n} | {row.n_wet} | {' | '.join(errors)} |")
    path = OUT / "README.md"
    preceding = path.read_text(encoding="utf-8").partition(heading)[0].rstrip()
    path.write_text(preceding + "\n\n" + "\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    config, pairs, metrics = calibrate()
    OUT.mkdir(parents=True, exist_ok=True)
    pairs.to_csv(OUT / "pairs.csv", index=False, lineterminator="\n")
    metrics.to_csv(OUT / "metrics.csv", index=False, lineterminator="\n")
    fixed_pairs, fixed_scores = score_fixed_boundary(config)
    fixed_pairs.to_csv(OUT / "fixed_v2_pairs.csv", index=False, lineterminator="\n")
    fixed_scores.to_csv(OUT / "fixed_v2_metrics.csv", index=False, lineterminator="\n")
    CONFIG.write_text(json.dumps(config, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8")
    readme = [
        "# Hiệu chuẩn thử biên Cửa Tiểu theo Vàm Kênh", "",
        "Hệ số được fit từ EC tháng Mỹ Tho và Tân Châu ghép với giá trị lớn nhất trong tháng của các max kỳ ODM "
        "quy đổi tại Vàm Kênh.", "",
        f"Có {config['n_pairs']} cặp Vàm Kênh và không có cặp mùa mưa. "
        "Đánh giá lần lượt bỏ một mùa. Nếu tập huấn luyện không có mùa mưa, phép fit dùng hệ số cũ 1,5 cho mùa mưa.", "",
        "| Trạm | Cách tính | n | MAE | RMSE | Bias | Trung vị sai lệch log | Trong hệ số 2 (%) |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for row in metrics.itertuples(index=False):
        readme.append(f"| {row.station} | {row.method} | {row.n} | {row.mae:.1f} | {row.rmse:.1f} | "
                      f"{row.bias:.1f} | {row.median_abs_log_ratio:.3f} | {100 * row.within_factor2:.1f} |".replace(".", ","))
    readme += ["", f"Chọn {config['selected_method']} theo sai lệch log trung vị trên các mùa bỏ ra. "
              f"Hệ số khô {config['dry_factor']:.3f}, mưa {config['wet_factor']:.3f}.".replace(".", ","),
              "Sai số tuyệt đối tính theo mS/m.", "",
              "## Đối chiếu biên v2 đã chốt tại chainage trạm", "",
              "Áp dụng hệ số khô 83,51 và hệ số mưa 1,5 vào biên km 175. Nội suy tuyến tính từng đoạn "
              "từ các neo tháng tới vị trí trạm. Hòa Bình dùng chainage 157 km từ khoảng cách ODM 18 km để đối chiếu. "
              "Giá trị đối chiếu là max của các báo cáo có trong tháng ghép được. Vàm Kênh là điểm fit và "
              "Mỹ Tho là đầu vào của mô hình biên nên kết quả ở hai trạm này không phải kiểm định độc lập.", "",
              "| Trạm | Chainage (km) | Số cặp | Số cặp mùa mưa | MAE (mS/m) | RMSE (mS/m) | Bias (mS/m) |",
              "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for row in fixed_scores.itertuples(index=False):
        errors = [f"{getattr(row, key):.1f}".replace(".", ",") if row.n else "—" for key in ("mae", "rmse", "bias")]
        distance = f"{row.chainage_km:.3f}".replace(".", ",")
        readme.append(f"| {row.station} | {distance} | {row.n} | {row.n_wet} | {' | '.join(errors)} |")
    readme += ["", "Số cặp bằng 0 cho biết không có tháng bản tin trùng mẫu EC MRC. "
               "Phiếu WebGIS cần ghi nguồn max kỳ ODM, sáu cặp fit và thiếu cặp mùa mưa khi dùng biên v2."]
    (OUT / "README.md").write_text("\n".join(readme) + "\n", encoding="utf-8")
    write_map_boundary_section(score_map_boundary(config))
    print(metrics.to_string(index=False))


if __name__ == "__main__":
    if sys.argv[1:] == ["--fixed-map-score-only"]:
        write_map_boundary_section(score_map_boundary(json.loads(CONFIG.read_text(encoding="utf-8"))))
    else:
        main()
