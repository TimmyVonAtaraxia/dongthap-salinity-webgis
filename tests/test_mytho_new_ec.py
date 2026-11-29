import importlib
from pathlib import Path
import tempfile
import unittest

from scripts.live.collect_live import write_rows,EC_COLUMNS


class MyThoNewTests(unittest.TestCase):
    def test_empty_source_reports_no_new_samples(self):
        mod=importlib.import_module('scripts.live.check_mytho_new_ec')
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)
            write_rows(path/'ec.csv',[],EC_COLUMNS)
            result=mod.check_new_ec(path/'ec.csv',path/'report.md',retrieved_at='2026-11-29T16:41:00Z')
            self.assertEqual(result['MY_THO'],0)
            self.assertIn('2026-11-29T16:41:00Z',(path/'report.md').read_text(encoding='utf-8'))
            self.assertFalse((path/'holdout.json').exists())
