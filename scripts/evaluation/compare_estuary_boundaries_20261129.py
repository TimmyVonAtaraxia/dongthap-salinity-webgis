"""Compare four boundary profiles on the fixed WebGIS-from-2024 cohort."""

import json
import math
from pathlib import Path
import sys

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from backend.domain.river_interpolation import MY_THUAN_KM, interpolate_anchors
from scripts.processing.build_ec_unified_20261129 import sha
from scripts.training.calibrate_estuary_boundary_v2_20261129 import score

COHORT = ROOT / "outputs/spatial/estuary_boundary_calibration_v2_20261129/fixed_v2_webgis_pairs.csv"
OLD_METRICS = COHORT.with_name("fixed_v2_webgis_metrics.csv")
CONFIG = ROOT / "data/models/estuary_boundary_v2.json"
OUTPUT = ROOT / "outputs/spatial/estuary_boundary_comparison_20261129"
METHODS = ("current", "son_doc", "v2_linear", "v2_log")


def downstream_profile(chainage, anchors, logarithmic=False):
    linear = interpolate_anchors(chainage, anchors)
    if not logarithmic or chainage <= 125:
        return linear
    left, right = anchors[-2][1], anchors[-1][1]
    if left == 0 or right == 0:
        return linear
    weight = max(0, min(1, (chainage - 125) / 50))
    return math.exp((1 - weight) * math.log(left) + weight * math.log(right))


def compare(cohort, config):
    result = cohort.copy()
    factors = {"current": (6., 1.5), "son_doc": (16., 11.),
               "v2_linear": (config["dry_factor"], config["wet_factor"]),
               "v2_log": (config["dry_factor"], config["wet_factor"])}
    for method, (dry, wet) in factors.items():
        predictions = []
        for row in cohort.itertuples(index=False):
            factor = dry if int(row.month_start[5:7]) in config["dry_months"] else wet
            boundary = min(config["cap_ec_mS_m"], row.MYTHO * factor
                           + config["upstream_gradient_factor"] * max(0, row.MYTHO - row.TANCHAU))
            anchors = [(0., row.TANCHAU)]
            if pd.notna(row.MYTHUAN):
                anchors.append((MY_THUAN_KM, row.MYTHUAN))
            anchors.extend([(125., row.MYTHO), (175., boundary)])
            predictions.append(downstream_profile(row.chainage_km, anchors, method == "v2_log"))
        result[method] = predictions
    if not np.allclose(result.v2_linear, result.predicted_v2, rtol=1e-12, atol=1e-9):
        raise ValueError("V2 linear predictions differ from the handed-over cohort")
    return result


def main():
    cohort = pd.read_csv(COHORT)
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    if cohort.duplicated(["station", "month_start"]).any():
        raise ValueError("Duplicate station/month in frozen WebGIS cohort")
    predictions = compare(cohort, config)
    stations = pd.read_csv(OLD_METRICS)
    records = []
    for row in stations.itertuples(index=False):
        part = predictions[predictions.station.eq(row.station)]
        for method in METHODS:
            metrics = score(part.target_ec.to_numpy(), part[method].to_numpy()) if len(part) else {}
            records.append({"station": row.station, "method": method, "chainage_km": row.chainage_km,
                            "n": len(part), "n_wet": int((~pd.to_datetime(part.month_start).dt.month.isin(config["dry_months"])).sum()),
                            **metrics})
    metrics = pd.DataFrame(records)
    OUTPUT.mkdir(parents=True, exist_ok=True)
    predictions.to_csv(OUTPUT / "predictions.csv", index=False, lineterminator="\n")
    metrics.to_csv(OUTPUT / "metrics.csv", index=False, lineterminator="\n")
    manifest = {"cohort": COHORT.relative_to(ROOT).as_posix(), "cohort_sha256": sha(COHORT),
                "config_sha256": sha(CONFIG), "methods": {key: {"dry_factor": dry, "wet_factor": wet}
                for key, dry, wet in (("current", 6, 1.5), ("son_doc", 16, 11),
                                      ("v2_linear", config["dry_factor"], config["wet_factor"]),
                                      ("v2_log", config["dry_factor"], config["wet_factor"]))},
                "log_interpolation": "exp((1-w)*ln(EC125)+w*ln(EC175)), w=(km-125)/50; linear upstream of km125; linear fallback for zero endpoints",
                "zero_endpoint_pairs": int((predictions.MYTHO.eq(0) | predictions.estuary_v2.eq(0)).sum()),
                "status": "COMPARISON_PENDING_USER_CHOICE", "n_pairs": len(predictions),
                "notes": "Monthly reported maxima, same station-month rows for all four methods, including seasonal extrapolation. No refitting."}
    (OUTPUT / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = ["# So sánh biên cửa sông trên các tháng WebGIS từ 2024", "",
             "Cùng từng cặp trạm–tháng trong bảng bàn giao c51f231. Current dùng hệ số 6/1,5, Sơn Đốc dùng 16/11. "
             "V2 dùng hệ số 83,51037157622739/1,5 và cùng mức chặn 5.468,75 mS/m. "
             "V2 log nội suy log(EC) tuyến tính từ km 125 đến 175. Khi đầu mút bằng 0 dùng tuyến tính, "
             "có 0 cặp như vậy trong bảng này. Phần thượng lưu giữ phép nội suy tuyến tính.", "",
             "Hệ số v2 fit trên 6 cặp tháng max kỳ ODM tại Vàm Kênh, 0 cặp mùa mưa. "
             "Các neo tháng từ 2024 là đầu vào hồi cứu của WebGIS. Sai số ở đây gồm sai số neo và phép nội suy.", "",
             "| Trạm | n | n mùa mưa | Current MAE | Sơn Đốc MAE | V2 tuyến tính MAE | V2 log MAE |",
             "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for station, part in metrics.groupby("station", sort=True):
        values = part.set_index("method")
        errors = [f"{values.loc[key, 'mae']:.2f}".replace(".", ",") if values.loc[key, "n"] else "—" for key in METHODS]
        lines.append(f"| {station} | {part.n.iloc[0]} | {part.n_wet.iloc[0]} | {' | '.join(errors)} |")
    lines += ["", "MAE tính bằng mS/m. RMSE, bias và sai lệch log có trong `metrics.csv`. "
              "Đánh giá này chờ chủ dự án chọn phương án áp dụng."]
    (OUTPUT / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(metrics[["station", "method", "n", "mae"]].to_string(index=False))


if __name__ == "__main__":
    main()
