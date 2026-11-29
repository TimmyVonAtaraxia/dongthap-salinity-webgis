import hashlib
import importlib
import json
from datetime import date, datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pandas as pd


class LiveCollectTests(unittest.TestCase):
    def setUp(self):
        self.mod = importlib.import_module('scripts.live.collect_live')
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def run_dir(self, value=100, stamp='2026-12-01T02:00:00Z', day='2026-12-01'):
        folder = self.root / str(len(list(self.root.iterdir())))
        folder.mkdir()
        pd.DataFrame([dict(station='RACH_MUONG', observation_date=day, observation_time_local='',
                           aggregation='tidal_peak_am', ec_mS_m=value, source_id='fixture',
                           source_file='raw/source.html', source_row=2, retrieved_at_utc=stamp)]).to_csv(folder/'normalized.csv',index=False)
        return folder

    def test_merge_appends_only(self):
        run = self.run_dir()
        store = self.root/'store.csv'
        self.mod.merge_live([run], store)
        self.mod.merge_live([run], store)
        self.assertEqual(len(pd.read_csv(store)), 1)
        self.mod.merge_live([self.run_dir(day='2026-12-02')],store)
        self.assertEqual(len(pd.read_csv(store)), 2)

    def test_revision_kept(self):
        store = self.root/'store.csv'
        self.mod.merge_live([self.run_dir(), self.run_dir(200,'2026-12-02T02:00:00Z')],store)
        rows=pd.read_csv(store)
        self.assertEqual(rows.ec_mS_m.tolist(),[100,200])
        self.assertEqual(rows.revised.tolist(),[False,True])
        self.assertEqual(rows.first_seen_utc.tolist(),['2026-12-01T02:00:00Z']*2)

    def test_frozen_unified_untouched(self):
        source=Path('data/derived/ec_unified_20261129/ec_unified.csv')
        before=hashlib.sha256(source.read_bytes()).hexdigest()
        self.mod.merge_live([self.run_dir()],self.root/'store.csv')
        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(),before)

    def test_retrieved_at_recorded(self):
        with patch.object(self.mod,'LIVE',self.root), patch('scripts.live.sources.fetch_source',return_value=([dict(
                station='RACH_MUONG',observation_date='2026-12-01',aggregation='tidal_peak_am',ec_mS_m=100)],[])):
            folder=self.mod.collect('tiengiang',date(2026,11,1),datetime.now(timezone.utc))
        row=pd.read_csv(folder/'normalized.csv').iloc[0]
        self.assertTrue(row.retrieved_at_utc.endswith('Z'))
        self.assertEqual(json.loads((folder/'manifest.json').read_text())['normalized_rows'],1)
