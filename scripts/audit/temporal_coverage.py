"""Task 2: temporal coverage per station x dry season and usable (issue, target) pairs.

Usable pair: target day COMPLETE (both tidal peaks) and, at issue day t, a published EC peak
(publication day <= t, from source available_at; fallback = measured p90 lag) aged <= 7 days.
"""
from __future__ import annotations

import json

import numpy as np
import pandas as pd

if __package__ in (None, ""):
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts.audit import common

FIELDS = ["station", "target", "dry_season", "n_complete_days", "longest_gap_days", "n_ge_156",
          "n_ge_625", "n_usable_h1", "n_usable_h3", "n_usable_h7"]


def measured_p90_lag(ec: pd.DataFrame) -> dict[str, int]:
    peaks = ec[ec.aggregation.isin(common.PEAKS)].copy()
    peaks["available_day"] = common.source_available_days(peaks)
    lag = common.lag_days(peaks.observation_date, peaks.available_day)
    peaks["lag"] = lag
    valid = peaks[peaks.lag.between(0, 60)]
    return {agg: int(np.ceil(part.lag.quantile(0.9))) for agg, part in valid.groupby("aggregation")}


def daily_summary(labels: pd.DataFrame, pairs: dict[int, pd.DataFrame]) -> pd.DataFrame:
    complete = labels[labels.status.eq("COMPLETE")].copy()
    complete["dry_season"] = complete.observation_date.map(common.dry_season)
    records = []
    for (station, season), part in complete.groupby(["station", "dry_season"], sort=True):
        record = {"station": station, "target": "daily", "dry_season": season,
                  "n_complete_days": len(part), "longest_gap_days": common.longest_gap_days(part.observation_date),
                  "n_ge_156": int((part.label >= common.THRESHOLD_1GL).sum()),
                  "n_ge_625": int((part.label >= common.THRESHOLD_4GL).sum())}
        for h in common.HORIZONS:
            p = pairs[h]
            sel = p[(p.station == station) & p.target_date.map(common.dry_season).eq(season)] if len(p) else p
            record[f"n_usable_h{h}"] = len(sel)
        records.append(record)
    return pd.DataFrame(records, columns=FIELDS)


def monthly_summary(ec: pd.DataFrame) -> pd.DataFrame:
    mrc = ec[ec.aggregation.eq("sample") & (ec.source_id.eq("mrc_raw") | ec.source_id.str.startswith("mrc_inventory"))].copy()
    mrc["dry_season"] = mrc.observation_date.map(common.dry_season)
    records = []
    for (station, season), part in mrc.groupby(["station", "dry_season"], sort=True):
        days = part.groupby("observation_date").ec_mS_m.max()
        records.append({"station": station, "target": "monthly", "dry_season": season,
                        "n_complete_days": len(days), "longest_gap_days": common.longest_gap_days(pd.Series(days.index)),
                        "n_ge_156": int((days >= common.THRESHOLD_1GL).sum()),
                        "n_ge_625": int((days >= common.THRESHOLD_4GL).sum()),
                        "n_usable_h1": np.nan, "n_usable_h3": np.nan, "n_usable_h7": np.nan})
    return pd.DataFrame(records, columns=FIELDS)


def build(version: str):
    ec = common.load_ec(version)
    labels = common.daily_label_status(ec)
    lag = measured_p90_lag(ec)
    published = common.published_peaks(ec, lag)
    latest = common.LatestPublished(published)
    pairs = {h: common.usable_pairs(labels, latest, h) for h in common.HORIZONS}
    table = pd.concat([daily_summary(labels, pairs), monthly_summary(ec)], ignore_index=True)
    return table, pairs, lag, published


def main() -> None:
    common.utf8_stdout()
    common.OUT.mkdir(parents=True, exist_ok=True)
    notes = {}
    for version, suffix in (("20261129", ""), ("20261130", "_20261130")):
        if not common.ec_path(version).is_file():
            continue
        table, pairs, lag, published = build(version)
        table.to_csv(common.OUT / f"station_temporal_coverage{suffix}.csv", index=False, lineterminator="\n")
        allpairs = pd.concat(pairs.values(), ignore_index=True)
        allpairs.to_csv(common.OUT / f"usable_pairs{suffix}.csv", index=False, lineterminator="\n")
        totals = (allpairs.groupby(["station", "h"]).size().unstack(fill_value=0)
                  .reindex(columns=list(common.HORIZONS), fill_value=0))
        totals.to_csv(common.OUT / f"usable_pairs_totals{suffix}.csv", lineterminator="\n")
        notes[version] = {"ec_sha256": common.sha256(common.ec_path(version)),
                          "fallback_p90_lag_days": lag,
                          "available_rule_counts": published.available_rule.value_counts().to_dict()}
        print(version)
        print(totals[totals.max(axis=1) >= 1].to_string())
    (common.OUT / "temporal_coverage_meta.json").write_text(json.dumps(notes, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
