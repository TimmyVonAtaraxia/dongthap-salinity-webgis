"""Read-only access to the acceptance database views (dongthap_gis_acc only).

The serving application does not use this module. It is meant for a test run of the API
against dongthap_gis_acc on port 8016, with the reader role.
"""
import re

ACC_DB = "dongthap_gis_acc"
VIEWS = {"STRICT": "dss_reference.v_daily_anchor_strict", "RESEARCH": "dss_reference.v_daily_anchor_research"}
VALUE_TYPES = {"sample", "at_07h", "tidal_peak_am", "tidal_peak_pm", "max_to_morning", "daily_max_2peaks"}
ANCHOR_SQL = """
SELECT observation_date::text, value_type, route_code, canonical_station, lat, lon, value_ec_ms_m,
       any_converted, coordinate_quality, river_link_status
FROM {view}
WHERE observation_date = %s::date AND value_type = %s AND (%s::text IS NULL OR route_code = %s)
ORDER BY route_code, canonical_station
"""


def check_database_name(name: str) -> None:
    if name != ACC_DB:
        raise RuntimeError(f"Acceptance endpoints only read {ACC_DB}, not {name!r}")


def fetch_anchors(conn, day: str, value_type: str, route: str | None, policy: str) -> dict:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day or ""):
        raise ValueError("date must be YYYY-MM-DD")
    if value_type not in VALUE_TYPES:
        raise ValueError(f"type must be one of {sorted(VALUE_TYPES)}")
    if policy not in VIEWS:
        raise ValueError("policy must be STRICT or RESEARCH")
    if route is not None and not re.fullmatch(r"[A-Za-z0-9_]{1,64}", route):
        raise ValueError("route must be an identifier")
    with conn.cursor() as cur:
        cur.execute(ANCHOR_SQL.format(view=VIEWS[policy]), (day, value_type, route, route))
        names = [c.name for c in cur.description]
        rows = [dict(zip(names, r)) for r in cur.fetchall()]
    features = [dict(type="Feature", geometry=dict(type="Point", coordinates=[r.pop("lon"), r.pop("lat")]),
                     properties=r) for r in rows]
    return dict(type="FeatureCollection", policy=policy, date=day, value_type=value_type, route=route,
                note="Anchors are station observations at reviewed locations; values between anchors are not "
                     "observations.", features=features)
