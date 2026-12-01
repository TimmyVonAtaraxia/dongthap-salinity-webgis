"""Write outputs/daily_research/daily_v3_tuning/README.md from cv_results.csv, selected.json and search_space.json."""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd

sys.dont_write_bytecode = True
WORKTREE = Path(__file__).resolve().parents[2]
OUT = WORKTREE / "outputs/daily_research/daily_v3_tuning"
V2_SERVING = {"VAM_GIONG|7": "station|F3|LEVEL|ridge|a1.0|d0|l0|m0.0"}  # other station x h serve persistence


def fmt(x, nd=1):
    return "—" if x is None or pd.isna(x) else f"{x:,.{nd}f}".replace(",", " ").replace(".", ",")


def main() -> str:
    space = json.loads((OUT / "search_space.json").read_text(encoding="utf-8"))
    sel = json.loads((OUT / "selected.json").read_text(encoding="utf-8"))
    cv = pd.read_csv(OUT / "cv_results.csv")
    lines = ["# Tuning EC ngày — ứng viên V3 (chạy bóng)", "",
             "Sinh bởi `scripts/tuning/report_v3.py` từ `cv_results.csv`, `selected.json`, `search_space.json`. "
             "Trạng thái: **exploratory_after_holdout** — holdout V2 đã bị xem, tuning trên hai mùa khô "
             "(02–05/2025, 11/2025–05/2026) với nhiều cấu hình nên chỉ số CV lạc quan; kết luận chỉ có sau chạy bóng 2026–27.", "",
             f"- Cấu hình mỗi trạm × h: {space['n_configs_per_station_h']} (trong đó `_LIVE` {space['n_live_configs_per_station_h']}); "
             f"trạm × h được tuning: {len(space['tuned_station_h'])}; tổng phép so trạm × h × cấu hình: "
             f"{space['n_station_h_x_config_evaluated']}; số job fit: {space['n_model_fit_jobs']}.",
             f"- Thời gian chạy: {sel['elapsed_seconds']:.0f} s.",
             "- Gốc dự báo mỗi 7 ngày từ 30 ngày sau nhãn đầu; huấn luyện trên cặp có ngày đích < gốc; chấm 7 ngày phát hành kế tiếp.",
             f"- Thủy văn trong nhóm `_LIVE` dịch theo trễ đo được {space['hydrology_lag_days']} ngày; nhóm F2/F3 dùng cửa sổ V2 (t−1) và F3 thêm `HINDCAST_ONLY` — chỉ để so.", "",
             "## Kết quả theo trạm × h", "",
             "| Trạm | h | Trạng thái | Cấu hình chọn | n cặp chấm | Số fold | MAE persistence | MAE chọn | Δ so persistence | Bỏ sót ≥625 (chọn/pers.) | Báo giả ≥625 (chọn/pers.) |",
             "| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- | --- |"]
    compare = ["", "## Phần lợi thế đến từ dữ liệu chưa có lúc phát hành", "",
               "| Trạm | h | MAE persistence | MAE tốt nhất `_LIVE` | MAE tốt nhất mọi nhóm | Cấu hình tốt nhất mọi nhóm | Lợi thế mất khi chỉ dùng `_LIVE` |",
               "| --- | --- | ---: | ---: | ---: | --- | ---: |"]
    v2rows = ["", "## V3 so với V2 trên cùng fold", "",
              "| Trạm | h | V2 đang phục vụ | MAE V2 (CV) | Bỏ sót V2 | MAE V3 (CV) | Bỏ sót V3 |", "| --- | --- | --- | ---: | ---: | ---: | ---: |"]
    for key, s in sel["selected"].items():
        station, h = key.split("|")
        if s["status"] != "TUNED":
            lines.append(f"| {station} | {h} | INSUFFICIENT_DATA ({s['n_usable_pairs_in_windows']} cặp < 100) | persistence | — | — | — | — | — | — | — |")
            continue
        p = s["persistence"]
        m = s["selected_metrics"] or p
        delta = 100 * (m["mae"] - p["mae"]) / p["mae"]
        lines.append(f"| {station} | {h} | TUNED | `{s['config_id']}` | {p['n']} | {p['n_folds']} | {fmt(p['mae'])} | {fmt(m['mae'])} | "
                     f"{fmt(delta)} % | {m['miss_ge_625']}/{p['miss_ge_625']} | {m['false_alarm_ge_625']}/{p['false_alarm_ge_625']} |")
        bl, ba = s["best_live"], s["best_any_group"]
        compare.append(f"| {station} | {h} | {fmt(p['mae'])} | {fmt(bl['mae'])} | {fmt(ba['mae'])} | `{ba['config_id']}` | {fmt(bl['mae'] - ba['mae'])} |")
        v2cfg = V2_SERVING.get(key)
        if v2cfg:
            row = cv[(cv.config_id == v2cfg) & (cv.station == station) & (cv.h == int(h))].iloc[0]
            v2 = ("Ridge F3 (V2 features)", row.mae, int(row.miss_ge_625))
        else:
            v2 = ("persistence", p["mae"], p["miss_ge_625"])
        v2rows.append(f"| {station} | {h} | {v2[0]} | {fmt(v2[1])} | {v2[2]} | {fmt(m['mae'])} | {m['miss_ge_625']} |")
    notes = ["", "## Ghi chú", "",
             "- Lựa chọn theo quy tắc cố định trong `search_space.json` (loại bỏ sót > persistence; trong 1 sai số chuẩn chọn cấu hình đơn giản; phải thắng persistence ≥ 5%; chỉ `_LIVE`).",
             "- V2 trong bảng so dùng đúng cấu hình Ridge V2 (alpha 1, 9 đặc trưng V2, cửa sổ t−1, có `HINDCAST_ONLY`) refit trên cùng fold; khi vận hành, Ridge này luôn về persistence vì thiếu đặc trưng (Task 4).",
             "- Lệnh đề xuất nối chạy bóng (chủ dự án quyết định): xem `docs/history/next_execution_plan_daily_v3.md`. Không sửa `scripts/prospective/`.",
             "- Ứng viên: `runs/daily_ec_v3_candidates/<station>/20261130T_DAILY_V3_CAND/`; protocol nháp `data/archive/prospective_v3/shadow_protocol_v3.json`."]
    text = "\n".join(lines + compare + v2rows + notes) + "\n"
    (OUT / "README.md").write_text(text, encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    print(text)
    return text


if __name__ == "__main__":
    main()
