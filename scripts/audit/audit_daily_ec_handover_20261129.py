"""Trace the V1 stage gaps and document the V2 model selection and coverage."""

from datetime import timedelta
import json
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from backend.domain.daily_ec import (EC_FILE, HOLDOUT_FILE, VAM_GIONG_HOLDOUT_FILE, VAM_GIONG_SPLIT,
                                    STATION_SPLITS, HORIZONS, DailyFeatures, check_holdout, daily_labels)
from scripts.processing.build_ec_unified_20261129 import sha
from scripts.training.train_daily_ec_20261129 import aligned_records

OUTPUT = ROOT / "outputs/daily_research/daily_ec_v2_20261129"
RAW = ROOT / "data/external/mrc_vamkenh_wl_2024_2026_20261129/telemetry_2026.json"


def main():
    ec = pd.read_csv(EC_FILE)
    labels = daily_labels(ec)
    check_holdout(labels)
    check_holdout(labels, VAM_GIONG_HOLDOUT_FILE, VAM_GIONG_SPLIT)
    study = DailyFeatures(ec)
    raw = json.loads(RAW.read_text(encoding="utf-8"))
    times = pd.to_datetime(pd.Series([p["Timestamp"] for p in raw["Points"]]), format="mixed", utc=True).dt.tz_convert("Asia/Ho_Chi_Minh")
    days = times.dt.strftime("%Y-%m-%d")
    missing_rows, summaries = [], []
    for station, split in {**STATION_SPLITS, **VAM_GIONG_SPLIT}.items():
        manifest = json.loads((ROOT / f"runs/daily_ec/{station.lower()}/20261129T_DAILY_V1/manifest.json").read_text(encoding="utf-8"))
        for h in HORIZONS:
            rows = aligned_records(station, h, labels[labels.station.eq(station)], study)
            held = rows[rows.target_date.between(*split.evaluation)]
            absent = held[held.vamkenh_wl_t1.isna()]
            assert len(absent) == manifest["coverage"][str(h)]["evaluation_missing_by_feature"]["vamkenh_wl_t1"]
            summaries.append({"station": station, "h": h, "missing_source_days": len(absent),
                              "excluded_by_all_features": len(held) - len(held.dropna(subset=study.features)),
                              "also_missing_ec": int(absent.ec_t.isna().sum())})
            for row in absent.itertuples(index=False):
                source_day = (pd.Timestamp(row.issue_date) - timedelta(days=1)).strftime("%Y-%m-%d")
                n = int(days.eq(source_day).sum())
                assert n == 0
                missing_rows.append({"station": station, "h": h, "issue_date": row.issue_date,
                                     "target_date": row.target_date, "source_day_t_minus_1": source_day,
                                     "raw_source_points": n, "reason": "No timestamp on this local day in saved MRC response"})
    missing = pd.DataFrame(missing_rows)
    missing.to_csv(OUTPUT / "vamkenh_missing_v1.csv", index=False, lineterminator="\n")
    dates = sorted(missing.source_day_t_minus_1.unique())
    gaps = []
    for day in dates:
        previous = times[times.dt.strftime("%Y-%m-%d") < day]
        following = times[times.dt.strftime("%Y-%m-%d") > day]
        gaps.append({"missing_date_local": day, "previous_source_timestamp": str(previous.max()),
                     "next_source_timestamp": str(following.min())})
    pd.DataFrame(gaps).to_csv(OUTPUT / "vamkenh_source_gaps.csv", index=False, lineterminator="\n")
    coverage = pd.read_csv(OUTPUT / "coverage.csv")
    metrics = pd.read_csv(OUTPUT / "metrics.csv")
    lines = ["# Daily V2 và rà soát bàn giao c51f231", "",
             "V2 dùng EC của ngày quan trắc mới nhất đã được công bố đến cuối ngày phát hành và tuổi của số đo tính theo ngày quan trắc. "
             "Trong cùng ngày quan trắc lấy max của các đỉnh đã công bố. Không giới hạn tuổi số đo. "
             "Các biến còn lại và chia tập giữ như V1. Hai tệp holdout được kiểm SHA-256 trước lần chạy V2.", "",
             "V2 là `exploratory_after_holdout`. Việc chọn mô hình dùng holdout đã xem, nên trạng thái cổng là "
             "`NOT_APPLICABLE` ở cả ba trạm. Thời điểm công bố của đặc trưng thủy văn, khí tượng, "
             "mặn biển lưu trữ và múi giờ đăng bản tin chưa xác minh, nên kết quả mang tính hồi cứu.", "",
             "## Số hàng đủ đặc trưng và mô hình phục vụ", "",
             "| Trạm | h | Huấn luyện V1 | Kiểm V1 | Huấn luyện V2 | Kiểm V2 | Mô hình phục vụ V2 |",
             "| --- | ---: | ---: | ---: | ---: | ---: | --- |"]
    for row in coverage.itertuples(index=False):
        v1 = json.loads((ROOT / f"runs/daily_ec/{row.station.lower()}/20261129T_DAILY_V1/manifest.json").read_text(encoding="utf-8"))["coverage"][str(row.h)]
        lines.append(f"| {row.station} | {row.h} | {v1['n_train_complete']} | {v1['n_evaluation_complete']} | "
                     f"{row.n_train_complete} | {row.n_evaluation_complete} | {row.selected_model} |")
    lines += ["", "Chọn theo từng trạm × h, cùng tập hàng kiểm đủ toàn bộ đặc trưng. "
              "Trong bốn ứng viên persistence, khí hậu mùa, Ridge và Random Forest, "
              "giữ ứng viên có số bỏ sót ≥625 mS/m không vượt persistence, rồi chọn MAE thấp nhất. "
              "Persistence thắng khi hòa hoặc khi không có hàng kiểm. Khi phục vụ persistence chỉ cần EC mới nhất đã công bố.", "",
              "| Trạm | h | n kiểm | MAE persistence | MAE phục vụ | Bỏ sót persistence | Bỏ sót phục vụ |",
              "| --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
    for row in coverage.itertuples(index=False):
        rows = metrics[metrics.station.eq(row.station) & metrics.h.eq(row.h)].set_index("model")
        baseline, selected = rows.loc["persistence"], rows.loc[row.selected_model]
        lines.append(f"| {row.station} | {row.h} | {int(selected.n)} | {baseline.mae_mS_m:.2f} | "
                     f"{selected.mae_mS_m:.2f} | {int(baseline.miss_ge_625)} | {int(selected.miss_ge_625)} |")
    lines += ["", "## Vì sao V1 thiếu 30 ngày mực nước Vàm Kênh", "",
              "30 ngày là số ngày nguồn t−1 không có timestamp trong phản hồi MRC đã lưu. "
              "Danh mục ngày nguồn thiếu gồm 01/02/2026, 18/02–03/03/2026 và 05/03–19/03/2026. "
              "Ngày 04/03/2026 có một số đo, ngày 02/02 có một số đo. Bộ daily vẫn dùng các ngày ít mẫu này "
              "vì V1 không áp ngưỡng đủ 96 số đo/ngày. Thiếu dữ liệu xảy ra trong phản hồi nguồn, "
              "trước bước tổng hợp ngày. Chưa có bằng chứng về nguyên nhân vận hành của cảm biến.", "",
              "Rạch Mương và Vàm Giồng đều gặp 30 ngày nguồn thiếu ở từng h. Vàm Kênh chỉ kiểm "
              "đến 28/02 và chỉ có 42 ngày nhãn, nên mỗi h gặp một ngày nguồn thiếu. "
              "Các ngày nguồn thiếu dịch sang ngày đích t+ h, nên ngày đích khác nhau giữa các h. "
              "Các cột thiếu chồng lấn nhau, tổng số thiếu theo cột không bằng số hàng bị loại.", "",
              "Từng ngày phát hành, ngày đích và ngày nguồn có trong `vamkenh_missing_v1.csv`. "
              "Các timestamp trước/sau khoảng trống có trong `vamkenh_source_gaps.csv`.", "",
              "## Sáu lỗi Git tại baseline", "",
              "Commit `705ee7320c6ffcac67e0685861c513af15c11c6e` có trên máy. "
              "Sáu lỗi ở lần chạy trước có stderr `missing config value GIT_CONFIG_VALUE_0`. "
              "Bộ kiểm thử mock môi trường Windows làm mất các giá trị cấu hình Git rỗng được truyền từ tiến trình cha. "
              "Chạy đầy đủ unittest với `$env:GIT_CONFIG_COUNT = '0'` chỉ trong shell kiểm thử để đọc cấu hình Git thông thường. "
              "Kết quả lần chạy tiếp theo được ghi trong nhật ký bàn giao."]
    (OUTPUT / "README.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (OUTPUT / "audit_manifest.json").write_text(json.dumps({
        "source_sha256": {str(RAW.relative_to(ROOT)): sha(RAW)}, "v1_missing_summary": summaries,
        "raw_missing_days": dates, "holdout_sha256": {str(path.relative_to(ROOT)): sha(path)
                                                     for path in (HOLDOUT_FILE, VAM_GIONG_HOLDOUT_FILE)},
    }, indent=2) + "\n", encoding="utf-8")
    print(pd.DataFrame(summaries).to_string(index=False))


if __name__ == "__main__":
    main()
