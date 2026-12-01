"""Tests for the tide peak event dataset (outputs/daily_research/peak_events_20261201/build_peak_events.py, ec_peak_events_20261201)."""
import csv
import importlib.util
import unittest
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("bpe", ROOT / "outputs/daily_research/peak_events_20261201/build_peak_events.py")
bpe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bpe)
DATA = ROOT / "data/derived/ec_peak_events_20261201"


def t(s):
    return datetime.fromisoformat(s)


class RuleTests(unittest.TestCase):
    def test_time_status(self):
        self.assertEqual(bpe.time_status(0.5), "INFERRED_HIGH")
        self.assertEqual(bpe.time_status(4.0), "INFERRED_LOW")
        self.assertEqual(bpe.time_status(6.5), "UNRESOLVED")
        self.assertEqual(bpe.time_status(None), "UNRESOLVED")

    def test_day_label_needs_two_distinct_tidal_peaks(self):
        one = [("a", t("2025-03-01 03:00"), 1, 1)]
        self.assertEqual(bpe.day_label(one), "INCOMPLETE")
        ok = one + [("b", t("2025-03-01 15:20"), 2, 2)]
        self.assertEqual(bpe.day_label(ok), "COMPLETE")
        too_close = one + [("b", t("2025-03-01 05:00"), 2, 2)]
        self.assertEqual(bpe.day_label(too_close), "INVALID_PAIR_SPACING")
        too_far = [("a", t("2025-03-01 00:10"), 1, 1), ("b", t("2025-03-01 23:50"), 2, 2)]
        self.assertEqual(bpe.day_label(too_far), "INVALID_PAIR_SPACING")


@unittest.skipUnless((DATA / "tide_peak_event.csv").exists(), "dataset not built")
class DatasetInvariantTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        def read(n):
            with (DATA / n).open(encoding="utf-8") as f:
                return list(csv.DictReader(f))
        cls.ev, cls.app, cls.day, cls.rev = (read("tide_peak_event.csv"), read("event_appearance.csv"),
                                             read("daily_peak_corrected.csv"), read("event_revision.csv"))

    def test_each_unified_row_maps_to_one_event(self):
        rows = Counter(a["ec_unified_source_row"] for a in self.app if a["ec_unified_source_row"])
        self.assertEqual(max(rows.values()), 1)
        self.assertEqual(len(rows), 6462)  # every frozen bulletin peak row of ec_unified

    def test_double_counted_peak_is_one_event(self):
        flagged = [e for e in self.ev if "AM_PM_DOUBLE_COUNTED" in e["flags"]]
        self.assertEqual(len(flagged), 309)
        aggs = defaultdict(set)
        for a in self.app:
            if a["ec_unified_aggregation"]:
                aggs[a["event_id"]].add(a["ec_unified_aggregation"])
        for e in flagged:
            self.assertEqual(aggs[e["event_id"]], {"tidal_peak_am", "tidal_peak_pm"})

    def test_complete_days_use_distinct_usable_events_with_tidal_spacing(self):
        evt = {e["event_id"]: e for e in self.ev}
        for d in self.day:
            if d["status"] != "COMPLETE":
                continue
            ids = d["event_ids"].split(";")
            self.assertEqual(len(ids), len(set(ids)))
            ts = sorted(t(evt[i]["peak_time_local"]) for i in ids)
            self.assertTrue(all(evt[i]["time_status"] != "UNRESOLVED" and evt[i]["calendar_date"] == d["date"] for i in ids))
            gaps = [(b - a).total_seconds() / 3600 for k, a in enumerate(ts) for b in ts[k + 1:]]
            self.assertTrue(any(6 <= g <= 18 for g in gaps))
            self.assertAlmostEqual(float(d["ec_max_first_published"]),
                                   max(float(evt[i]["ec_first_published_mS_m"]) for i in ids))

    def test_unresolved_events_have_no_calendar_date(self):
        for e in self.ev:
            if e["time_status"] == "UNRESOLVED":
                self.assertEqual(e["calendar_date"], "")
                self.assertEqual(e["peak_time_local"], "")

    def test_revision_chain(self):
        by = defaultdict(list)
        for r in self.rev:
            by[r["event_id"]].append(r)
        for eid, rs in by.items():
            self.assertEqual([int(r["revision_no"]) for r in rs], list(range(1, len(rs) + 1)))
            self.assertEqual(rs[0]["correction_of_article"], "")
        evt = {e["event_id"]: e for e in self.ev}
        for eid, rs in by.items():
            self.assertEqual(evt[eid]["value_first_published_g_L"], rs[0]["value_g_L"])
            self.assertEqual(evt[eid]["value_latest_g_L"], rs[-1]["value_g_L"])


if __name__ == "__main__":
    unittest.main()
