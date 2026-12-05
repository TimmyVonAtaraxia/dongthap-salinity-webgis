"""Read-only API endpoints for the daily meteorology ETL schema (meteo_etl)."""
import os
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Response
from starlette.concurrency import run_in_threadpool

from backend.auth.current_user import AuthenticatedUser, require_role
from backend.auth.roles import Role
from backend.repositories import meteo_etl as repo

StationCode = Annotated[str, Path(pattern=r'^[A-Z0-9_]{2,64}$')]
StationFilter = Annotated[str | None, Query(pattern=r'^[A-Z0-9_]{2,64}$')]
DaysWindow = Annotated[int, Query(ge=1, le=365)]

staff_only = [Depends(require_role(Role.FIELD_STAFF, Role.INSPECTOR))]

router = APIRouter(
    prefix='/meteo',
    tags=['Khí tượng ETL (chỉ đọc)'],
    dependencies=staff_only,
)


def _require_postgres_mode():
    if os.getenv('WEBGIS_RESEARCH_MODE', 'snapshot').lower() != 'postgres':
        raise HTTPException(
            503,
            'Pipeline khí tượng meteo_etl chỉ khả dụng ở chế độ cơ sở dữ liệu PostgreSQL.',
        )


def _no_store(response: Response):
    response.headers['Cache-Control'] = 'private, no-store'


@router.get('/freshness')
async def freshness(
    response: Response,
    user: AuthenticatedUser = Depends(require_role(Role.FIELD_STAFF, Role.INSPECTOR)),
):
    del user
    _no_store(response)
    _require_postgres_mode()
    try:
        return await run_in_threadpool(repo.freshness_summary)
    except repo.MeteoEtlUnavailableError as exc:
        raise HTTPException(503, str(exc)) from exc


@router.get('/stations/{station_code}/daily')
async def station_daily(
    station_code: StationCode,
    response: Response,
    days: DaysWindow = 30,
    user: AuthenticatedUser = Depends(require_role(Role.FIELD_STAFF, Role.INSPECTOR)),
):
    del user
    _no_store(response)
    _require_postgres_mode()
    try:
        return await run_in_threadpool(repo.station_daily, station_code, days)
    except repo.MeteoStationNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except repo.MeteoEtlUnavailableError as exc:
        raise HTTPException(503, str(exc)) from exc


@router.get('/bias-audit')
async def bias_audit(
    response: Response,
    station_code: StationFilter = None,
    user: AuthenticatedUser = Depends(require_role(Role.FIELD_STAFF, Role.INSPECTOR)),
):
    del user
    _no_store(response)
    _require_postgres_mode()
    try:
        return await run_in_threadpool(repo.bias_audit, station_code)
    except repo.MeteoStationNotFoundError as exc:
        raise HTTPException(404, str(exc)) from exc
    except repo.MeteoEtlUnavailableError as exc:
        raise HTTPException(503, str(exc)) from exc
