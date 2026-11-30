"""Read-only anchor endpoint for the acceptance database (branch research/db-acceptance only).

Not registered in backend/main.py. A test app can mount it with
app.include_router(router, prefix="/api/v1"). The connection must point to dongthap_gis_acc
with the reader role; settings come from the standard libpq PG* variables of the process.
"""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query

from backend.repositories import acceptance as repo

router = APIRouter(prefix="/acceptance", tags=["Acceptance DB (research)"])
ValueType = Literal["sample", "at_07h", "tidal_peak_am", "tidal_peak_pm", "max_to_morning", "daily_max_2peaks"]


def acceptance_connection():
    import psycopg

    with psycopg.connect("", autocommit=False, application_name="webgis_acc_api") as conn:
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
