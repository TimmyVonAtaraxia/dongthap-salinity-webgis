"""Synthetic unit tests for the station entity / location-candidate model (research layer). No real data, no internal
config: runs in any clean checkout. Real-data checks live in test_station_entity_real_data.py (local only)."""
import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts/data_acquisition'))
import build_station_entities as be  # noqa: E402
import station_entity_model as m  # noqa: E402


def cand(cid, lat, lon, quality='PENDING', review='NOT_PROPOSED', src=''):
    return m.Candidate(cid, 'syn', cid, 'Tram A', lat, lon, quality, review, src)


def ent(eid, rep, members, **kw):
    d = dict(entity_id=eid, vn_name=eid, kind='station', branch='B', rep=rep, rep_reason='r', members=members, series=[])
    d.update(kw)
    return d


def run(entities, pool):
    return be.build(entities=entities, pool=pool, series_pool={}, geometry={})


class LogicTests(unittest.TestCase):
    base = dict(lat=10.0, lon=106.0)

    def test_1_close_same_identity_makes_one_entity(self):
        pool = {'a': cand('a', 10.0, 106.0), 'b': cand('b', 10.0, 106.003)}  # ~0.33 km
        ents, cands, _ = run([ent('E', 'a', {'b': dict(link='AUTO')})], pool)
        self.assertEqual(len(ents), 1)
        row = next(c for c in cands if c['candidate_id'] == 'b')
        self.assertEqual(row['identity_relation_to_representative'], 'CONFIRMED_MATCH')
        self.assertEqual(row['link_status'], 'MERGED_RESEARCH_LAYER')

    def test_2_rejected_coordinate_never_creates_entity_or_anchor(self):
        pool = {'a': cand('a', 10.0, 106.0), 'r': cand('r', 10.05, 106.05, quality='REJECTED', review='REJECTED')}
        ents, cands, _ = run([ent('E', 'a', {'r': dict(link='REJECTED')})], pool)
        self.assertEqual(len(ents), 1)
        r = next(c for c in cands if c['candidate_id'] == 'r')
        self.assertEqual(r['coord_role'], 'REJECTED')
        self.assertEqual(r['identity_relation_to_representative'], '')
        self.assertEqual(ents[0]['n_rejected_candidates'], 1)
        with self.assertRaises(ValueError):  # a rejected coordinate cannot be the representative
            run([ent('E2', 'r', {})], pool)

    def test_3_pending_coordinate_is_not_a_new_station(self):
        pool = {'a': cand('a', 10.0, 106.0), 'p': cand('p', 10.2, 106.2)}  # ~30 km, PENDING
        ents, cands, _ = run([ent('E', 'a', {'p': dict(link='AUTO')})], pool)
        self.assertEqual(len(ents), 1)
        p = next(c for c in cands if c['candidate_id'] == 'p')
        self.assertEqual(p['identity_relation_to_representative'], 'UNRESOLVED_IDENTITY')
        self.assertEqual(p['link_status'], 'UNVERIFIED_CANDIDATE')

    def test_4_two_gate_sides_keep_separate_sampling_locations(self):
        pts = [dict(lat=10.0, lon=106.0, side='RIVER', code=None), dict(lat=10.0, lon=106.0003, side='FIELD', code=None)]
        self.assertEqual(len(m.group_sampling_locations(pts)), 2)

    def test_5_independent_sampling_codes_stay_separate(self):
        pts = [dict(lat=10.0, lon=106.0, side=None, code='MT12'), dict(lat=10.0, lon=106.0, side=None, code='MT13')]
        self.assertEqual(len(m.group_sampling_locations(pts)), 2)
        same = [dict(lat=10.0, lon=106.0, side='RIVER', code='X'), dict(lat=10.0, lon=106.002, side='RIVER', code='X')]
        self.assertEqual(len(m.group_sampling_locations(same)), 1)

    def test_6_mapping_independent_of_input_order(self):
        pool = {k: cand(k, 10.0 + i * 0.002, 106.0) for i, k in enumerate('abcde')}
        members = {k: dict(link='AUTO') for k in 'bcde'}
        base = run([ent('E', 'a', dict(members))], pool)[1]
        shuffled_members = list(members.items())
        random.Random(7).shuffle(shuffled_members)
        shuffled_pool = dict(random.Random(3).sample(list(pool.items()), len(pool)))
        other = run([ent('E', 'a', dict(shuffled_members))], shuffled_pool)[1]
        key = lambda rows: {r['candidate_id']: (r['entity_id'], r['coord_role'], r['identity_relation_to_representative']) for r in rows}
        self.assertEqual(key(base), key(other))

    def test_candidate_cannot_belong_to_two_entities(self):
        pool = {'a': cand('a', 10.0, 106.0), 'b': cand('b', 10.0, 106.001), 'c': cand('c', 10.1, 106.1)}
        with self.assertRaises(ValueError):
            run([ent('E1', 'a', {'b': dict(link='AUTO')}), ent('E2', 'c', {'b': dict(link='AUTO')})], pool)

    def test_9_representative_is_member_and_quality_not_upgraded(self):
        pool = {'a': cand('a', 10.0, 106.0, quality='PENDING'), 'z': cand('z', 11.0, 107.0)}
        with self.assertRaises(ValueError):  # representative must be a member of the entity
            m.validate_representative(pool, {'a'}, 'z')
        ents, _, _ = run([ent('E', 'a', {})], pool)
        self.assertEqual(ents[0]['representative_quality'], 'PENDING')  # never upgraded to VERIFIED

    def test_10_rejected_and_unverified_never_count_as_anchors(self):
        pool = {'a': cand('a', 10.0, 106.0)}
        members = {}
        for i in range(5):
            pool[f'r{i}'] = cand(f'r{i}', 10.01 * (i + 1), 106.0, quality='REJECTED')
            members[f'r{i}'] = dict(link='REJECTED')
        for i in range(3):
            pool[f'u{i}'] = cand(f'u{i}', 10.3 + i * 0.1, 106.5)
            members[f'u{i}'] = dict(link='UNVERIFIED_CANDIDATE', reason='x')
        geom = {'a': dict(snap_km='0.4', network_km_to_outlet='10', nearest_outlet='o')}
        ents, _, _ = be.build(entities=[ent('E', 'a', members)], pool=pool, series_pool={}, geometry=geom)
        self.assertEqual(sum(1 for e in ents if e['anchor_eligible_research'] is True), 1)
        # an entity without any usable representative is not an anchor, however many candidates it has
        ents2, _, _ = be.build(entities=[ent('E', None, {k: dict(link='UNVERIFIED_CANDIDATE') for k in members if k.startswith('u')})],
                               pool=pool, series_pool={}, geometry=geom)
        self.assertFalse(ents2[0]['anchor_eligible_research'])

    def test_distance_bands_never_emit_different_entities(self):
        for d in (0.0, 0.3, 1.0, 2.5, 4.0, 7.0, 15.0, 100.0):
            for chain in (None, 0.5, 9.0):
                self.assertNotEqual(m.identity_relation_auto(d, True, True, chain), 'DIFFERENT_ENTITIES')
                self.assertNotEqual(m.identity_relation_auto(d, False, True, chain), 'DIFFERENT_ENTITIES')


if __name__ == '__main__':
    unittest.main()
