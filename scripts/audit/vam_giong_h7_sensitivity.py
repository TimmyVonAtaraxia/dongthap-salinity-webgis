"""Task 4 AUDIT_SENSITIVITY: Vam Giong h=7 Ridge without HINDCAST_ONLY features.

Re-fits the V2 Ridge configuration (StandardScaler + Ridge(alpha=1)) on the V2 split, reading the
main checkout read-only. No artifact, no registry change. Output:
outputs/data_quality/data_readiness_audit/vam_giong_h7_sensitivity.csv
"""
from pathlib import Path
import sys

SOURCE = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parents[2] / "outputs/data_quality/data_readiness_audit"
sys.dont_write_bytecode = True  # do not write __pycache__ into the main checkout
sys.path.insert(0, str(SOURCE))

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
from sklearn.linear_model import Ridge  # noqa: E402
from sklearn.pipeline import make_pipeline  # noqa: E402
from sklearn.preprocessing import StandardScaler  # noqa: E402

from backend.domain.daily_ec import EC_FILE, VAM_GIONG_SPLIT, DailyFeatures, daily_labels  # noqa: E402
from scripts.training.train_daily_ec_20261129 import aligned_records, grade  # noqa: E402

HINDCAST = {"wind_max_t", "msl_t", "so_offshore_t1"}
LAG_VIOLATING = {"kratie_q_7d", "tanchau_wl_t1", "vamkenh_wl_t1"}


def main():
    ec = pd.read_csv(EC_FILE)
    labels = daily_labels(ec)
    study = DailyFeatures(ec, "v2")
    split = VAM_GIONG_SPLIT["VAM_GIONG"]
    rows = aligned_records("VAM_GIONG", 7, labels[labels.station.eq("VAM_GIONG")], study)
    train = rows[rows.target_date.between(*split.train)]
    held = rows[rows.target_date.between(*split.evaluation)]
    full = study.features
    variants = {
        "V2_full_features": full,
        "drop_HINDCAST_ONLY": [f for f in full if f not in HINDCAST],
        "drop_HINDCAST_ONLY_and_lag_violating_hydrology": [f for f in full if f not in HINDCAST | LAG_VIOLATING],
    }
    cohort_v2 = held.dropna(subset=full)  # identical rows to V2 evaluation
    results = []
    for name, feats in variants.items():
        tr = train.dropna(subset=feats)
        model = make_pipeline(StandardScaler(), Ridge()).fit(tr[feats], tr.actual)
        for cohort_name, cohort in (("v2_complete_rows", cohort_v2), ("own_complete_rows", held.dropna(subset=feats))):
            pred = np.maximum(0, model.predict(cohort[feats]))
            results.append(dict(label="AUDIT_SENSITIVITY", variant=name, cohort=cohort_name, model="ridge",
                                features=";".join(feats), n_train=len(tr), **grade(cohort.actual, pred)))
            results.append(dict(label="AUDIT_SENSITIVITY", variant=name, cohort=cohort_name, model="persistence",
                                features="ec_last_published", n_train=0,
                                **grade(cohort.actual, cohort.ec_last_published.to_numpy())))
    table = pd.DataFrame(results).drop_duplicates()
    table.to_csv(OUT / "vam_giong_h7_sensitivity.csv", index=False, lineterminator="\n")
    print(table.drop(columns=["features"]).to_string(index=False))


if __name__ == "__main__":
    main()
