"""Signed-in access to archived daily EC research and forecast inference."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query

from backend.auth.current_user import require_role
from backend.auth.roles import Role
from backend.services import daily_forecast

Station = Annotated[str, Query(min_length=1, max_length=32)]
Day = Annotated[str, Query(pattern=r"^\d{4}-\d{2}-\d{2}$")]
router = APIRouter(prefix="/daily", tags=["Dự báo EC ngày"],
                   dependencies=[Depends(require_role(Role.FIELD_STAFF, Role.INSPECTOR))])


@router.get("/catalog")
def catalog():
    return daily_forecast.catalog()


@router.get("/observations")
def observations(station: Station, start: Day, end: Day):
    return daily_forecast.observations(station, start, end)


@router.get("/predict")
def predict(station: Station, issue_date: Day, h: Literal["1", "3", "7"]):
    return daily_forecast.predict(station, issue_date, int(h))


@router.get('/issues')
def issues(station: Station | None = None,
           start: Annotated[str | None, Query(alias='from', pattern=r'^\d{4}-\d{2}-\d{2}$')] = None,
           end: Annotated[str | None, Query(alias='to', pattern=r'^\d{4}-\d{2}-\d{2}$')] = None):
    return daily_forecast.prospective_issues(station, start, end)


@router.get('/prospective-summary')
def prospective_summary(station: Station | None = None):
    return daily_forecast.prospective_summary(station)
