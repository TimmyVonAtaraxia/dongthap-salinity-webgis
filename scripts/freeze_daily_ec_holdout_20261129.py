"""Freeze or verify the approved daily EC evaluation splits before model scoring."""

import argparse
from pathlib import Path
import sys

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.domain.daily_ec import EC_FILE, HOLDOUT_FILE, check_holdout, daily_labels, freeze_holdout


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    labels = daily_labels(pd.read_csv(EC_FILE))
    frozen = (check_holdout if args.check else freeze_holdout)(labels)
    print(HOLDOUT_FILE)
    for station, split in frozen["stations"].items():
        print(station, split["role"], split["n_train_days"], split["n_evaluation_days"])


if __name__ == "__main__":
    main()
