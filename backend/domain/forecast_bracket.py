"""Select a pair on a known river path around a location; never extrapolate or add anchors."""


def bracket(unit, available, stations, pairs):
    station=stations[unit]; x=station['chainage_km']
    if x is None: return None
    candidates=[]
    for a in available:
        for b in available:
            left,right=stations[a],stations[b]
            if left['river_system']!=station['river_system'] or right['river_system']!=station['river_system']: continue
            lo,hi=left['chainage_km'],right['chainage_km']
            if lo is None or hi is None or not lo<x<hi or hi-lo>20: continue
            if not all(frozenset(p) in pairs for p in ((a,b),(a,unit),(unit,b))): continue
            candidates.append((hi-lo,a,b,(x-lo)/(hi-lo)))
    return min(candidates) if candidates else None
