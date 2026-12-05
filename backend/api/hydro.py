"""Read-only research hydrology (public-first, owner decision of 2026-12-04).

Charts and derived statistics of sources whose licences allow it (Hull CC BY-NC-SA, PANGAEA CC BY, GTSM, FES derived
values, GRIT CC BY-NC) are open to anonymous visitors. Bulletin salinity inside the linked day view stays with staff, and
so does the file download. Licence and datum accompany every payload.
"""
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import PlainTextResponse

from backend.auth.current_user import AuthenticatedUser, read_optional_user, require_role
from backend.auth.roles import Role
from backend.services import hydro_availability, hydro_coastal, hydro_link, hydro_private, hydro_propagation

Route = Annotated[Literal['CUA_TIEU', 'CUA_DAI'], Query()]
Source = Annotated[Literal['hull', 'pangaea'], Query()]
Km = Annotated[float | None, Query(ge=0, le=400)]
Point = Annotated[str, Query(pattern=r'^\d{4,6}$')]
Day = Annotated[str, Query(pattern=r'^\d{4}-\d{2}-\d{2}$')]
Policy = Annotated[Literal['STRICT', 'RESEARCH'], Query()]
Year = Annotated[int, Query(ge=1900, le=2100)]
Season = Annotated[Literal['year', 'dry', 'flood'], Query()]
Variant = Annotated[Literal['published', 'utc7'], Query()]
Observed = Annotated[Literal['none', 'hull_published', 'hull_utc7'], Query()]


STAFF = (Role.FIELD_STAFF, Role.INSPECTOR)


def research_headers(response: Response):
    response.headers['Cache-Control'] = 'private, no-store'      # staff and anonymous payloads differ; never share a cache
    response.headers['X-Data-Access'] = 'RESEARCH-READ-ONLY'


router = APIRouter(prefix='/hydro', tags=['Thủy văn nghiên cứu (chỉ đọc)'], dependencies=[Depends(research_headers)])


@router.get('/status')
def status():
    return hydro_private.status()


@router.get('/riverbed/routes')
def riverbed_routes():
    return hydro_private.riverbed_routes()


@router.get('/riverbed/profile')
def riverbed_profile(route: Route, source: Source = 'hull', from_km: Km = None, to_km: Km = None):
    return hydro_private.riverbed_profile(route, source, from_km, to_km)


@router.get('/riverbed/point')
def riverbed_point(route: Route, chainage_km: Annotated[float, Query(ge=0, le=400)], source: Source = 'hull'):
    return hydro_private.riverbed_point(route, source, chainage_km)


@router.get('/riverbed/route-segment')
def riverbed_route_segment(route: Route, from_km: Km = None, to_km: Km = None):
    return hydro_private.route_segment(route, from_km, to_km)


@router.get('/riverbed/export.csv', response_class=PlainTextResponse, dependencies=[Depends(require_role(*STAFF))])
def riverbed_export(route: Route, source: Source = 'hull', from_km: Km = None, to_km: Km = None):
    return PlainTextResponse(hydro_private.riverbed_export_csv(route, source, from_km, to_km), media_type='text/csv; charset=utf-8',
                             headers={'Content-Disposition': f'attachment; filename="riverbed_{route}_{source}.csv"'})


@router.get('/coastal/points')
def coastal_points():
    return hydro_coastal.points()


@router.get('/coastal/series')
def coastal_series(point: Point, start: Day, end: Day, observed: Observed = 'none'):
    return hydro_coastal.series(point, start, end, observed)


@router.get('/coastal/daily')
def coastal_daily(point: Point, year: Annotated[int, Query(ge=1900, le=2100)]):
    return hydro_coastal.daily(point, year)


@router.get('/coastal/compare')
def coastal_compare(point: Point, start: Day, end: Day, observed: Observed = 'none'):
    return hydro_coastal.compare(point, start, end, observed)


@router.get('/tide/options')
def tide_options():
    return hydro_propagation.options()


@router.get('/tide/harmonics')
def tide_harmonics(year: Year, season: Season = 'year', variant: Variant = 'published'):
    return hydro_propagation.harmonics(year, season, variant)


@router.get('/tide/ranges')
def tide_ranges(year: Year, season: Season = 'year', variant: Variant = 'published'):
    return hydro_propagation.ranges(year, season, variant)


@router.get('/tide/series')
def tide_series(year: Year, start: Day, end: Day, stations: Annotated[str, Query(max_length=120)], variant: Variant = 'published'):
    return hydro_propagation.series(year, start, end, [s for s in stations.split(',') if s], variant)


@router.get('/tide/discharge-relation')
def tide_discharge_relation():
    return hydro_propagation.discharge_relation()


@router.get('/tide/discharge-daily')
def tide_discharge_daily(station: Annotated[str, Query(max_length=16)], year: Year, variant: Variant = 'published'):
    return hydro_propagation.discharge_daily(station, year, variant)


@router.get('/tide/discharge-summary')
def tide_discharge_summary(year: Year):
    return hydro_propagation.discharge_summary(year)


@router.get('/availability/matrix')
def availability_matrix():
    return hydro_availability.matrix()


@router.get('/availability/usability')
def availability_usability(year: Year):
    return hydro_availability.usability(year)


@router.get('/availability/ec')
def availability_ec(year: Year):
    return hydro_availability.ec_detail(year)


@router.get('/availability/months')
def availability_months(year: Year):
    return hydro_availability.coverage_months(year)


@router.get('/availability/catalog')
def availability_catalog():
    return hydro_availability.catalog()


@router.get('/link/dates')
def link_dates(policy: Policy = 'RESEARCH'):
    return hydro_link.dates(policy)


@router.get('/link/day')
def link_day(date: Day, route: Route, policy: Policy = 'RESEARCH', user: AuthenticatedUser | None = Depends(read_optional_user)):
    view = hydro_link.day(date, route, policy)
    return view if user is not None and user.role in STAFF else hydro_link.withhold(view)
