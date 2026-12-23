"""Schema example for the INTERNAL research config `station_entity_config.py` (that file holds reviewed decisions and
source evidence, so it is not versioned). Copy this file to station_entity_config.py and replace the placeholders.

Members are referenced by stable candidate_id ('<source_key>:<source_station_id>'), never by list position.
member['link'] is one of:
  'AUTO'                 identity relation derived from distance/branch/chainage heuristics (never DIFFERENT_ENTITIES)
  'CONFIRMED_MATCH' | 'PROBABLE_MATCH'   explicit relation, give a 'reason'
  'UNVERIFIED_CANDIDATE' | 'UNRESOLVED_IDENTITY'   kept next to the entity, not merged, not an anchor
  'REJECTED'             coordinate is REJECTED upstream: provenance only, never an entity, never an anchor
"""

ENTITIES = [
    dict(entity_id='EXAMPLE_STATION', vn_name='Trạm ví dụ', kind='station', branch='Branch A', branch_note='',
         rep='source_a:STATION_1', rep_reason='why this candidate represents the entity',
         members={
             'source_b:STATION_1': dict(link='AUTO'),
             'source_c:STATION_1': dict(link='REJECTED'),
         },
         series=[], note=''),
    dict(entity_id='EXAMPLE_GROUP', vn_name='Nhóm ứng viên ví dụ', kind='station', branch='Branch B',
         rep=None, rep_reason='not enough evidence to choose a representative',
         members={'source_a:STATION_2': dict(link='UNVERIFIED_CANDIDATE', reason='single unverified source'),
                  'source_b:STATION_2': dict(link='UNVERIFIED_CANDIDATE', reason='single unverified source')},
         series=[], identity_status='UNRESOLVED_IDENTITY'),
]

RELATIONS = [
    dict(entity_a='EXAMPLE_STATION', entity_b='EXAMPLE_GROUP', relation='UNRESOLVED_IDENTITY', evidence='placeholder'),
]
