"""Audit the fixed estuary boundary against deduplicated 2016 SIWRR maxima."""
from __future__ import annotations

import json
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.services.spatial_simulation import _anchors
from scripts.evaluation.compare_estuary_boundaries_20261129 import downstream_profile
from scripts.training.calibrate_estuary_boundary_v2_20261129 import score

OBSERVED = ROOT / "data/raw/observations/bulletins_2016_2020_20261129/observed_salinity.csv"
MONTHLY = ROOT / "data/research/mrc_ec_monthly_samples.csv"
STATIONS = ROOT / "data/metadata/station_master_v2.csv"
CONFIG = ROOT / "data/models/estuary_boundary_v2.json"
OUT = ROOT / "outputs/spatial/boundary_v2_2016_check_20261130"
METHODS = ("current", "son_doc", "v2_linear", "v2_log")


def build_pairs() -> tuple[pd.DataFrame, pd.DataFrame]:
    observed = pd.read_csv(OBSERVED)
    observed = observed[observed.observation_time.str.startswith("2016-")
                        & observed.aggregation_type.eq("period_max")].copy()
    observed = observed.drop_duplicates(["station_id", "observation_time", "value"])
    observed = observed.rename(columns={"station_id": "station", "observation_time": "observation_date"})
    observed["month_start"] = observed.observation_date.str[:7] + "-01"
    observed["target_ec_mS_m"] = pd.to_numeric(observed.value) / 0.0064
    separate = observed[observed.station.eq("BINH_DAI")].copy().sort_values("observation_date")
    master = pd.read_csv(STATIONS)
    chainage = (master[master.axis_class.eq("CUA_TIEU_AXIS") & master.chainage_km.notna()]
                .drop_duplicates("canonical_station").set_index("canonical_station").chainage_km)
    observed = observed[observed.station.isin(chainage.index)].copy()
    observed["chainage_km"] = observed.station.map(chainage).astype(float)
    monthly = pd.read_csv(MONTHLY).pivot(index="month_start", columns="station",
                                          values="conductivity_mS_per_m")
    anchors = monthly[["MYTHO", "TANCHAU", "MYTHUAN"]].reset_index()
    pairs = observed.merge(anchors, on="month_start", how="inner", validate="many_to_one")
    pairs = pairs.dropna(subset=["MYTHO", "TANCHAU", "MYTHUAN"])
    return pairs.sort_values(["station", "observation_date"]).reset_index(drop=True), separate


def evaluate(pairs: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    config = json.loads(CONFIG.read_text(encoding="utf-8"))
    factors = {"current": (6.0, 1.5), "son_doc": (16.0, 11.0),
               "v2_linear": (config["dry_factor"], config["wet_factor"]),
               "v2_log": (config["dry_factor"], config["wet_factor"])}
    predictions = pairs.copy()
    for method, (dry, wet) in factors.items():
        model = {**config, "dry_factor": dry, "wet_factor": wet}
        values, capped = [], []
        for row in pairs.itertuples(index=False):
            month = {"year_month": row.month_start[:7], "tan_chau_ec_mS_m": row.TANCHAU,
                     "my_tho_ec_mS_m": row.MYTHO, "my_thuan_ec_mS_m": row.MYTHUAN}
            anchor_values, _, _ = _anchors(month, model)
            values.append(downstream_profile(row.chainage_km, anchor_values, method == "v2_log"))
            capped.append(abs(anchor_values[-1][1] - config["cap_ec_mS_m"]) < 1e-9)
        predictions[method] = values
        predictions[f"{method}_cap_hit"] = capped
    metrics = []
    for station, part in predictions.groupby("station", sort=True):
        for method in METHODS:
            stats = score(part.target_ec_mS_m.to_numpy(), part[method].to_numpy())
            metrics.append({"station": station, "method": method, "n": len(part),
                            "cap_hits": int(part[f"{method}_cap_hit"].sum()),
                            "mae_mS_m": stats["mae"], "bias_mS_m": stats["bias"]})
    return predictions, pd.DataFrame(metrics)


def main() -> None:
    pairs, separate = build_pairs()
    predictions, metrics = evaluate(pairs)
    OUT.mkdir(parents=True, exist_ok=True)
    predictions.to_csv(OUT / "pairs.csv", index=False, lineterminator="\n")
    metrics.to_csv(OUT / "metrics.csv", index=False, lineterminator="\n")
    separate.to_csv(OUT / "binh_dai_indicator.csv", index=False, lineterminator="\n")
    lines = ["# Kiểm biên V2 ngoài mẫu: mùa hạn cực đoan 2016", "",
             "Cùng bốn cặp trạm–ngày đã khử trùng từ SIWRR trên trục cửa Tiểu, ghép với neo EC tháng "
             "Mỹ Tho, Tân Châu và Mỹ Thuận năm 2016. Nhãn là **max kỳ** trong bản tin, còn neo là "
             "**mẫu EC tháng**; sai số không chỉ phản ánh phép nội suy. Năm 2016 nằm ngoài sáu cặp fit "
             "ODM 2021–2022, vốn không có cặp mùa mưa. Không dùng đây làm kiểm định đồng thời hay thay đổi WebGIS.", "",
             "`cap_hits` đếm số cặp mà **biên cửa sông tại km 175** chạm trần 5.468,75 mS/m, "
             "không phải giá trị tại trạm. `bias = predicted - observed`. Đơn vị MAE và bias là mS/m.", "",
             "| Trạm | Phương án | n | MAE | Bias | Chạm trần |",
             "| --- | --- | ---: | ---: | ---: | ---: |"]
    for row in metrics.itertuples(index=False):
        lines.append(f"| {row.station} | {row.method} | {row.n} | {row.mae_mS_m:.2f} | "
                     f"{row.bias_mS_m:.2f} | {row.cap_hits} |")
    lines += ["", "Bình Đại thuộc **cửa Đại** và không có chainage trên trục cửa Tiểu: "
              f"{len(separate)} cực đại khác nhau được giữ riêng trong `binh_dai_indicator.csv`, "
              "không gộp vào bảng điểm trên. Xuân Hòa và Hòa Định hiện được station master đánh dấu "
              "`OTHER_BRANCH`, không có chainage; cần khảo sát tuyến trước khi chấm."]
    (OUT / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(metrics.to_string(index=False))


if __name__ == "__main__":
    main()
