"""Compare ODM interval maxima and MRC samples without changing the factor."""

from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "outputs/data_quality/salinity_ec_factor_check_20261129"
EC = ROOT / "data/derived/ec_unified_20261129/ec_unified.csv"
ODM = ROOT / "data/raw/observations/odm_salinity_20261129/period_maxima.csv"


def main() -> None:
    ec = pd.read_csv(EC)
    ec = ec[ec.station.eq("MY_THO") & ec.source_id.eq("mrc_raw")]
    odm = pd.read_csv(ODM).rename_axis("odm_row").reset_index()
    odm["odm_row"] += 2
    odm = odm[odm.station_id.eq("ODM_MY_THO") & odm.value.notna()]
    paired = ec.merge(odm, how="cross")
    paired = paired[paired.observation_date.between(paired.period_start, paired.period_end)
                    & paired.ec_mS_m.gt(0)].copy()
    if len(paired) > 6:
        raise ValueError("More than six paired ODM periods, check source dates")
    paired["ratio_g_L_per_mS_m"] = paired.value / paired.ec_mS_m
    paired["ratio_to_plan_factor"] = paired.ratio_g_L_per_mS_m / 0.0064
    OUT.mkdir(parents=True, exist_ok=True)
    paired[["observation_date", "ec_mS_m", "source_file", "source_row", "period_start",
            "period_end", "odm_row", "value", "ratio_g_L_per_mS_m", "ratio_to_plan_factor"]].rename(
        columns={"value": "odm_period_max_g_L"}).to_csv(OUT / "pairs.csv", index=False, lineterminator="\n")
    lines = ["# Đối chiếu hệ số EC tại Mỹ Tho", "", f"Ghép được {len(paired)} cặp theo khoảng ngày ODM."]
    if len(paired):
        median = paired.ratio_g_L_per_mS_m.median()
        span = (paired.ratio_g_L_per_mS_m.min(), paired.ratio_g_L_per_mS_m.max())
        lines.append(f"Tỷ số trung vị {median:.5f} và khoảng {span[0]:.5f}–{span[1]:.5f} g/L trên mS/m"
                     .replace(".", ",") + ".")
        lines.append(f"Trung vị bằng {median / 0.0064:.2f} lần hệ số 0.0064 của kế hoạch".replace(".", ",") + ".")
    lines += ["", "ODM báo giá trị mặn cao nhất trong kỳ, còn MRC ghi mẫu EC của một ngày. "
              "Phép ghép chỉ so bậc độ lớn và không đủ để hiệu chuẩn hệ số."]
    (OUT / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{len(paired)} pairs")


if __name__ == "__main__":
    main()
