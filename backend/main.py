from contextlib import asynccontextmanager
import logging
import os
from datetime import date
from typing import Annotated
from backend.research import router as research_router
from backend.api.workspace import router as workspace_router
from backend.api.multivariate import router as multivariate_router
from backend.api.daily import router as daily_router
from backend.api.hydro import router as hydro_router
from backend.api.dss_storage import multivariate_history_router
from backend.api.gate_screening import router as gate_screening_router
from backend.api.forecast_issues import router as forecast_issues_router
from backend.api.field_measurements import router as field_measurements_router
from backend.api.auth import router as auth_router
from backend.api.models import router as models_router
from backend.api.acceptance import router as acceptance_router
from backend.api.meteo_etl import router as meteo_etl_router
from backend.services.workspace import WorkspaceError
from backend.repositories import web_files, multivariate_inputs
from backend.paths import DATA_ROOT, REPO_ROOT
from backend.repositories.salinity_warehouse import SalinityWarehouseUnavailable
from starlette.concurrency import run_in_threadpool
from backend.api.gate_review import router as gate_review_router
from backend.intake import router as intake_router
from backend.auth.current_user import require_role
from backend.auth.roles import Role

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware
from backend.security import SecurityMiddleware

from backend.database import DatasetNotFound, Repository, SiteNotFound
from backend.schemas import (
    DatasetCollection, ECHistory, Health, HistoryFilters, ObservationKind,
    QualityFlag, StationCollection, StationFeature, StationProperties,
)

logger = logging.getLogger("webgis.api")


@asynccontextmanager
async def lifespan(app):
    from backend.domain.multivariate_ec import warmup_models
    from backend.database import open_read_pool, close_read_pool
    from backend.repositories.dss_storage import open_write_pool, close_write_pool, close_auth_read_pool
    from backend.services import scrape_scheduler
    try:
        failures = warmup_models()
        if failures:
            logger.warning('Multivariate model warmup unavailable: %s', failures)
        if os.getenv('WEBGIS_RESEARCH_MODE', 'snapshot').lower() == 'postgres':
            open_read_pool()
        if os.getenv('WEBGIS_DSS_WRITES_ENABLED', '').lower() == 'true' and os.getenv('DSS_PGUSER'):
            open_write_pool()
        if os.getenv('WEBGIS_SCHEDULER_ENABLED', '').lower() == 'true':
            scrape_scheduler.start_scheduler()
        yield
    finally:
        await scrape_scheduler.stop_scheduler()
        close_auth_read_pool()
        close_write_pool()
        close_read_pool()


app = FastAPI(
    lifespan=lifespan,
    title="Con Nước Sông Tiền — API dữ liệu lịch sử",
    version="0.1.0",
    description=(
        "Đọc trạm và EC từ PostgreSQL/PostGIS. Đơn vị mS/m; giữ cờ chất lượng nguồn. "
        "Chọn rõ snapshot bằng dataset_code khi đọc lịch sử."
    ),
)
# multivariate_inputs.py is checksummed as frozen evidence, so its folders are redirected here instead of edited
if DATA_ROOT != REPO_ROOT:
    for _name in ('CANONICAL', 'EXTERNAL', 'MYTHUAN_EXTERNAL'):
        setattr(multivariate_inputs, _name, DATA_ROOT / getattr(multivariate_inputs, _name).relative_to(REPO_ROOT))
    multivariate_inputs.ROOT = DATA_ROOT


@app.middleware('http')
async def postgres_data_only(request: Request, call_next):
    """The web's data is a copy of what PostgreSQL holds; refresh it, and refuse to answer if it cannot be checked."""
    if os.getenv('WEBGIS_DATA_ROOT') and request.url.path.startswith('/api/'):
        try:
            await run_in_threadpool(web_files.ensure_current)
        except Exception as exc:
            logger.warning('PostgreSQL data refresh failed: %s', type(exc).__name__)
            return JSONResponse({'detail': 'Cơ sở dữ liệu PostgreSQL chưa sẵn sàng.'}, status_code=503)
    return await call_next(request)


app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        origin.strip() for origin in os.getenv(
            "WEBGIS_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173,http://localhost:4173,http://127.0.0.1:4173"
        ).split(",") if origin.strip()
    ],
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Accept", "Content-Type", "Authorization"],
)
app.include_router(research_router)
app.include_router(workspace_router, prefix='/api/v1/workspace', tags=['Workspace'])
app.include_router(multivariate_router, prefix='/api/v1', tags=['Multivariate'])
app.include_router(daily_router, prefix='/api/v1')
app.include_router(hydro_router, prefix='/api/v1')
app.include_router(gate_review_router, prefix='/api/v1')
app.include_router(multivariate_history_router, prefix='/api/v1')
app.include_router(gate_screening_router, prefix='/api/v1')
app.include_router(forecast_issues_router, prefix='/api/v1')
app.include_router(field_measurements_router, prefix='/api/v1')
app.include_router(auth_router, prefix='/api/v1')
app.include_router(models_router, prefix='/api/v1')
# Acceptance branch only: read-only endpoints over dongthap_gis_acc (WP C, migration 49).
app.include_router(acceptance_router, prefix='/api/v1')
app.include_router(meteo_etl_router, prefix='/api/v1')
app.include_router(intake_router, prefix='/api/v1/workspace')
app.include_router(intake_router, prefix='/api/v1/research')
app.add_middleware(SecurityMiddleware)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=[value.strip() for value in os.getenv(
    'WEBGIS_ALLOWED_HOSTS', 'localhost,127.0.0.1,[::1],testserver').split(',') if value.strip()])
app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=5)


@app.exception_handler(SalinityWarehouseUnavailable)
async def warehouse_error(request: Request, exc: SalinityWarehouseUnavailable):
    logger.error('Salinity warehouse unavailable: %s', exc)
    return JSONResponse(status_code=503, content={'detail': 'Cơ sở dữ liệu PostgreSQL chưa sẵn sàng.'})


@app.exception_handler(WorkspaceError)
async def workspace_error(request: Request, exc: WorkspaceError):
    return JSONResponse(status_code=exc.status_code, content={'detail': exc.detail})


@app.get('/api/v1/app-health')
def app_health():
    return {'status': 'ok', 'research_mode': os.getenv('WEBGIS_RESEARCH_MODE', 'snapshot'),
            'database_checked': False}


@app.get('/api/v1/ready')
def readiness():
    """Container readiness checks PostgreSQL only when it is a required source."""
    mode = os.getenv('WEBGIS_RESEARCH_MODE', 'snapshot').lower()
    if mode == 'postgres':
        Repository().health()
    return {'status': 'ok', 'research_mode': mode, 'database_checked': mode == 'postgres'}

def get_repository() -> Repository:
    return Repository()


Repo = Annotated[Repository, Depends(get_repository)]
SiteCode = Annotated[str, Path(min_length=1, max_length=64)]


@app.exception_handler(SiteNotFound)
async def site_not_found(request: Request, exc: SiteNotFound):
    return JSONResponse(status_code=404, content={"detail": {
        "code": "SITE_NOT_FOUND", "message": "Không tìm thấy trạm trong dữ liệu thật."
    }})


@app.exception_handler(DatasetNotFound)
async def dataset_not_found(request: Request, exc: DatasetNotFound):
    return JSONResponse(status_code=404, content={"detail": {
        "code": "DATASET_NOT_FOUND",
        "message": "Bộ dữ liệu không có quan trắc EC của trạm này; xem endpoint datasets."
    }})


@app.exception_handler(psycopg.Error)
async def database_error(request: Request, exc: psycopg.Error):
    logger.error("Database error: %s; SQLSTATE=%s", type(exc).__name__, exc.sqlstate or "unknown")
    if exc.sqlstate in {"42P01", "42703", "42883"}:
        code, message = "DB_SCHEMA_MISMATCH", "Schema hoặc PostGIS chưa khớp với API."
    elif exc.sqlstate == "42501":
        code, message = "DB_PERMISSION_DENIED", "Tài khoản PostgreSQL thiếu quyền đọc dữ liệu."
    else:
        code, message = "DATABASE_ERROR", "Không đọc được PostgreSQL; kiểm tra kết nối và tài khoản."
    return JSONResponse(status_code=503, content={"detail": {"code": code, "message": message}})


@app.get("/api/v1/health", response_model=Health, tags=["Kiểm tra"])
def health(repo: Repo):
    return repo.health()


@app.get("/api/v1/stations", response_model=StationCollection, tags=["Trạm"])
def stations(repo: Repo):
    features = [
        StationFeature(
            id=row["site_code"], geometry=row["geometry"],
            properties=StationProperties(**row),
        )
        for row in repo.stations()
    ]
    return StationCollection(features=features, count=len(features))


@app.get("/api/v1/stations/{site_code}/datasets", response_model=DatasetCollection, tags=["EC"])
def datasets(site_code: SiteCode, repo: Repo):
    return DatasetCollection(site_code=site_code, items=repo.datasets(site_code))


@app.get("/api/v1/stations/{site_code}/observations", response_model=ECHistory, tags=["EC"],
         dependencies=[Depends(require_role(Role.FIELD_STAFF, Role.INSPECTOR))])
def observations(
    site_code: SiteCode,
    repo: Repo,
    dataset_code: Annotated[str, Query(min_length=1, max_length=96)],
    date_from: Annotated[date | None, Query(description="Ngày bắt đầu theo giờ Việt Nam, YYYY-MM-DD.")] = None,
    date_to: Annotated[date | None, Query(description="Ngày kết thúc, tính cả ngày theo giờ Việt Nam.")] = None,
    quality_flag: QualityFlag | None = None,
    observed_or_estimated: ObservationKind | None = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
):
    if date_from is not None and date_to is not None and date_from > date_to:
        raise HTTPException(status_code=422, detail="date_from phải nhỏ hơn hoặc bằng date_to.")
    if date_to == date.max:
        raise HTTPException(status_code=422, detail="date_to phải trước ngày 9999-12-31.")
    result = repo.history(
        site_code=site_code, dataset_code=dataset_code,
        date_from=date_from, date_to=date_to, quality_flag=quality_flag,
        observed_or_estimated=observed_or_estimated, limit=limit, offset=offset,
    )
    return ECHistory(
        site_code=site_code,
        dataset=result["dataset"],
        filters=HistoryFilters(
            date_from=date_from, date_to=date_to,
            quality_flag=quality_flag, observed_or_estimated=observed_or_estimated,
        ),
        total=result["total"], limit=limit, offset=offset,
        has_more=offset + len(result["items"]) < result["total"],
        items=result["items"],
    )
