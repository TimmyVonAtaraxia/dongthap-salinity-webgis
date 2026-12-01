"""Apply the 5% serving policy without refitting or changing evaluation results."""

import json
from pathlib import Path
import shutil
import sys

import joblib
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from scripts.processing.build_ec_unified_20261129 import sha
from scripts.training.train_daily_ec_v2_20261129 import select_model, SELECTION_RULE, SELECTION_LIMITATION

VERSION = "20261129T_DAILY_V2_SERVING_5PCT"


def main():
    registry_path = ROOT / "data/models/daily_registry.json"
    registry = json.loads(registry_path.read_text(encoding="utf-8"))
    prepared = {}
    for station in registry["models"]:
        source = ROOT / "runs/daily_ec" / station.lower() / "20261129T_DAILY_V2"
        destination = source.with_name(VERSION)
        if destination.exists():
            raise FileExistsError(destination)
        manifest = json.loads((source / "manifest.json").read_text(encoding="utf-8"))
        metrics = pd.read_csv(source / "metrics.csv")
        models = joblib.load(source / "model.joblib")
        selected = {str(h): select_model(metrics, h) for h in manifest["horizons"]}
        for h, name in selected.items():
            if name != "persistence" and name != manifest["selected_model"][h]:
                raise ValueError("Requested estimator was not retained in V2; refit requires separate review")
        prepared[station] = source, destination, manifest, models, selected
    coverage = pd.read_csv(ROOT / "outputs/daily_research/daily_ec_v2_20261129/coverage.csv")
    for station, (source, destination, manifest, models, selected) in prepared.items():
        destination.mkdir()
        for name in ("metrics.csv", "predictions.csv"):
            shutil.copyfile(source / name, destination / name)
        joblib.dump({h: None if selected[str(h)] == "persistence" else model
                     for h, model in models.items()}, destination / "model.joblib", compress=3)
        manifest.update(version=VERSION, selected_model=selected, selection_rule=SELECTION_RULE,
                        selection_limitation=SELECTION_LIMITATION, max_ec_age_days=7,
                        serving_fallback="Missing selected-model features -> persistence only when EC age <= 7 days",
                        source_run=source.relative_to(ROOT).as_posix(),
                        model_sha256=sha(destination / "model.joblib"))
        manifest["required_features_by_h"] = {
            h: ["ec_last_published", "ec_age_days"] if name == "persistence"
            else [] if name == "climatology" else manifest["feature_order"] for h, name in selected.items()}
        spec = destination / "manifest.json"
        spec.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        registry["models"][station] = {
            "model_path": (destination / "model.joblib").relative_to(ROOT).as_posix(),
            "manifest_path": spec.relative_to(ROOT).as_posix(),
            "model_sha256": manifest["model_sha256"], "manifest_sha256": sha(spec)}
        for h, name in selected.items():
            coverage.loc[coverage.station.eq(station) & coverage.h.eq(int(h)), "selected_model"] = name
        print(station, selected)
    coverage.to_csv(ROOT / "outputs/daily_research/daily_ec_v2_20261129/serving_5pct_coverage.csv", index=False, lineterminator="\n")
    registry_path.write_text(json.dumps(registry, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
