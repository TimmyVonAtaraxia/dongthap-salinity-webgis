"""Evaluate station EC models once against the already-frozen daily cohorts."""

import argparse
from datetime import date, timedelta
import json
from pathlib import Path
import sys

import joblib
import numpy as np
import pandas as pd
import sklearn
from sklearn.ensemble import RandomForestRegressor
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from backend.domain.daily_ec import (DAILY_REGISTRY, EC_FILE, HOLDOUT_FILE, HORIZONS, VAM_GIONG_HOLDOUT_FILE,
                                    VAM_GIONG_SPLIT, STATION_SPLITS, DailyFeatures, check_holdout,
                                    daily_labels, daily_registry)
from scripts.build_ec_unified_20261129 import sha

VERSION = "20261129T_DAILY_V1"
RUNS = ROOT / "runs/daily_ec"
REPORT = ROOT / "outputs/daily_ec_20261129/README.md"
THRESHOLD = 625
MODELS = ("ridge", "random_forest")


def persistence(issues):
    return issues.ec_t.to_numpy()


def grade(actual, predicted):
    a, p = np.asarray(actual), np.asarray(predicted)
    if not len(a):
        return dict(n=0, mae_mS_m=None, rmse_mS_m=None, bias_mS_m=None,
                    miss_ge_625=0, false_alarm_ge_625=0)
    error = p - a
    return dict(n=len(a), mae_mS_m=float(abs(error).mean()), rmse_mS_m=float(np.sqrt((error**2).mean())),
                bias_mS_m=float(error.mean()), miss_ge_625=int(((a >= THRESHOLD) & (p < THRESHOLD)).sum()),
                false_alarm_ge_625=int(((a < THRESHOLD) & (p >= THRESHOLD)).sum()))


def gate(metrics: pd.DataFrame, eligible: bool) -> dict:
    if not eligible:
        return {"status": "NOT_APPLICABLE", "eligible": False, "reason": "Exploratory within-season split"}
    rows = metrics.set_index(["model", "h"])
    passed = []
    for model in MODELS:
        for h in (1, 3):
            baseline, candidate = rows.loc[("persistence", h)], rows.loc[(model, h)]
            if (baseline.n <= 0 or candidate.n != baseline.n or baseline.mae_mS_m <= 0
                    or candidate.mae_mS_m > 0.95 * baseline.mae_mS_m
                    or candidate.miss_ge_625 > baseline.miss_ge_625):
                break
        else:
            passed.append(model)
    return {"status": "PASSED" if passed else "NOT_PASSED", "eligible": True,
            "passed_models": passed, "protocol": "Same rows, h=1 and h=3, 5% lower MAE, no more missed >=625"}


def climatology(train: pd.DataFrame, prediction_dates):
    day_of_year = pd.to_datetime(train.target_date).dt.dayofyear.to_numpy()
    values = train.actual.to_numpy()
    result = []
    for day in pd.to_datetime(prediction_dates).dt.dayofyear:
        delta = abs(day_of_year - day)
        indices = np.argsort(np.minimum(delta, 366 - delta), kind="stable")[:14]
        result.append(float(np.median(values[indices])))
    return np.asarray(result)


def aligned_records(station, h, labels, study: DailyFeatures):
    rows = []
    for target in labels.itertuples(index=False):
        issue = date.fromisoformat(target.observation_date) - timedelta(days=h)
        feature_row = study.row(station, issue, h)
        rows.append(dict(issue_date=issue.isoformat(), target_date=target.observation_date,
                         actual=target.ec_mS_m, **feature_row))
    columns = ["issue_date", "target_date", "actual", *study.features]
    return pd.DataFrame(rows, columns=columns)


def evaluate(station, split, labels, study):
    labels = labels[labels.station.eq(station)]
    measures = []
    predictions = []
    models = {}
    coverage = {}
    for horizon in HORIZONS:
        all_rows = aligned_records(station, horizon, labels, study)
        train = all_rows[all_rows.target_date.between(*split.train)]
        held = all_rows[all_rows.target_date.between(*split.evaluation)]
        train_rows = train.dropna(subset=study.features)
        test = held.dropna(subset=study.features)
        coverage[str(horizon)] = {
            "n_train_complete": len(train_rows), "n_evaluation_complete": len(test),
            "train_missing_by_feature": train[study.features].isna().sum().to_dict(),
            "evaluation_missing_by_feature": held[study.features].isna().sum().to_dict(),
        }
        if len(train_rows) < 2:
            raise ValueError(f"{station}, h={horizon}: fewer than two complete training rows. {coverage[str(horizon)]}")
        x, y = train_rows[study.features], train_rows.actual
        models[horizon] = {
            "ridge": make_pipeline(StandardScaler(), Ridge()).fit(x, y),
            "random_forest": RandomForestRegressor(n_estimators=300, max_depth=6,
                                                  min_samples_leaf=3, random_state=42, n_jobs=1).fit(x, y),
        }
        computed = {"persistence": persistence(test), "climatology": climatology(train_rows, test.target_date)}
        computed.update({name: np.maximum(0, estimator.predict(test[study.features])) if len(test) else np.array([])
                         for name, estimator in models[horizon].items()})
        for name, prediction in computed.items():
            measures.append(dict(station=station, h=horizon, model=name, **grade(test.actual, prediction)))
            predictions.append(test.assign(station=station, h=horizon, model=name, predicted=prediction))
    metrics, predictions_frame = pd.DataFrame(measures), pd.concat(predictions, ignore_index=True)
    status = gate(metrics, split.gate_eligible)
    selected = next(iter(status.get("passed_models", [])), "ridge")
    return {h: candidates[selected] for h, candidates in models.items()}, metrics, predictions_frame, coverage, status, selected


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vam-giong", action="store_true", help="Evaluate only the separately frozen additional station")
    args = parser.parse_args(argv)
    splits, holdout = (VAM_GIONG_SPLIT, VAM_GIONG_HOLDOUT_FILE) if args.vam_giong else (STATION_SPLITS, HOLDOUT_FILE)
    paths = {key: RUNS / key.lower() / VERSION for key in splits}
    registry = daily_registry() if args.vam_giong else {}
    if any(path.exists() or key in registry for key, path in paths.items()) or (not args.vam_giong and DAILY_REGISTRY.exists()):
        raise FileExistsError("The first daily evaluation is already recorded")
    if args.vam_giong and not STATION_SPLITS.keys() <= registry.keys():
        raise ValueError("The primary and within-season artifacts must already be registered")
    ec = pd.read_csv(EC_FILE)
    labels = daily_labels(ec)
    frozen = check_holdout(labels, holdout, splits)
    study = DailyFeatures(ec)
    prepared = {key: evaluate(key, split, labels, study) for key, split in splits.items()}
    input_hashes = {path.relative_to(ROOT).as_posix(): sha(path) for path in [*study.paths, holdout]}
    markdown = [
        "# Đánh giá dự báo EC ngày", "",
        "EC đích là đỉnh triều theo bản tin, quy đổi từ độ mặn. Mỗi ngày phát hành chỉ lấy đỉnh EC "
        "đã được công bố đến cuối ngày đó. Thời điểm công bố của tái phân tích và chuỗi thủy văn lịch sử "
        "chưa được xác minh, nên đây là chấm hồi cứu. Chỉ biên độ triều thiên văn được lấy ở ngày đích.", "",
        "Rạch Mương là trạm đánh giá chính. Vàm Kênh là thử nghiệm chia trong mùa, nằm ngoài cổng chất lượng.", "",
    ]
    if args.vam_giong:
        markdown = [REPORT.read_text(encoding="utf-8").rstrip(), "",
                    "Vàm Giồng có 277 ngày nhãn trên trục Cửa Tiểu. Tập kiểm của trạm được đóng băng riêng trước "
                    "lần chấm đầu. Tập này chỉ dùng cho thử nghiệm thăm dò.", ""]
    for key, (models, metrics, predictions, coverage, status, selected) in prepared.items():
        path = paths[key]
        path.mkdir(parents=True, exist_ok=False)
        model_file = path / "model.joblib"
        joblib.dump(models, model_file, compress=3)
        metrics.to_csv(path / "metrics.csv", index=False, lineterminator="\n")
        predictions.to_csv(path / "predictions.csv", index=False, lineterminator="\n")
        split = frozen["stations"][key]
        manifest = {
            "version": VERSION, "station": key, "sklearn_version": sklearn.__version__,
            "feature_order": study.features, "train_period": split["train_period"],
            "holdout_period": split["evaluation_period"], "role": split["role"], "horizons": list(HORIZONS),
            "selected_model": selected, "gate": status, "protocol": "RETROSPECTIVE_DAILY_EC",
            "publication_limit": "Weather, sea and stage archives lack historical issue-time vintages",
            "coverage": coverage, "metrics": metrics.astype(object).where(metrics.notna(), None).to_dict("records"),
            "holdout_sha256": split["sha256"], "input_sha256": input_hashes, "model_sha256": sha(model_file),
        }
        spec = path / "manifest.json"
        spec.write_text(json.dumps(manifest, ensure_ascii=False, allow_nan=False, indent=2) + "\n", encoding="utf-8")
        registry[key] = {"model_path": model_file.relative_to(ROOT).as_posix(),
                         "manifest_path": spec.relative_to(ROOT).as_posix(),
                         "model_sha256": sha(model_file), "manifest_sha256": sha(spec)}
        markdown += [f"## {key}", "", f"Trạng thái cổng **{status['status']}**. Mô hình phục vụ thử {selected}.", "",
                     "| Tầm (ngày) | Mô hình | n | MAE | RMSE | Bias | Bỏ sót ≥625 | Báo giả ≥625 |",
                     "| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |"]
        for row in metrics.itertuples():
            values = [f"{getattr(row, k):.2f}".replace(".", ",") if row.n else "—"
                      for k in ("mae_mS_m", "rmse_mS_m", "bias_mS_m")]
            markdown.append(f"| {row.h} | {row.model} | {row.n} | {' | '.join(values)} | "
                            f"{row.miss_ge_625} | {row.false_alarm_ge_625} |")
        markdown.append("")
        print(key, status["status"], selected, coverage["1"]["n_train_complete"], coverage["1"]["n_evaluation_complete"])
    pending = DAILY_REGISTRY.with_suffix(".tmp")
    pending.write_text(json.dumps({"schema_version": 1, "models": registry}, indent=2) + "\n", encoding="utf-8")
    pending.replace(DAILY_REGISTRY)
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    REPORT.write_text("\n".join(markdown).rstrip() + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
