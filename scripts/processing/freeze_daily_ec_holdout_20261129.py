"""Freeze or verify the approved daily EC evaluation splits before model scoring."""

import argparse
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from backend.domain.daily_ec import (EC_FILE, HOLDOUT_FILE, STATION_SPLITS, VAM_GIONG_HOLDOUT_FILE, VAM_GIONG_SPLIT,
                                     check_holdout, daily_labels, freeze_holdout)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--vam-giong", action="store_true", help="Freeze the qualifying additional station separately")
    args = parser.parse_args()
    labels = daily_labels(pd.read_csv(EC_FILE))
    path, splits = (VAM_GIONG_HOLDOUT_FILE, VAM_GIONG_SPLIT) if args.vam_giong else (HOLDOUT_FILE, STATION_SPLITS)
    if args.vam_giong and labels.station.eq("VAM_GIONG").sum() < 200:
        raise ValueError("Vàm Giồng does not meet the 200-label-day rule")
    frozen = (check_holdout if args.check else freeze_holdout)(labels, path, splits)
    print(path)
    for station, split in frozen["stations"].items():
        print(station, split["role"], split["n_train_days"], split["n_evaluation_days"])


if __name__ == "__main__":
    main()
