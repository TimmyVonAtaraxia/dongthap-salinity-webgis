"""HTTP adapter for the research station catalogue. Rights are decided here and in the service, never in the browser."""
from typing import Annotated
from typing import Literal

from fastapi import APIRouter, Depends, Query, Response

from backend.auth.current_user import AuthenticatedUser, read_optional_user
from backend.auth.roles import Role
from backend.services import map_factors, research_forecast
from backend.services import station_research as research

router = APIRouter(prefix='/station-research', tags=['Danh mục trạm nghiên cứu'])
INTERNAL_ROLES = (Role.FIELD_STAFF, Role.INSPECTOR)
Day = Annotated[str, Query(pattern=r'^\d{4}-\d{2}-\d{2}$')]
Text = Annotated[str | None, Query(max_length=160)]


def internal_access(response: Response, user: AuthenticatedUser | None = Depends(read_optional_user)) -> bool:
    response.headers['Cache-Control'] = 'private, no-store'
    return user is not None and user.role in INTERNAL_ROLES


Internal = Annotated[bool, Depends(internal_access)]


@router.get('/catalog')
def catalog(internal: Internal):
    return research.catalog(internal)


@router.get('/stations/{station_id}/observations')
def observations(station_id: str, internal: Internal, source: Text = None, parameter: Text = None, statistic: Text = None,
                 date_from: Day | None = None, date_to: Day | None = None, depth_m: Annotated[float | None, Query(ge=0, allow_inf_nan=False)] = None,
                 quality: Text = None, offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=20000)] = 500):
    return research.history(station_id, internal, source, parameter, statistic, date_from, date_to, depth_m, quality, offset, limit)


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
