"""Exploratory daily EC evaluation after V1 holdout disclosure."""

from datetime import datetime, timezone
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

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from backend.domain.daily_ec import (DAILY_REGISTRY, EC_FILE, HOLDOUT_FILE, HORIZONS, STATION_SPLITS,
                                    VAM_GIONG_HOLDOUT_FILE, VAM_GIONG_SPLIT, DailyFeatures,
                                    check_holdout, daily_labels)
from scripts.processing.build_ec_unified_20261129 import sha
from scripts.training.train_daily_ec_20261129 import aligned_records, climatology, grade

VERSION = "20261129T_DAILY_V2"
OUTPUT = ROOT / "outputs/daily_research/daily_ec_v2_20261129"
SELECTION_RULE = "Lowest holdout MAE with at least 5% improvement over persistence and miss_ge_625 <= persistence on identical complete rows; otherwise persistence."
SELECTION_LIMITATION = "Chọn mô hình trên holdout đã xem nên chỉ số holdout lạc quan; chưa phải kiểm định độc lập."


def select_model(metrics: pd.DataFrame, h: int) -> str:
    rows = metrics[metrics.h.eq(h)].set_index("model")
    baseline = rows.loc["persistence"]
    if not baseline.n or pd.isna(baseline.mae_mS_m):
        return "persistence"
    eligible = rows[rows.n.eq(baseline.n) & rows.mae_mS_m.notna()
                    & rows.miss_ge_625.le(baseline.miss_ge_625)
                    & ((rows.index == "persistence") | rows.mae_mS_m.le(0.95 * baseline.mae_mS_m))].copy()
    # Ties retain persistence. Other ties use the stable candidate order.
    eligible["tie_order"] = eligible.index.map({"persistence": 0, "climatology": 1, "ridge": 2, "random_forest": 3})
    return eligible.sort_values(["mae_mS_m", "tie_order"], kind="stable").index[0]


def evaluate(station, split, labels, study):
    metrics, predictions, coverage, candidates = [], [], {}, {}
    for h in HORIZONS:
        all_rows = aligned_records(station, h, labels[labels.station.eq(station)], study)
        train = all_rows[all_rows.target_date.between(*split.train)]
        held = all_rows[all_rows.target_date.between(*split.evaluation)]
        complete_train = train.dropna(subset=study.features)
        complete_test = held.dropna(subset=study.features)
        coverage[str(h)] = {
            "n_train_complete": len(complete_train), "n_evaluation_complete": len(complete_test),
            "n_train_labels": len(train), "n_evaluation_labels": len(held),
            "train_missing_by_feature": train[study.features].isna().sum().to_dict(),
            "evaluation_missing_by_feature": held[study.features].isna().sum().to_dict(),
        }
        if len(complete_train) < 2:
            raise ValueError(f"Insufficient complete training rows for {station}, h={h}")
        x, y = complete_train[study.features], complete_train.actual
        candidates[h] = {
            "ridge": make_pipeline(StandardScaler(), Ridge()).fit(x, y),
            "random_forest": RandomForestRegressor(n_estimators=300, max_depth=6,
                                                  min_samples_leaf=3, random_state=42, n_jobs=1).fit(x, y),
            "persistence": None,
            "climatology": complete_train[["target_date", "actual"]].copy(),
        }
        computed = {"persistence": complete_test.ec_last_published.to_numpy(),
                    "climatology": climatology(complete_train, complete_test.target_date)}
        computed.update({name: np.maximum(0, model.predict(complete_test[study.features])) if len(complete_test) else np.array([])
                         for name, model in candidates[h].items() if name in ("ridge", "random_forest")})
        for name, estimated in computed.items():
            metrics.append(dict(station=station, h=h, model=name, **grade(complete_test.actual, estimated)))
            predictions.append(complete_test.assign(station=station, h=h, model=name, predicted=estimated))
    metrics = pd.DataFrame(metrics)
    selected = {str(h): select_model(metrics, h) for h in HORIZONS}
    models = {h: candidates[h][selected[str(h)]] for h in HORIZONS}
    return models, metrics, pd.concat(predictions, ignore_index=True), coverage, selected


def main():
    splits = {**STATION_SPLITS, **VAM_GIONG_SPLIT}
    destinations = {name: ROOT / "runs/daily_ec" / name.lower() / VERSION for name in splits}
    if any(path.exists() for path in destinations.values()) or OUTPUT.exists():
        raise FileExistsError("Daily V2 evaluation already exists")
    ec = pd.read_csv(EC_FILE)
    labels = daily_labels(ec)
    primary = check_holdout(labels)
    additional = check_holdout(labels, VAM_GIONG_HOLDOUT_FILE, VAM_GIONG_SPLIT)
    frozen = {**primary["stations"], **additional["stations"]}
    study = DailyFeatures(ec, "v2")
    prepared = {name: evaluate(name, split, labels, study) for name, split in splits.items()}
    hashes = {path.relative_to(ROOT).as_posix(): sha(path)
              for path in [*study.paths, HOLDOUT_FILE, VAM_GIONG_HOLDOUT_FILE]}
    registry, all_metrics, all_coverage = {}, [], []
    for station, (models, metrics, predictions, coverage, selected) in prepared.items():
        folder = destinations[station]
        folder.mkdir(parents=True, exist_ok=False)
        model = folder / "model.joblib"
        joblib.dump(models, model, compress=3)
        metrics.to_csv(folder / "metrics.csv", index=False, lineterminator="\n")
        predictions.to_csv(folder / "predictions.csv", index=False, lineterminator="\n")
        split = frozen[station]
        required = {h: ["ec_last_published", "ec_age_days"] if name == "persistence" else [] if name == "climatology" else study.features
                    for h, name in selected.items()}
        manifest = {
            "version": VERSION, "station": station, "feature_version": "v2", "feature_order": study.features,
            "protocol": "exploratory_after_holdout", "evaluation_status": "exploratory_after_holdout",
            "created_at_utc": datetime.now(timezone.utc).isoformat(), "sklearn_version": sklearn.__version__,
            "train_period": split["train_period"], "holdout_period": split["evaluation_period"], "role": split["role"],
            "horizons": list(HORIZONS), "coverage": coverage, "selected_model": selected,
            "required_features_by_h": required,
            "selection_rule": SELECTION_RULE, "selection_limitation": SELECTION_LIMITATION,
            "max_ec_age_days": 7,
            "ec_history_rule": "Latest observation date <= issue date with publication date <= issue date; maximum available peak on that observation date. Age is issue date minus observation date, with no age cap.",
            "publication_limit": "Issue means end of local day. Source publication time zone and historical covariate vintages remain unverified.",
            "gate": {"status": "NOT_APPLICABLE", "eligible": False, "reason": "exploratory_after_holdout"},
            "metrics": metrics.astype(object).where(metrics.notna(), None).to_dict("records"),
            "holdout_sha256": split["sha256"], "input_sha256": hashes, "model_sha256": sha(model),
        }
        spec = folder / "manifest.json"
        spec.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        registry[station] = {"model_path": model.relative_to(ROOT).as_posix(), "manifest_path": spec.relative_to(ROOT).as_posix(),
                             "model_sha256": sha(model), "manifest_sha256": sha(spec)}
        all_metrics.append(metrics)
        for h, values in coverage.items():
            all_coverage.append({"station": station, "h": int(h), "selected_model": selected[h],
                                 **{k: values[k] for k in ("n_train_complete", "n_evaluation_complete", "n_train_labels", "n_evaluation_labels")}})
    OUTPUT.mkdir(parents=True)
    pd.concat(all_metrics).to_csv(OUTPUT / "metrics.csv", index=False, lineterminator="\n")
    coverage = pd.DataFrame(all_coverage)
    coverage.to_csv(OUTPUT / "coverage.csv", index=False, lineterminator="\n")
    previous_registry = DAILY_REGISTRY.read_bytes()
    (OUTPUT / "daily_registry_v1.json").write_bytes(previous_registry)
    pending = DAILY_REGISTRY.with_suffix(".tmp")
    pending.write_text(json.dumps({"schema_version": 1, "models": registry}, indent=2) + "\n", encoding="utf-8")
    pending.replace(DAILY_REGISTRY)
    print(coverage.to_string(index=False))


if __name__ == "__main__":
    main()
