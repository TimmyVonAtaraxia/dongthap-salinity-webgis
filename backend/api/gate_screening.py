import json
from pathlib import Path
from typing import Annotated, Any
from datetime import datetime
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from backend.domain.gate_intake_rules import evaluate
from backend.domain.gate_intake_rules import DEFAULT_PROFILE
from backend.auth.current_user import AuthenticatedUser, read_optional_user
from backend.auth.roles import Role
from backend.services import gate_screening_context

router = APIRouter(tags=['Gate screening'])
DAILY_P90_REFERENCE = Path(__file__).resolve().parents[2] / 'data/models/gate_alert_reference_daily_20261210.json'


class ScreeningRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    measurement: dict[str, Any]
    profile: dict[str, Any] | None = None
    forecast_context: dict[str, Any] | None = None
    # Accepted for older clients, but never trusted for freshness checks.
    now_iso: str | None = Field(default=None, max_length=40)


@router.get('/gate-screening/reference-p90')
def gate_screening_reference_p90():
    if not DAILY_P90_REFERENCE.is_file():
        raise HTTPException(503, 'Chưa có tệp tham chiếu P90 chuỗi ngày.')
    try:
        return json.loads(DAILY_P90_REFERENCE.read_text(encoding='utf-8'))
    except (OSError, ValueError) as exc:
        raise HTTPException(503, 'Không đọc được tệp tham chiếu P90 chuỗi ngày.') from exc


@router.get('/gate-screening/daily-context')
def gate_screening_daily_context(
    response: Response,
    gate_code: Annotated[str | None, Query(max_length=64, pattern=r'^[A-Za-z0-9_-]+$')] = None,
    station_id: Annotated[str | None, Query(max_length=120, pattern=r'^[A-Za-z0-9_-]+$')] = None,
    lat: Annotated[float | None, Query(ge=8, le=12, allow_inf_nan=False)] = None,
    lon: Annotated[float | None, Query(ge=104, le=108, allow_inf_nan=False)] = None,
    user: AuthenticatedUser | None = Depends(read_optional_user),
):
    if (lat is None) != (lon is None):
        raise HTTPException(422, 'Cần gửi đủ cả vĩ độ và kinh độ.')
    response.headers['Cache-Control'] = 'private, no-store'
    internal = user is not None and user.role in (Role.FIELD_STAFF, Role.INSPECTOR)
    return gate_screening_context.daily_context(
        gate_code=gate_code,
        station_id=station_id,
        lat=lat,
        lon=lon,
        internal=internal,
    )


@router.post('/gate-screening/evaluate')
async def gate_screening(request: Request, user=Depends(read_optional_user)):
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > 65536:
            raise HTTPException(413, 'Phiếu kiểm tra vượt giới hạn 64 KiB.')
    try:
        payload = ScreeningRequest.model_validate_json(body)
    except ValidationError as exc:
        raise HTTPException(422, 'Phiếu kiểm tra không đúng cấu trúc.') from exc
    if user is None and payload.profile is not None and payload.profile != DEFAULT_PROFILE:
        raise HTTPException(403, 'Khách chỉ được dùng ngưỡng mặc định.')
    try:
        result = evaluate(payload.measurement, payload.profile, payload.forecast_context,
                          datetime.now(ZoneInfo('Asia/Ho_Chi_Minh')).isoformat(timespec='milliseconds'))
        reasons = {
            'ELIGIBLE_FOR_REVIEW': 'Các điều kiện kiểm tra đạt; người vận hành cần xem xét trước khi thao tác.',
            'NOT_SUITABLE': 'Điều kiện đo hiện tại chưa phù hợp để xem xét lấy nước.',
            'INSUFFICIENT_OR_EXPIRED_DATA': 'Cần bổ sung hoặc đo lại dữ liệu hiện trường.',
        }
        result['summaryReason'] = reasons[result['status']]
        return result if user else {key: result[key] for key in
                                    ('status', 'statusTitle', 'summaryReason', 'evaluatedAtIso')}
    except (ValueError, TypeError, OverflowError) as exc:
        raise HTTPException(422, str(exc)) from exc
