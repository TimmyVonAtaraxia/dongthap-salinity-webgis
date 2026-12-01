"""Read-only anchor endpoints for the acceptance database (acceptance branch only).

Registered in backend/main.py under /api/v1 on the acceptance branch. /acceptance/anchors keeps the
views of migration 44 (WP C); /acceptance/daily-anchors reads v_daily_anchor_v4 (migration 49: research_use,
resolved route, daily types only). The connection must point to dongthap_gis_acc with the reader role;
settings come from the standard libpq PG* variables of the process, or WEBGIS_ACC_DSN when it is set.
"""
import os
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from backend.repositories import acceptance as repo

router = APIRouter(prefix="/acceptance", tags=["Acceptance DB (research)"])
ValueType = Literal["sample", "at_07h", "tidal_peak_am", "tidal_peak_pm", "max_to_morning", "daily_max_2peaks"]
DailyValueType = Literal["at_07h", "tidal_peak_am", "tidal_peak_pm", "daily_max_2peaks"]


def acceptance_connection():
    import psycopg

    try:
        conn = psycopg.connect(os.environ.get("WEBGIS_ACC_DSN", ""), autocommit=False,
                               application_name="webgis_acc_api", connect_timeout=5)
    except psycopg.Error as error:
        raise HTTPException(503, dict(code="ACCEPTANCE_DB_UNAVAILABLE", data_source="POSTGRES_ACCEPTANCE",
                                      fallback="NONE", message=type(error).__name__)) from error
    with conn:
        conn.read_only = True
        repo.check_database_name(conn.execute("SELECT current_database()").fetchone()[0])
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
