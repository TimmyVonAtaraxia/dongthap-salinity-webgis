"""HTTP adapter for the research station catalogue. Rights are decided here and in the service, never in the browser."""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from backend.auth.current_user import AuthenticatedUser, read_optional_user, require_role
from backend.auth.roles import Role
from backend.repositories import salinity_warehouse
from backend.services import data_explorer, intraday_forecast, live_bulletins, map_factors, research_forecast, station_page, tien_river_analysis
from backend.services import canal_salinity, map_drawer, model_vs_observed
from backend.services import station_research as research

router = APIRouter(prefix='/station-research', tags=['Danh mục trạm nghiên cứu'])
INTERNAL_ROLES = (Role.FIELD_STAFF, Role.INSPECTOR)
Day = Annotated[str, Query(pattern=r'^\d{4}-\d{2}-\d{2}$')]
Text = Annotated[str | None, Query(max_length=160)]


def internal_access(response: Response, user: AuthenticatedUser | None = Depends(read_optional_user)) -> bool:
    response.headers['Cache-Control'] = 'private, no-store'
    return user is not None and user.role in INTERNAL_ROLES


Internal = Annotated[bool, Depends(internal_access)]
StaffOnly = Annotated[AuthenticatedUser, Depends(require_role(*INTERNAL_ROLES))]
InspectorOnly = Annotated[AuthenticatedUser, Depends(require_role(Role.INSPECTOR))]


@router.get('/catalog')
def catalog(internal: Internal):
    return research.catalog(internal)


@router.get('/stations/{station_id}/observations')
def observations(station_id: str, internal: Internal, source: Text = None, parameter: Text = None, statistic: Text = None,
                 date_from: Day | None = None, date_to: Day | None = None, depth_m: Annotated[float | None, Query(ge=0, allow_inf_nan=False)] = None,
                 quality: Text = None, offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=20000)] = 500):
    return research.history(station_id, internal, source, parameter, statistic, date_from, date_to, depth_m, quality, offset, limit)


VarList = Annotated[str, Query(max_length=400)]
# keep in step with station_page.SALINITY_ROWS (staging-supplement statistics are internal-only series)
Statistic = Literal['at_07h', 'daily_max', 'bulletin_max', 'app_daily_max', 'period_max', 'campaign_sample', 'app_instant', 'sampled_daily_max']
TrendStatistic = Literal['at_07h', 'daily_max', 'bulletin_max', 'app_daily_max']   # Sông Tiền analysis
Resolution = Literal['auto', 'hour', 'day', 'week', 'month']


@router.get('/stations/{station_id}/page')
def station_page_info(station_id: str, internal: Internal):
    return station_page.page(station_id, internal)


@router.get('/stations/{station_id}/app-evaluation')
def app_evaluation(station_id: str, internal: Internal):
    return research.app_evaluation(station_id, internal)


@router.get('/stations/{station_id}/latest')
def station_page_latest(station_id: str, internal: Internal):
    return station_page.latest(station_id, internal)


@router.get('/stations/{station_id}/forecast7')
def station_forecast7(station_id: str, internal: Internal):
    return map_drawer.forecast7(station_id, internal)


@router.get('/tide-mouths')
def tide_mouths(internal: Internal):
    return map_drawer.tide_mouths(internal)


@router.get('/stations/{station_id}/model-vs-observed')
def station_model_vs_observed(station_id: str, internal: Internal, kind: Literal['h07', 'peak2', 'morning'] = 'h07',
                              h: Annotated[int, Query(ge=1, le=7)] = 1,
                              date_from: Annotated[Day | None, Query(alias='from')] = None,
                              date_to: Annotated[Day | None, Query(alias='to')] = None):
    return model_vs_observed.compare(station_id, kind, h, str(date_from) if date_from else None,
                                     str(date_to) if date_to else None, internal)


@router.get('/stations/{station_id}/intraday-forecast')
def station_intraday_forecast(station_id: str, day: str | None = None):
    return intraday_forecast.intraday_curve(station_id, day)


@router.get('/stations/{station_id}/series')
def station_page_series(station_id: str, internal: Internal, date_from: Day, date_to: Day, vars: VarList = 'salinity',
                        resolution: Resolution = 'auto', statistic: Statistic = 'at_07h'):
    return station_page.series(station_id, internal, vars, date_from, date_to, resolution, statistic)


@router.get('/stations/{station_id}/series.csv')
def station_page_csv(station_id: str, internal: Internal, staff: StaffOnly, date_from: Day, date_to: Day, vars: VarList = 'salinity',
                     resolution: Resolution = 'auto', statistic: Statistic = 'at_07h'):
    result = station_page.series(station_id, internal, vars, date_from, date_to, resolution, statistic)
    name = station_page.csv_filename(station_id, date_from, date_to, result['resolution'])
    salinity_warehouse.audit_access(staff.username, 'EXPORT_CSV', 'dss_reference.salinity_daily_obs', f'{station_id}:{date_from}:{date_to}')
    return Response(station_page.series_csv(result, internal), media_type='text/csv; charset=utf-8',
                    headers={'Content-Disposition': f'attachment; filename="{name}"', 'Cache-Control': 'private, no-store'})


ContinuousResolution = Literal['day', 'week', 'month']


@router.get('/stations/{station_id}/continuous-dataset')
def station_continuous_dataset(
    station_id: str,
    internal: Internal,
    date_from: Day | None = None,
    date_to: Day | None = None,
    resolution: ContinuousResolution = 'day',
    statistic: Statistic = 'at_07h',
):
    return station_page.continuous_dataset(station_id, internal, date_from, date_to, resolution, statistic)


@router.get('/stations/{station_id}/continuous-dataset.csv')
def station_continuous_csv(
    station_id: str,
    internal: Internal,
    staff: StaffOnly,
    date_from: Day | None = None,
    date_to: Day | None = None,
    resolution: ContinuousResolution = 'day',
    statistic: Statistic = 'at_07h',
):
    result = station_page.continuous_dataset(station_id, internal, date_from, date_to, resolution, statistic)
    name = f"{station_id}_{result['date_from']}_{result['date_to']}_{result['resolution']}_continuous.csv"
    salinity_warehouse.audit_access(staff.username, 'EXPORT_CSV', 'dss_reference.salinity_daily_obs', f"{station_id}:{result['date_from']}:{result['date_to']}")
    return Response(
        station_page.continuous_dataset_csv_bytes(result),
        media_type='text/csv; charset=utf-8',
        headers={'Content-Disposition': f'attachment; filename="{name}"', 'Cache-Control': 'private, no-store'},
    )


@router.get('/series')
def series_catalog(internal: Internal):
    return research.series_catalog(internal)


@router.get('/series/{series_id}')
def series_data(series_id: str, internal: Internal, date_from: Day | None = None, date_to: Day | None = None,
                max_points: Annotated[int, Query(ge=2, le=20000)] = 6000):
    return research.series_data(series_id, internal, date_from, date_to, max_points)


@router.get('/sources')
def sources():
    return research.sources()


@router.get('/surveys')
def surveys():
    return research.surveys()


@router.get('/points')
def points():
    return research.points()


@router.get('/benchmark')
def benchmark():                    # aggregate leave-one-station-out errors only; no observed or estimated value
    return research.benchmark()


@router.get('/forecast/summary')
def forecast_summary(internal: Internal):
    return research_forecast.summary(internal)


@router.get('/forecast/series')
def forecast_series(internal: Internal, station_id: Annotated[str, Query(max_length=160)], config: Annotated[str, Query(pattern=r'^[GM]\d$')],
                    model: Annotated[str, Query(pattern=r'^(RF|MLP)$')], h: Literal['1', '3', '7'],
                    target_type: Literal['h07', 'peak2', 'morning'] | None = None,
                    variant: Literal['all', 'S1', 'S2'] | None = None):
    return research_forecast.series(station_id, config, model, int(h), internal, target_type, variant)


@router.get('/forecast/quality')
def forecast_quality(station_id: Text = None, target_type: Literal['h07', 'peak2', 'morning'] | None = None,
                     config: Annotated[str | None, Query(pattern=r'^M[1-5]$')] = None,
                     model: Literal['RF', 'MLP'] | None = None, h: Literal['1', '3', '7'] | None = None,
                     variant: Literal['all', 'S1', 'S2'] | None = None):
    return research_forecast.quality(station_id, target_type, config, model, int(h) if h else None, variant)


@router.get('/forecast/future')
def forecast_future(internal: Internal):
    return research_forecast.future(internal)


@router.get('/expanded/dates')
def expanded_dates(observation_type: str = 'daily_max_2peaks', subset: str = 'all'):
    return research.expanded_dates(observation_type, subset)


@router.get('/expanded/frame')
def expanded_frame(date: str, internal: Internal, observation_type: str = 'daily_max_2peaks', method: str = 'linear', subset: str = 'all',
                   open_below_ec: Annotated[float, Query(ge=0, allow_inf_nan=False)] = 120.0,
                   close_above_ec: Annotated[float, Query(gt=0, allow_inf_nan=False)] = 150.0):
    return research.expanded_frame(date, observation_type, method, subset, internal, open_below_ec, close_above_ec)

@router.get('/map/dates')
def map_dates(observation_type: str = 'daily_max_2peaks', config: str = 'M1', model: str = 'RF', h: int = 1, basis: str = 'combined', reference_date: Day | None = None):
    return research.map_dates(observation_type, config, model, h, basis, reference_date)


@router.get('/map/training')
def map_training(observation_type: str = 'at_07h', model: Literal['RF','MLP'] = 'RF'):
    from backend.services import trained_daily
    return trained_daily.summary(research.MODEL_TARGET.get(observation_type), model, 7)


@router.get('/map/frame')
def map_frame(date: Day, internal: Internal, observation_type: str = 'daily_max_2peaks', basis: str = 'combined',
              config: str = 'M1', model: str = 'RF', h: int = 1, method: str = 'linear',
              open_below_ec: Annotated[float, Query(ge=0, allow_inf_nan=False)] = 120.0,
              close_above_ec: Annotated[float, Query(gt=0, allow_inf_nan=False)] = 150.0, reference_date: Day | None = None):
    return research.map_frame(date, observation_type, basis, config, model, h, method, internal, open_below_ec, close_above_ec, reference_date)

@router.get('/map/canal-network')
def canal_network():
    return canal_salinity.geometry()


@router.get('/map/canals')
def canal_values(date: Day, internal: Internal):
    return canal_salinity.for_day(date, internal)


@router.get('/map/raster')
def canal_raster_png(
    date: Day,
    internal: Internal,
    open_below_g_l: Annotated[float, Query(ge=0.0, allow_inf_nan=False)] = 1.0,
    close_above_g_l: Annotated[float, Query(gt=0.0, allow_inf_nan=False)] = 4.0,
    mode: Literal['threshold', 'continuous'] = 'threshold',
):
    if close_above_g_l <= open_below_g_l:
        raise HTTPException(status_code=422, detail='Ngưỡng close_above_g_l phải lớn hơn open_below_g_l.')
    png_bytes, meta = canal_salinity.render_raster_png(date, internal, open_below_g_l, close_above_g_l, mode)
    return Response(
        content=png_bytes,
        media_type='image/png',
        headers={
            'X-Raster-BBox-4326': ','.join(str(v) for v in meta['bbox_4326']),
            'X-Raster-BBox-3857': ','.join(str(v) for v in meta['bbox_3857']),
            'Cache-Control': 'private, max-age=300',
        },
    )


@router.get('/map/raster-meta')
def canal_raster_meta(
    date: Day,
    internal: Internal,
    open_below_g_l: Annotated[float, Query(ge=0.0, allow_inf_nan=False)] = 1.0,
    close_above_g_l: Annotated[float, Query(gt=0.0, allow_inf_nan=False)] = 4.0,
    mode: Literal['threshold', 'continuous'] = 'threshold',
):
    if close_above_g_l <= open_below_g_l:
        raise HTTPException(status_code=422, detail='Ngưỡng close_above_g_l phải lớn hơn open_below_g_l.')
    _, meta = canal_salinity.render_raster_png(date, internal, open_below_g_l, close_above_g_l, mode)
    meta['image_url'] = (
        f'/api/v1/workspace/station-research/map/raster?date={date}'
        f'&open_below_g_l={open_below_g_l}&close_above_g_l={close_above_g_l}&mode={mode}'
    )
    meta['legend'] = [
        {'level': 'safe', 'label': f'Dưới {open_below_g_l:g} g/L', 'color': '#22c55e'},
        {'level': 'caution', 'label': f'{open_below_g_l:g} đến {close_above_g_l:g} g/L', 'color': '#f59e0b'},
        {'level': 'risk', 'label': f'Từ {close_above_g_l:g} g/L', 'color': '#ef4444'},
    ]
    return meta


@router.get('/map/factors')
def map_factors_view(station_id: Annotated[str, Query(max_length=80)], date: Day, internal: Internal, config: str = 'M3',
                     h: int = 1, observation_type: str = 'daily_max_2peaks'):
    return map_factors.factors(station_id, date, config, h, observation_type, internal)

@router.get('/map/feature')
def map_feature(feature: Annotated[str, Query(max_length=20)], date: Day, internal: Internal):
    return map_factors.feature_day(feature, date, internal)


@router.get('/map/meteo-day')
def map_meteo_day(date: Day, response: Response):
    response.headers['Cache-Control'] = 'private, no-store'
    return map_factors.meteo_day_overlay(date)


@router.get('/map/compare')
def map_compare(station_id: Annotated[str, Query(max_length=80)], internal: Internal,
                observation_type: str = 'daily_max_2peaks', config: str = 'M1', model: str = 'RF', h: int = 1):
    return research.compare(station_id, observation_type, config, model, h, internal)


@router.get('/tien-analysis/monthly-trends')
def tien_monthly_trends(
    internal: Internal,
    _staff: StaffOnly,
    year: Annotated[str, Query(pattern=r'^(all|\d{4})$')] = 'all',
    statistic: TrendStatistic = 'at_07h',
):
    return tien_river_analysis.monthly_trends(internal, year, statistic)


@router.get('/tien-analysis/longitudinal-profile')
def tien_longitudinal_profile(
    internal: Internal,
    _staff: StaffOnly,
    year: Annotated[str, Query(pattern=r'^(all|\d{4})$')] = '2025',
    month: Annotated[int, Query(ge=1, le=12)] = 3,
    metric: Literal['max', 'avg'] = 'max',
    statistic: TrendStatistic = 'at_07h',
):
    return tien_river_analysis.longitudinal_profile(internal, year, month, metric, statistic)


RowFilter = Literal['all', 'observed_only', 'ge_1gl', 'ge_4gl']
StationList = Annotated[str | None, Query(max_length=800)]


@router.get('/data-explorer/catalog')
def data_explorer_catalog(internal: Internal, _staff: StaffOnly):
    return data_explorer.catalog(internal)


@router.get('/data-explorer/query')
def data_explorer_query(
    internal: Internal,
    _staff: StaffOnly,
    stations: StationList = None,
    date_from: Day | None = None,
    date_to: Day | None = None,
    resolution: ContinuousResolution = 'day',
    statistic: Statistic = 'at_07h',
    row_filter: RowFilter = 'all',
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
):
    return data_explorer.query_dataset(internal, stations, date_from, date_to, resolution, statistic, row_filter, limit, offset)


@router.get('/data-explorer/export.csv')
def data_explorer_export_csv(
    internal: Internal,
    staff: StaffOnly,
    stations: StationList = None,
    date_from: Day | None = None,
    date_to: Day | None = None,
    resolution: ContinuousResolution = 'day',
    statistic: Statistic = 'at_07h',
    row_filter: RowFilter = 'all',
    columns: Annotated[str | None, Query(max_length=2000)] = None,
):
    payload = data_explorer.query_dataset(internal, stations, date_from, date_to, resolution, statistic, row_filter, for_export=True)
    payload = data_explorer.pick_columns(payload, columns)
    name = f"webgis_kho_du_lieu_{payload['date_from']}_{payload['date_to']}_{payload['resolution']}.csv"
    salinity_warehouse.audit_access(staff.username, 'EXPORT_CSV', 'dss_reference.salinity_daily_obs', f"explorer:{payload['date_from']}:{payload['date_to']}:{len(payload['station_ids'])}st")
    return Response(
        data_explorer.export_csv_bytes(payload),
        media_type='text/csv; charset=utf-8',
        headers={'Content-Disposition': f'attachment; filename="{name}"', 'Cache-Control': 'private, no-store'},
    )


@router.get('/data-explorer/export.xlsx')
def data_explorer_export_xlsx(
    internal: Internal,
    staff: StaffOnly,
    stations: StationList = None,
    date_from: Day | None = None,
    date_to: Day | None = None,
    resolution: ContinuousResolution = 'day',
    statistic: Statistic = 'at_07h',
    row_filter: RowFilter = 'all',
    columns: Annotated[str | None, Query(max_length=2000)] = None,
):
    payload = data_explorer.query_dataset(internal, stations, date_from, date_to, resolution, statistic, row_filter, for_export=True)
    payload = data_explorer.pick_columns(payload, columns)
    name = f"webgis_kho_du_lieu_{payload['date_from']}_{payload['date_to']}_{payload['resolution']}.xlsx"
    salinity_warehouse.audit_access(staff.username, 'EXPORT_XLSX', 'dss_reference.salinity_daily_obs', f"explorer:{payload['date_from']}:{payload['date_to']}:{len(payload['station_ids'])}st")
    return Response(
        data_explorer.export_xlsx_bytes(payload),
        media_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        headers={'Content-Disposition': f'attachment; filename="{name}"', 'Cache-Control': 'private, no-store'},
    )


class LiveBulletinSyncRequest(BaseModel):
    since_days: Annotated[int, Field(ge=1, le=90)] = 30
    max_articles: Annotated[int, Field(ge=1, le=30)] = 15


class LiveBulletinPreviewRequest(BaseModel):
    filename: Annotated[str | None, Field(max_length=160)] = None
    content_base64: Annotated[str | None, Field(max_length=7_500_000)] = None
    pasted_text: Annotated[str | None, Field(max_length=200_000)] = None
    report_date: Annotated[str | None, Field(pattern=r'^\d{4}-\d{2}-\d{2}$')] = None


class LiveBulletinCommitRow(BaseModel):
    station: Annotated[str, Field(min_length=2, max_length=64)]
    observation_date: Annotated[str, Field(pattern=r'^\d{4}-\d{2}-\d{2}$')]
    aggregation: Literal['spot_07h', 'tidal_peak_am', 'tidal_peak_pm', 'max_to_morning']
    value_g_l: Annotated[float, Field(ge=0.0, le=45.0)]
    station_label: Annotated[str | None, Field(max_length=120)] = None
    clock_text: Annotated[str | None, Field(max_length=32)] = None


class LiveBulletinCommitRequest(BaseModel):
    rows: Annotated[list[LiveBulletinCommitRow], Field(min_length=1, max_length=500)]
    source_note: Annotated[str, Field(max_length=240)] = ''


@router.get('/live-bulletins/status')
def live_bulletins_status(response: Response, _staff: StaffOnly):
    response.headers['Cache-Control'] = 'private, no-store'
    return live_bulletins.status()


@router.post('/live-bulletins/sync')
async def live_bulletins_sync(body: LiveBulletinSyncRequest, response: Response, staff: InspectorOnly):
    response.headers['Cache-Control'] = 'private, no-store'
    result = await run_in_threadpool(
        live_bulletins.sync_tiengiang,
        since_days=body.since_days,
        max_articles=body.max_articles,
        actor=staff.username,
    )
    salinity_warehouse.audit_access(
        staff.username,
        'SYNC_LIVE_BULLETIN',
        'data/live/ec_live_2026_27.csv',
        f"articles={result['fetched_articles']}:added={result['added_rows']}",
    )
    return result


@router.post('/live-bulletins/preview')
def live_bulletins_preview(body: LiveBulletinPreviewRequest, response: Response, _staff: InspectorOnly):
    response.headers['Cache-Control'] = 'private, no-store'
    return live_bulletins.preview_manual(
        filename=body.filename,
        content_base64=body.content_base64,
        pasted_text=body.pasted_text,
        report_date=body.report_date,
    )


@router.post('/live-bulletins/commit')
def live_bulletins_commit(body: LiveBulletinCommitRequest, response: Response, staff: InspectorOnly):
    response.headers['Cache-Control'] = 'private, no-store'
    result = live_bulletins.commit_manual(
        [row.model_dump() for row in body.rows],
        source_note=body.source_note,
        actor=staff.username,
    )
    salinity_warehouse.audit_access(
        staff.username,
        'COMMIT_MANUAL_BULLETIN',
        'data/live/ec_live_2026_27.csv',
        f"added={result['added_rows']}",
    )
    return result
