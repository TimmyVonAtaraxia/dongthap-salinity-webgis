"""Build DATA_CATALOG.csv: one row per dataset unit in the main checkout (and the V4/V5 shadow stores).

Read-only over data; writes only the output CSV. Run from the repository root:
  .venv\\Scripts\\python.exe -I -B scripts\\utilities\\build_data_catalog.py --out docs/DATA_CATALOG.csv

Do not run inside 08:45-09:45 or 16:45-17:45 Asia/Ho_Chi_Minh (scheduler windows).
Columns that need human judgement (role, status, source of truth) come from RULES below;
the rest (size, file count, rows, formats, manifest, references, git tracking) is measured.
"""
import argparse
import csv
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EXTRA_ROOTS = {"TLCN-v4": Path(r"D:\Study\TLCN-v4"), "TLCN-v5": Path(r"D:\Study\TLCN-v5")}
CODE_DIRS = ["backend", "scripts", "tools", "tests", "frontend/src", "run_webgis.py", "start.ps1"]

# (relative path prefix, layer, role, status, notes). First match wins; order = most specific first.
RULES = [
    ("data/derived/ec_unified_20261129", "derived", "Bộ EC hợp nhất phục vụ dự báo ngày và bản đồ ngày", "FROZEN_SERVING", "Bản chính thức; thuộc 90 tài sản khóa"),
    ("data/derived/ec_unified_20261130", "derived", "Bộ EC hợp nhất bản nghiên cứu 30/11 (13.838 hàng)", "RESEARCH", "Không được backend đọc; bản 20261129 là bản phục vụ"),
    ("data/derived/ec_peak_events_20261201", "derived", "Sự kiện đỉnh triều và đỉnh sửa (WP C)", "ACCEPTANCE", "Nạp vào dongthap_gis_acc; backend daily_anchors đọc"),
    ("data/live", "live", "Kho dữ liệu sống mùa 2026-27, có retrieved_at_utc", "LIVE_APPEND", "Scheduler TLCN_DailyEC ghi; không sửa tay"),
    ("data/prospective", "prospective", "Sổ phát hành V2, neo hash, điểm chấm, log chu kỳ", "LIVE_APPEND", "Append-only; hash chain + anchor"),
    ("data/holdout", "frozen", "Protocol kiểm định và tập holdout đóng băng", "FROZEN", "Không sửa; protocol V1/V2"),
    ("data/models/daily_registry.json", "model", "Registry mô hình EC ngày đang phục vụ", "FROZEN_SERVING", "Thuộc 90 tài sản khóa"),
    ("data/models/multivariate_registry.json", "model", "Registry mô hình EC tháng 3 trạm", "FROZEN_SERVING", "Thuộc 90 tài sản khóa"),
    ("data/models/estuary_boundary_v2.json", "model", "Hệ số biên cửa sông V2", "SERVING", "spatial_simulation đọc"),
    ("data/models/future_ec_forecast_2024_2026", "model", "Dự báo EC nghiên cứu cũ 2024-2026", "LEGACY", "Không phải đầu ra mô hình Mỹ Tho hiện hành"),
    ("data/models", "model", "Tệp mô hình/đánh giá phụ", "RESEARCH", ""),
    ("data/research/mrc_ec_monthly_samples.csv", "derived", "1.378 mẫu EC tháng MRC 3 trạm (nhãn mô hình tháng)", "SERVING", "Nguồn nhãn của mô hình tháng"),
    ("data/research/workspace.json", "derived", "Snapshot workspace (chế độ snapshot)", "SERVING", "Có workspace_manifest.json checksum"),
    ("data/research", "derived", "Dữ liệu nghiên cứu workspace", "SERVING", ""),
    ("data/metadata/station_master_v2.csv", "metadata", "Danh mục trạm chuẩn v2", "FROZEN_SERVING", "Thuộc 90 tài sản khóa"),
    ("data/metadata/station_location_v", "metadata", "Vị trí trạm các phiên bản v3-v5 (WP C/D)", "ACCEPTANCE", "v4 nạp vào dongthap_gis_acc"),
    ("data/metadata", "metadata", "Danh mục, từ điển, crosswalk", "REFERENCE", ""),
    ("data/raw/ec/mrc", "raw", "EC MRC gốc 3 trạm", "RAW_SOURCE", "Bản gốc chính thức của EC tháng"),
    ("data/raw", "raw", "Dữ liệu gốc", "RAW_SOURCE", ""),
    ("data/external/multivariate_weather", "raw", "Khí tượng ERA5 tháng cho mô hình tháng", "SERVING_INPUT", "multivariate_inputs đọc"),
    ("data/external/mrc_kratie_discharge_20261029", "raw", "Lưu lượng Kratie MRC", "SERVING_INPUT", "hydrology_inputs đọc"),
    ("data/external/tien_manual_long_20261029", "raw", "Mực nước Tân Châu dài hạn", "SERVING_INPUT", "hydrology_inputs đọc"),
    ("data/external/tien_manual_2024_2026_20261029", "raw", "Mực nước Tân Châu 2024-2026", "SERVING_INPUT", "hydrology_inputs đọc"),
    ("data/external", "raw", "Nguồn ngoài đã tải, có manifest", "RAW_SOURCE", ""),
    ("data/8file", "raw", "Bộ 8 tệp người dùng cung cấp (cống, trạm, quy tắc)", "REFERENCE", ""),
    ("data/biengioi", "gis", "Ranh giới hành chính và hành lang sông Tiền", "SERVING", "Bản đồ"),
    ("data/network", "gis", "Mạng tuyến sông routes_v1", "ACCEPTANCE", ""),
    ("data/processed", "derived", "Dữ liệu đã xử lý (GIS, EC, GloFAS)", "REFERENCE", ""),
    ("data/staging", "staging", "Dữ liệu trung gian", "TEMP_OR_REBUILDABLE", ""),
    ("data/features", "derived", "Bảng đặc trưng tháng v2", "RESEARCH", ""),
    ("data/contracts", "config", "Hợp đồng dữ liệu cống", "SERVING", ""),
    ("data/archive", "legacy", "Dữ liệu cũ, DO_NOT_USE", "LEGACY", "Giữ để truy vết"),
    ("data/irrigation_gates_template.csv", "config", "Mẫu nhập cống", "REFERENCE", ""),
    ("runs/daily_ec", "model", "Artifact mô hình EC ngày V1/V2", "FROZEN_SERVING", "Thuộc 90 tài sản khóa"),
    ("runs/multivariate_ec", "model", "Artifact mô hình EC tháng 3 trạm", "FROZEN_SERVING", "Hash trong multivariate_registry"),
    ("runs", "model", "Artifact thí nghiệm cũ", "RESEARCH", ""),
    ("TLCN-v4:data/prospective_v4", "prospective", "Sổ chạy bóng V4, neo, log tác vụ", "LIVE_APPEND", "Scheduler TLCN_V4Shadow ghi"),
    ("TLCN-v4:data/live_v4", "live", "Kho dữ liệu sống V4 (ECMWF, telemetry)", "LIVE_APPEND", "Scheduler TLCN_V4Collect ghi"),
    ("TLCN-v5:data/prospective_v4", "prospective", "Bản sao sổ V4 nằm trong nhánh V5 (kế thừa khi tách nhánh)", "HISTORICAL_COPY", "Scheduler không ghi vào đây; bản thật ở TLCN-v4"),
    ("TLCN-v5:data/prospective_v5", "prospective", "Sổ chạy bóng V5, neo, sự kiện", "LIVE_APPEND", "Scheduler TLCN_V5Shadow ghi"),
    ("TLCN-v5:runs/daily_ec_v5_candidates", "model", "Artifact ứng viên V5", "FROZEN", "Thuộc 90 tài sản khóa"),
]


def units():
    def children(rel):
        p = ROOT / rel
        return [f"{rel}/{c.name}" for c in sorted(p.iterdir())] if p.is_dir() else []
    out = []
    out += children("data/external") + children("data/derived") + children("data/metadata")
    out += children("data/models") + children("data/research") + children("data/holdout")
    out += [f"data/raw/{a.name}/{b.name}" for a in sorted((ROOT / "data/raw").iterdir()) if a.is_dir()
            for b in sorted(a.iterdir())]
    out += ["data/live", "data/prospective", "data/8file", "data/biengioi", "data/network", "data/processed",
            "data/staging", "data/features", "data/contracts", "data/archive", "data/irrigation_gates_template.csv"]
    out += children("runs")
    for tag, base in EXTRA_ROOTS.items():
        for rel in ("data/prospective_v4", "data/live_v4", "data/prospective_v5", "runs/daily_ec_v5_candidates"):
            if (base / rel).exists():
                out.append(f"{tag}:{rel}")
    return out


def resolve(unit):
    if ":" in unit and not unit[1:3] == ":\\":
        tag, rel = unit.split(":", 1)
        return EXTRA_ROOTS[tag], rel
    return ROOT, unit


def rule_for(unit):
    for prefix, *rest in RULES:
        if unit.startswith(prefix):
            return rest
    return ["other", "", "UNCLASSIFIED", ""]


def scan(path):
    files = [path] if path.is_file() else [f for f in path.rglob("*") if f.is_file() and "__pycache__" not in f.parts]
    size = sum(f.stat().st_size for f in files)
    exts = sorted({f.suffix.lower() or "(none)" for f in files})
    rows = 0
    for f in files:
        if f.suffix.lower() == ".csv" and f.stat().st_size < 200_000_000:
            with f.open("rb") as s:
                rows += max(sum(1 for _ in s) - 1, 0)
    return files, size, exts, rows


def manifest_info(path):
    m = path / "manifest.json" if path.is_dir() else None
    if not m or not m.is_file():
        return "", "", ""
    try:
        d = json.loads(m.read_text(encoding="utf-8"))
    except Exception:
        return "manifest.json", "", ""
    if not isinstance(d, dict):
        return "manifest.json", "", ""
    t0 = d.get("time_start") or d.get("start") or ""
    t1 = d.get("time_end") or d.get("end") or ""
    return "manifest.json", str(t0)[:25], str(t1)[:25]


def refs(name, base):
    if base != ROOT:
        return "Windows Task Scheduler (xem OPERATIONS_GUIDE)"
    res = subprocess.run(["git", "grep", "-l", "-I", "--fixed-strings", name, "--"] + CODE_DIRS,
                         cwd=ROOT, capture_output=True, text=True, encoding="utf-8")
    hits = [h for h in res.stdout.split("\n") if h]
    return ";".join(hits[:6]) + (f";(+{len(hits) - 6})" if len(hits) > 6 else "")


def tracked(rel, base):
    res = subprocess.run(["git", "ls-files", "--", rel], cwd=base, capture_output=True, text=True, encoding="utf-8")
    return len([x for x in res.stdout.split("\n") if x])


def old_catalog():
    p = ROOT / "data/metadata/data_catalog_20261129.csv"
    if not p.is_file():
        return {}
    with p.open(encoding="utf-8-sig") as s:
        return {r["dataset_id"]: r for r in csv.DictReader(s)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="docs/DATA_CATALOG.csv")
    args = ap.parse_args()
    old = old_catalog()
    cols = ["dataset", "layer", "role", "status", "relative_path", "absolute_path", "formats", "size_mb", "files",
            "csv_rows", "time_start", "time_end", "manifest", "license", "git_tracked_files", "used_by", "notes"]
    out = []
    for unit in units():
        base, rel = resolve(unit)
        path = base / rel
        if not path.exists():
            continue
        layer, role, status, notes = rule_for(unit)
        files, size, exts, rows = scan(path)
        man, t0, t1 = manifest_info(path)
        name = Path(rel).name if base == ROOT else f"{base.name}:{Path(rel).name}"
        prev = old.get(name, {})
        out.append(dict(dataset=name, layer=layer, role=role, status=status, relative_path=rel,
                        absolute_path=str(path), formats=";".join(exts), size_mb=round(size / 1e6, 2),
                        files=len(files), csv_rows=rows, time_start=t0 or prev.get("time_start", ""),
                        time_end=t1 or prev.get("time_end", ""), manifest=man, license=prev.get("license", ""),
                        git_tracked_files=tracked(rel, base), used_by=refs(name, base), notes=notes))
    with open(args.out, "w", encoding="utf-8-sig", newline="") as s:
        w = csv.DictWriter(s, fieldnames=cols)
        w.writeheader()
        w.writerows(out)
    print(f"{len(out)} dataset units -> {args.out}")


if __name__ == "__main__":
    main()
