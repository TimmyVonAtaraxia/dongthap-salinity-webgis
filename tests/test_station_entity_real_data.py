"""REAL-DATA checks (local only, not committed): need the internal station_entity_config.py and local research assets.
A skipped test here means the data was NOT verified; the runner reports skip reasons separately."""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts/data_acquisition'))
import build_station_entities as be  # noqa: E402
import station_entity_model as m  # noqa: E402

try:
    import station_entity_config as cfg  # noqa: E402
except ImportError:
    cfg = None

R5 = m.R5


@unittest.skipUnless(cfg is not None and m.V5.exists() and m.ZEN_STATIONS.exists(),
                     'internal config or local research assets not available - real data NOT verified')
class RealDataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pool = m.load_pool()
        cls.geom = be.load_geometry()

    def test_7_my_hoa_maps_mrc_zenodo_zen_cat_correctly(self):
        e = next(x for x in cfg.ENTITIES if x['entity_id'] == 'MYHOA')
        ents, cands, _ = be.build(entities=[e], pool=self.pool, series_pool={}, geometry=self.geom)
        self.assertEqual(len(ents), 1)  # one research entity
        by = {c['candidate_id']: c for c in cands}
        self.assertEqual(by['v5:LV3_MY_HOA__MRC']['coord_role'], 'REPRESENTATIVE')
        self.assertEqual(by['v5:LV3_MY_HOA__MRC']['coord_quality'], 'PENDING')   # not upgraded to VERIFIED
        self.assertEqual(by['zen23497554:Mỹ Hóa']['identity_relation_to_representative'], 'CONFIRMED_MATCH')
        self.assertLess(float(by['zen23497554:Mỹ Hóa']['distance_to_representative_km']), 0.2)
        self.assertEqual(by['v5:LV3_MY_HOA__ZEN']['link_status'], 'MERGED_RESEARCH_LAYER')
        self.assertEqual(by['v5:LV3_MY_HOA__CAT']['coord_role'], 'REJECTED')
        self.assertEqual(by['v5:LV3_MY_HOA__CAT']['link_status'], 'REJECTED_LOCATION_CANDIDATE')
        # coordinates come from the stable id, not from list position
        self.assertAlmostEqual(float(by['v5:LV3_MY_HOA__MRC']['lat']), 10.21913246, places=6)
        self.assertAlmostEqual(float(by['zen23497554:Mỹ Hóa']['lat']), 10.218194, places=6)

    def test_rejected_v5_coordinates_never_become_entities(self):
        ents, cands, _ = be.build(pool=self.pool, series_pool={}, geometry=self.geom)
        ids = {e['entity_id'] for e in ents}
        for forbidden in ('MYTHUAN_C2', 'TANCHAU_C2', 'MYHOA_C2', 'HOADINH_C2', 'SONDOC_C2', 'MYTHO_C2', 'MYTHO_C3'):
            self.assertNotIn(forbidden, ids)
        for c in cands:
            if c['coord_quality'] == 'REJECTED':
                self.assertEqual(c['coord_role'], 'REJECTED')
        for e in ents:  # unresolved groups are not anchors; chosen representatives are never rejected
            if e['identity_status'] == 'UNRESOLVED_IDENTITY':
                self.assertFalse(e['anchor_eligible_research'])
            if e['representative_candidate_id']:
                self.assertNotEqual(e['representative_quality'], 'REJECTED')

    def test_8_counts_consistent_across_json_csv_html(self):
        files = [R5 / n for n in ('station_entities.json', 'station_entities.csv', 'location_candidates.csv', 'STATION_REVIEW.html')]
        if not all(f.exists() for f in files):
            self.skipTest('generated research outputs not present')
        ents, cands, _ = be.build(pool=self.pool, series_pool={}, geometry=self.geom)
        js = json.loads((R5 / 'station_entities.json').read_text(encoding='utf-8'))
        csv_ents = (R5 / 'station_entities.csv').read_text(encoding='utf-8').strip().splitlines()[1:]
        csv_cands = (R5 / 'location_candidates.csv').read_text(encoding='utf-8').strip().splitlines()[1:]
        html = (R5 / 'STATION_REVIEW.html').read_text(encoding='utf-8')
        self.assertEqual(len(ents), len(js['entities']))
        self.assertEqual(len(cands), len(js['candidates']))
        self.assertEqual(html.count('class="entity"'), len(ents))
        self.assertEqual(len(re.findall(r'data-candidate-id=', html)), len(cands))
        self.assertGreaterEqual(len(csv_ents), len(ents))   # multi-line cells can only add physical lines
        self.assertGreaterEqual(len(csv_cands), len(cands))
        sem = {r['metric']: int(r['value']) for r in js['semantics']}
        self.assertEqual(sem['entities_defined'], len(ents))
        self.assertEqual(sem['source_location_candidates'], len(cands))
        self.assertEqual(sem['rejected_coordinates'], sum(1 for c in cands if c['coord_role'] == 'REJECTED'))


if __name__ == '__main__':
    unittest.main()
