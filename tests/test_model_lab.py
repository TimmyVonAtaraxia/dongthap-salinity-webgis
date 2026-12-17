"""Trial runs: bounded settings, one at a time, never touching the serving run or the final test days."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

from backend.services import model_info
from backend.services.workspace import WorkspaceError
from scripts.training import model_lab_run as lab


class ModelLabTests(unittest.TestCase):
    def test_scoring_window_excludes_the_final_test_days(self):
        frame = pd.DataFrame({'station_id': ['A', 'A', 'A', 'SONDOC'],
                              'origin': pd.to_datetime(['2025-01-01', '2025-05-01', '2025-11-01', '2025-05-01']),
                              'target_date': pd.to_datetime(['2025-01-02', '2025-05-02', '2025-11-02', '2025-05-02'])})
        train, score = lab.windows(frame, '2025-04-01', '2025-10-01')
        self.assertEqual(list(train.index), [0])
        self.assertEqual(list(score.index), [1])

    def test_settings_outside_the_sliders_are_refused(self):
        for values in ((49, 10, 5), (500, 16, 5), (500, 10, 0)):
            with self.assertRaises(WorkspaceError) as caught:
                model_info.start(*values)
            self.assertEqual(caught.exception.status_code, 422)

    def test_a_second_run_is_refused_while_one_is_running(self):
        process = mock.Mock(poll=mock.Mock(return_value=None))
        with tempfile.TemporaryDirectory() as folder, \
             mock.patch.object(model_info, 'LAB', Path(folder)), \
             mock.patch.object(model_info, 'serving_run', return_value=(Path(folder), {}, {})), \
             mock.patch.object(model_info.subprocess, 'Popen', return_value=process) as popen, \
             mock.patch.object(model_info, '_running', None):
            self.assertIsNotNone(model_info.start(100, 5, 5)['running'])
            with self.assertRaises(WorkspaceError) as caught:
                model_info.start(100, 5, 5)
        self.assertEqual(caught.exception.status_code, 409)
        popen.assert_called_once()

    def test_errors_use_the_same_rows_for_every_method(self):
        frame = pd.DataFrame({'y': [1.0, 3.0], 'h': [1, 7]})
        out = lab.errors(frame, dict(trial=np.array([2.0, 3.0]), persistence=np.array([1.0, 1.0])))
        self.assertEqual(out['trial'], dict(all=0.5, by_h={'1': 1.0, '7': 0.0}))
        self.assertEqual(out['persistence'], dict(all=1.0, by_h={'1': 0.0, '7': 2.0}))

    def test_trial_series_groups_by_station_and_horizon(self):
        frame = pd.DataFrame({
            'station_id': ['VAM_KENH', 'VAM_KENH', 'VAM_KENH'],
            'h': [1, 1, 9],
            'target_date': pd.to_datetime(['2025-05-02', '2025-05-01', '2025-05-03']),
            'y': [2.0, 1.0, 3.0],
        })
        series = lab.trial_series(frame, [2.1, 1.2, 3.1], [1.9, 1.1, 2.9])
        self.assertIn('VAM_KENH', series)
        self.assertEqual([r['date'] for r in series['VAM_KENH']['1']], ['2025-05-01', '2025-05-02'])
        self.assertNotIn('9', series['VAM_KENH'])

    def test_model_info_exposes_features_version_and_last_forecast_date(self):
        info = model_info.info()
        if info.get('version') == 'DIRECT_DAILY_V3':
            self.assertEqual(info['feature_count'], 37)
        else:
            self.assertEqual(info['feature_count'], 61)
        self.assertTrue(len(info['features']) >= 20)
        self.assertIn('last_forecast_date', info)


if __name__ == '__main__':
    unittest.main()
