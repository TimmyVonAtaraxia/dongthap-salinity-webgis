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

    def test_revision_reverting_to_first_value_is_retained(self):
        store=self.root/'store.csv'
        runs=[self.run_dir(100),self.run_dir(200,'2026-12-02T02:00:00Z'),self.run_dir(100,'2026-12-03T02:00:00Z')]
        for run in runs: self.mod.merge_live([run],store)
        self.mod.merge_live(runs,store)
        self.assertEqual(pd.read_csv(store).ec_mS_m.tolist(),[100,200,100])

    def test_replays_completed_unmerged_runs(self):
        run=self.run_dir()
        (run/'manifest.json').write_text('{}')
        store=self.root/'store.csv'
        self.mod.replay_runs(self.root,store)
        self.assertEqual(len(pd.read_csv(store)),1)

    def test_nambo_finds_hyphenated_salinity_links_and_deduplicates(self):
        from scripts.live import sources
        html='<a href="/26854-tin-da-ba-o-xa-m-nha-p-ma-n">TIN XÂM NHẬP MẶN</a>'*2
        self.assertEqual(len(sources.nambo_links(html.encode('utf-8'),'https://kttv-nb.org.vn/')),1)

    def test_partial_tiengiang_success_is_not_discarded(self):
        from scripts.live import sources
        folder=self.root/'run';(folder/'raw').mkdir(parents=True)
        manifest={'files':[],'errors':[]}
        search=json.dumps({'data':[dict(id=i,name='Báo cáo tình hình mặn ngày 01/12/2026') for i in ('999998','999999')]}).encode()
        saved=folder/'raw/ok.html';saved.write_text('<table></table>')
        observation=dict(observation_time='2026-12-01',aggregation_type='tidal_peak_sáng',value=1,station_id='TG_RACH_MUONG')
        with patch.object(sources,'get',side_effect=[(search,saved,'2026-12-01T01:00:00Z'),
                 (b'<table></table>',saved,'2026-12-01T01:01:00Z'),OSError('network failed')]), \
             patch('scripts.normalize_tiengiang_dry_bulletins_20261129.extract_newer',return_value=[observation]), \
             patch.object(sources,'ROOT',self.root):
            rows,_=sources.tiengiang(date(2026,11,1),datetime.now(timezone.utc),folder,manifest)
        self.assertEqual(len(rows),1)
        self.assertEqual(manifest['article_ids'],['999998'])
        self.assertTrue(manifest['errors'])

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
