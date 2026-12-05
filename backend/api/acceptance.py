"""Read-only anchor endpoints for the acceptance database (acceptance branch only).

Registered in backend/main.py under /api/v1 on the acceptance branch. /acceptance/anchors keeps the
views of migration 44 (WP C); /acceptance/daily-anchors reads v_daily_anchor_v4 (migration 49: research_use,
resolved route, daily types only). The connection must point to dongthap_gis_acc with the reader role;
the connection comes from WEBGIS_ACC_DSN only (no fallback to PG* variables).
"""
import os
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from backend.repositories import acceptance as repo

router = APIRouter(prefix="/acceptance", tags=["Acceptance DB (research)"])
ValueType = Literal["sample", "at_07h", "tidal_peak_am", "tidal_peak_pm", "max_to_morning", "daily_max_2peaks"]
DailyValueType = Literal["at_07h", "tidal_peak_am", "tidal_peak_pm", "daily_max_2peaks"]


def _unavailable(code, message):
    return HTTPException(503, dict(code=code, data_source="POSTGRES_ACCEPTANCE", fallback="NONE", message=message))


def acceptance_connection():
    import psycopg

    dsn = os.environ.get("WEBGIS_ACC_DSN", "").strip()
    if not dsn:  # an empty DSN would silently connect with the PG* variables of the main database
        raise _unavailable("ACCEPTANCE_DB_NOT_CONFIGURED", "WEBGIS_ACC_DSN is required.")
    try:
        conn = psycopg.connect(dsn, autocommit=False,
                               application_name="webgis_acc_api", connect_timeout=5)
    except psycopg.Error as error:
        raise _unavailable("ACCEPTANCE_DB_UNAVAILABLE", type(error).__name__) from error
    with conn:
        conn.read_only = True
        try:
            repo.check_database_name(conn.execute("SELECT current_database()").fetchone()[0])
        except RuntimeError as error:
            raise _unavailable("ACCEPTANCE_DB_GUARD", str(error)) from error
        conn.rollback()
        yield conn


@router.get("/anchors")
def anchors(conn: Annotated[object, Depends(acceptance_connection)],
            date: Annotated[str, Query(pattern=r"^\d{4}-\d{2}-\d{2}$")],
            value_type: Annotated[ValueType, Query(alias="type")],
            route: Annotated[str | None, Query(pattern=r"^[A-Za-z0-9_]{1,64}$")] = None,
            policy: Literal["STRICT", "RESEARCH"] = "STRICT"):
    try:
        return repo.fetch_anchors(conn, date, value_type, route, policy)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/daily-anchors")
def daily_anchors(conn: Annotated[object, Depends(acceptance_connection)],
                  date: Annotated[str, Query(pattern=r"^\d{4}-\d{2}-\d{2}$")],
                  value_type: Annotated[DailyValueType, Query(alias="type")],
                  route: Annotated[str | None, Query(pattern=r"^[A-Za-z0-9_]{1,64}$")] = None,
                  policy: Literal["STRICT", "RESEARCH"] = "STRICT"):
    try:
        return repo.fetch_daily_anchors(conn, date, value_type, route, policy)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
