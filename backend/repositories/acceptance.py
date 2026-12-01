"""Read-only access to the acceptance database views (dongthap_gis_acc only).

Used by the acceptance router and, when WEBGIS_DAILY_SOURCE=POSTGRES_ACCEPTANCE, by the strict daily layer
(acceptance branch only). The connection must point to dongthap_gis_acc with the reader role. The daily-layer
functions return the same shapes the CSV path gives to backend.domain.daily_anchors: observation rows with the
ec_unified.csv columns, and location rows with the station_location contract columns.
"""
import os
import re
from decimal import Decimal

ACC_DB = "dongthap_gis_acc"
VIEWS = {"STRICT": "dss_reference.v_daily_anchor_strict", "RESEARCH": "dss_reference.v_daily_anchor_research"}
VALUE_TYPES = {"sample", "at_07h", "tidal_peak_am", "tidal_peak_pm", "max_to_morning", "daily_max_2peaks"}
DAILY_VALUE_TYPES = ("at_07h", "tidal_peak_am", "tidal_peak_pm", "daily_max_2peaks")
ANCHOR_SQL = """
SELECT observation_date::text, value_type, route_code, canonical_station, lat, lon, value_ec_ms_m,
       any_converted, coordinate_quality, river_link_status
FROM {view}
WHERE observation_date = %s::date AND value_type = %s AND (%s::text IS NULL OR route_code = %s)
ORDER BY route_code, canonical_station
"""
# Migration 49: anchors keyed by resolved_route_code and research_use; daily types only.
ANCHOR_V4_SQL = """
SELECT observation_date::text, value_type, resolved_route_code, research_use, canonical_station, location_id,
       lat, lon, value_ec_ms_m, multi_value, any_converted, coordinate_quality, link_status, source_ids,
       dataset_codes, label_rule
FROM dss_reference.v_daily_anchor_v4
WHERE policy = %s AND observation_date = %s::date AND value_type = %s
  AND (%s::text IS NULL OR resolved_route_code = %s)
ORDER BY resolved_route_code, canonical_station
"""
DAILY_ROWS_SQL = """
SELECT canonical_station AS station, observation_date::text AS observation_date,
       coalesce(to_char(observation_time AT TIME ZONE 'Asia/Ho_Chi_Minh', 'HH24:MI'), '') AS observation_time_local,
       aggregation_type AS aggregation, ec_ms_m AS "ec_mS_m", source_id, source_file, source_row::text AS source_row
FROM dss_reference.v_observation_analysis
WHERE dataset_code = ANY(%s) AND aggregation_type IN ('tidal_peak_am', 'tidal_peak_pm', 'at_07h')
  AND (%s::date IS NULL OR observation_date = %s::date)
ORDER BY canonical_station COLLATE "C", observation_date, aggregation_type COLLATE "C",
         v_observation_analysis.source_row, source_file COLLATE "C", dataset_code COLLATE "C"
"""
# Row order = ec_unified.csv order (station, observation_date, aggregation, source_row; build script line 190),
# so ties in the daily max resolve exactly as in CSV mode.
LOCATION_SQL = """
SELECT location_id, location_version, canonical_station, scope_source_ids, scope_station_ids, scope_aggregations,
       lat, lon, location_kind, coordinate_quality, uncertainty_m, uncertainty_basis, review_state, link_status,
       link_evidence, anchor_eligibility, evidence, reason, constraints, supersedes, research_use, route_condition,
       resolved_route_code, daily_strict_ok, daily_research_ok, daily_exclusion_reason, location_dataset_code,
       location_dataset_sha256, network_version_id
FROM dss_reference.v_daily_anchor_location_v4
ORDER BY location_id
"""
LABEL_SQL = """
SELECT canonical_station AS station, label_date::text AS label_date, status, value_ec_ms_m, n_events, event_ids,
       peak_times, coalesce(source_ids, '{}') AS source_ids, n_appearances, value_consistent_with_events,
       dataset_code
FROM dss_reference.v_daily_peak_label_sources_v4
WHERE dataset_code = ANY(%s) AND (%s::date IS NULL OR label_date = %s::date)
ORDER BY label_date, canonical_station
"""
DATASET_SQL = """
SELECT code AS dataset_code, version_id AS dataset_version_id, source_kind, sha256, row_count, frozen
FROM dss_reference.v_acceptance_source_versions
WHERE version_kind = 'DATASET' AND code = ANY(%s) ORDER BY code
"""
# The acceptance DB stores the station_location_v3/v4 owner vocabulary normalised (load_acceptance.py);
# the daily layer reads the file vocabulary, so the two mappings are inverted here.
REVIEW_STATE_TO_FILE = {"APPROVED": "OWNER_APPROVED", "PROPOSED": "PROPOSED_FOR_OWNER", "PENDING": "NOT_PROPOSED"}
LINK_STATUS_TO_FILE = {"UNVERIFIED": "NONE"}


class AcceptanceSourceError(RuntimeError):
    """An explicit failure of the acceptance data source; the caller must not fall back to another source."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def check_database_name(name: str) -> None:
    if name != ACC_DB:
        raise RuntimeError(f"Acceptance endpoints only read {ACC_DB}, not {name!r}")


def daily_connection():
    """(connection, target) for the daily layer from WEBGIS_ACC_DSN (required; PG* variables are not used)."""
    import psycopg

    dsn = os.environ.get("WEBGIS_ACC_DSN", "").strip()
    if not dsn:
        raise AcceptanceSourceError("ACCEPTANCE_DB_NOT_CONFIGURED",
                                    "WEBGIS_DAILY_SOURCE=POSTGRES_ACCEPTANCE needs WEBGIS_ACC_DSN.")
    try:
        conn = psycopg.connect(dsn, autocommit=False, application_name="webgis_acc_daily", connect_timeout=5)
    except psycopg.Error as error:
        raise AcceptanceSourceError("ACCEPTANCE_DB_UNAVAILABLE",
                                    f"Acceptance database unavailable: {type(error).__name__}") from error
    try:
        conn.read_only = True
        name, role, host, port = conn.execute(
            "SELECT current_database(), current_user, coalesce(inet_server_addr()::text, 'local socket'), "
            "inet_server_port()").fetchone()
        try:
            check_database_name(name)
        except RuntimeError as error:
            raise AcceptanceSourceError("ACCEPTANCE_DB_GUARD", str(error)) from error
        return conn, dict(name=name, role=role, host=host, port=port)
    except BaseException:
        conn.close()
        raise


def _rows(conn, sql, params):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        names = [c.name for c in cur.description]
        return [dict(zip(names, r)) for r in cur.fetchall()]


def fetch_daily_rows(conn, dataset_codes, day=None):
    """Daily observation rows (tidal peaks and 07h) with the ec_unified.csv columns."""
    return _rows(conn, DAILY_ROWS_SQL, (list(dataset_codes), day, day))


def fetch_corrected_labels(conn, dataset_codes, day=None):
    return _rows(conn, LABEL_SQL, (list(dataset_codes), day, day))


def fetch_datasets(conn, dataset_codes):
    return _rows(conn, DATASET_SQL, (list(dataset_codes),))


def fetch_network_versions(conn):
    return _rows(conn, "SELECT code AS network_code, sha256, row_count AS n_segments "
                       "FROM dss_reference.v_acceptance_source_versions WHERE version_kind = 'NETWORK' "
                       "ORDER BY version_id", ())


def _text(value):
    if value is None:
        return ""
    if isinstance(value, Decimal):
        return str(int(value)) if value == value.to_integral_value() else format(value.normalize(), "f")
    return str(value)


def location_row_from_db(row: dict) -> dict:
    """One v_daily_anchor_location_v4 row in the station_location file shape read by daily_anchors.

    Daily-use gate (migration 49): a location whose research_use does not allow a daily anchor (neither
    DAILY_ANCHOR_RESEARCH nor the STRICT rule) gets anchor_eligibility NONE, so it can never anchor; the
    reason is kept in daily_use_blocked."""
    lat, lon = row.get("lat"), row.get("lon")
    out = dict(
        location_id=row["location_id"], canonical_station=row["canonical_station"],
        scope_source_ids=";".join(row.get("scope_source_ids") or ()),
        scope_station_ids=";".join(row.get("scope_station_ids") or ()),
        scope_aggregations=";".join(row.get("scope_aggregations") or ()),
        lat=_text(lat), lon=_text(lon), location_kind=_text(row.get("location_kind")),
        coordinate_quality=_text(row.get("coordinate_quality")), uncertainty_m=_text(row.get("uncertainty_m")),
        uncertainty_basis=_text(row.get("uncertainty_basis")),
        review_state=REVIEW_STATE_TO_FILE.get(row.get("review_state"), _text(row.get("review_state"))),
        link_status=LINK_STATUS_TO_FILE.get(row.get("link_status"), _text(row.get("link_status"))),
        link_evidence=_text(row.get("link_evidence")), anchor_eligibility=_text(row.get("anchor_eligibility")),
        evidence=_text(row.get("evidence")), reason=_text(row.get("reason")),
        constraints=_text(row.get("constraints")), supersedes=";".join(row.get("supersedes") or ()),
        research_use=_text(row.get("research_use")), route_condition=_text(row.get("route_condition")),
        resolved_route_code=_text(row.get("resolved_route_code")), location_version=row.get("location_version"),
        location_dataset_code=row.get("location_dataset_code"), daily_use_blocked=None,
        coordinate=[float(lon), float(lat)] if lat is not None and lon is not None else None)
    if not (row.get("daily_strict_ok") or row.get("daily_research_ok")):
        out["daily_use_blocked"] = row.get("daily_exclusion_reason") or "NOT_DAILY_ANCHOR_USE"
        out["anchor_eligibility"] = "NONE"
    return out


def fetch_locations(conn):
    raw = _rows(conn, LOCATION_SQL, ())
    return [location_row_from_db(r) for r in raw], raw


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
                     "observations.", superseded_by="/api/v1/acceptance/daily-anchors (migration 49)",
                features=features)


def fetch_daily_anchors(conn, day: str, value_type: str, route: str | None, policy: str) -> dict:
    """Anchors of v_daily_anchor_v4 (migration 49): research_use and resolved route, daily types only."""
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day or ""):
        raise ValueError("date must be YYYY-MM-DD")
    if value_type not in DAILY_VALUE_TYPES:
        raise ValueError(f"type must be one of {list(DAILY_VALUE_TYPES)}")
    if policy not in VIEWS:
        raise ValueError("policy must be STRICT or RESEARCH")
    if route is not None and not re.fullmatch(r"[A-Za-z0-9_]{1,64}", route):
        raise ValueError("route must be an identifier")
    rows = _rows(conn, ANCHOR_V4_SQL, (policy, day, value_type, route, route))
    features = [dict(type="Feature", geometry=dict(type="Point", coordinates=[r.pop("lon"), r.pop("lat")]),
                     properties=r) for r in rows]
    return dict(type="FeatureCollection", policy=policy, date=day, value_type=value_type, route=route,
                data_source="POSTGRES_ACCEPTANCE", view="dss_reference.v_daily_anchor_v4",
                label_rule="LEGACY_MAX_AM_PM",
                note="Anchors are station observations at reviewed locations whose research_use allows a daily "
                     "anchor; routes are resolved_route_code. Values between anchors are not observations.",
                features=features)
