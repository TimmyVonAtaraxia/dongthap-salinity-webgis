import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts/research'))
import issue_research_forecast as issue  # noqa: E402

HEADER = 'station,observation_date,observation_time_local,aggregation,ec_mS_m,source_id,source_file,source_row,retrieved_at_utc,first_seen_utc,revised\n'


class LiveLabelTests(unittest.TestCase):
    def targets(self, lines, captured='2026-12-04T05:00:00Z'):
        root = Path(tempfile.mkdtemp())
        (root / 'data/live').mkdir(parents=True)
        (root / 'data/live/ec_live_2026_27.csv').write_text(HEADER + lines, encoding='utf-8')
        with patch.object(issue, 'ROOT', root):
            return issue.live_targets(pd.Timestamp(captured))

    def row(self, aggregation, value, seen='2026-12-04T02:00:00Z'):
        return f'VAM_KENH,2026-12-04,,{aggregation},{value},tiengiang,f,1,{seen},{seen},False\n'

    def test_collector_spot_07h_is_the_07h_label(self):
        got = self.targets(self.row('spot_07h', 156.25))
        self.assertEqual(list(got.target_type), ['h07'])
        self.assertAlmostEqual(got.value.iloc[0], 1.0)

    def test_value_first_seen_after_capture_is_not_used(self):
        self.assertTrue(self.targets(self.row('spot_07h', 156.25, '2026-12-04T09:00:00Z')).empty)

    def test_one_tidal_peak_does_not_make_the_daily_maximum(self):
        self.assertTrue(self.targets(self.row('tidal_peak_am', 100.0)).empty)


if __name__ == '__main__':
    unittest.main()
