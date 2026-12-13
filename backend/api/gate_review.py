"""Public three-group structure map, and citizen submissions with reviewer-only handling."""
import os
import re
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from starlette.concurrency import run_in_threadpool

from backend.api.dss_storage import same_origin_write
from backend.auth.current_user import AuthenticatedUser, read_optional_user, require_role
from backend.auth.roles import Role
from backend.security import _enforce_rate_limit, same_origin
from backend.services import gate_bulletin, gate_review, gate_submissions as submissions

router = APIRouter(tags=['Công trình thủy lợi'])
Status = Literal['PENDING', 'NEEDS_INFO', 'APPROVED', 'REJECTED']
Reviewer = Depends(require_role(Role.INSPECTOR))


class Submission(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    kind: Literal['NEW', 'SUPPLEMENT']
    gate_id: str | None = Field(default=None, max_length=40, pattern=r'^[A-Za-z0-9_-]+$')
    gate_name: str = Field(min_length=2, max_length=160)
    locality: str = Field(min_length=2, max_length=160)
    latitude: float | None = Field(default=None, ge=8, le=12, allow_inf_nan=False)
    longitude: float | None = Field(default=None, ge=104, le=108, allow_inf_nan=False)
    description: str = Field(min_length=10, max_length=3000)
    contact: str | None = Field(default=None, max_length=160)
    # honeypot: the form never shows this field, so only an automated filler sends a value
    website: str | None = Field(default=None, max_length=0)

    @model_validator(mode='after')
    def consistent(self):
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError('coordinate pair required')
        if self.kind == 'SUPPLEMENT' and not self.gate_id:
            raise ValueError('gate_id required')
        return self


class Code(BaseModel):
    model_config = ConfigDict(extra='forbid')
    tracking_code: str = Field(min_length=40, max_length=100)


class Supplement(Code):
    note: str = Field(min_length=5, max_length=3000)


class Review(BaseModel):
    model_config = ConfigDict(extra='forbid')
    decision: Literal['APPROVE', 'REJECT', 'REQUEST_INFO']
    note: str = Field(default='', max_length=2000)


def local_only(request: Request):
    """Citizen writes stay on this machine until security and retention are accepted for the Internet."""
    if os.getenv('WEBGIS_SUBMISSIONS_ALLOW_REMOTE', 'false').lower() == 'true':
        return
    host = request.client.host if request.client else ''
    if host not in ('127.0.0.1', '::1', 'localhost') or 'x-forwarded-for' in request.headers or 'forwarded' in request.headers:
        raise HTTPException(403, 'Chức năng gửi hồ sơ chỉ mở trong môi trường thử nghiệm cục bộ.')


Local = Depends(local_only)


def _limit(request: Request, bucket: str, attempts: int):
    _enforce_rate_limit(('gate-submission', bucket, request.client.host if request.client else 'unknown'), attempts)


async def _body(request: Request, limit: int) -> bytes:
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > limit:
            raise HTTPException(413, 'Nội dung vượt giới hạn.')
    return bytes(body)


@router.get('/gate-review')
def gate_catalogue(response: Response, user: AuthenticatedUser | None = Depends(read_optional_user)):
    response.headers['Cache-Control'] = 'private, no-store'
    return gate_review.catalogue(user is not None and user.role in (Role.FIELD_STAFF, Role.INSPECTOR))


@router.get('/gate-review/{gate_id}/bulletin')
def gate_bulletin_readings(gate_id: Annotated[str, Path(pattern=r'^[A-Za-z0-9_\-]{1,40}$')], response: Response,
                           days: Annotated[int, Query(ge=1, le=90)] = 14,
                           user: AuthenticatedUser | None = Depends(read_optional_user)):
    """Field-side water level, gate salinity and reported operation from the Tiền Giang bulletin (public readings)."""
    response.headers['Cache-Control'] = 'private, no-store'
    name = gate_review.gate_name(gate_id)
    if name is None:
        raise HTTPException(404, 'Không có công trình này trong danh mục.')
    return gate_bulletin.for_gate(gate_id, name, days, user is not None and user.role in (Role.FIELD_STAFF, Role.INSPECTOR))


@router.post('/gate-submissions', status_code=201, dependencies=[Local, Depends(same_origin_write)])
async def create(request: Request):
    _limit(request, 'create', 5)
    try:
        payload = Submission.model_validate_json(await _body(request, 16384))
    except ValidationError as exc:
        raise HTTPException(422, 'Hồ sơ chưa đúng: cần tên, địa bàn, mô tả (từ 10 ký tự) và đủ cả hai tọa độ nếu có.') from exc
    return await run_in_threadpool(submissions.create, payload.model_dump(exclude={'website'}))


@router.post('/gate-submissions/track', dependencies=[Local, Depends(same_origin_write)])
def track(payload: Code, request: Request):
    _limit(request, 'track', 30)
    return submissions.track(payload.tracking_code)


@router.post('/gate-submissions/forget-contact', dependencies=[Local, Depends(same_origin_write)])
def forget_contact(payload: Code, request: Request):
    _limit(request, 'forget', 10)
    return submissions.forget_contact(payload.tracking_code)


@router.post('/gate-submissions/supplement', dependencies=[Local, Depends(same_origin_write)])
def supplement(payload: Supplement, request: Request):
    _limit(request, 'supplement', 10)
    return submissions.supplement(payload.tracking_code, payload.note.strip())


@router.post('/gate-submissions/files', dependencies=[Local])
async def upload(request: Request, name: Annotated[str, Query(max_length=120)] = 'tep'):
    # Raw body with the code in a header: no multipart dependency and no code in the URL.
    same_origin(request)
    _limit(request, 'upload', 20)
    code = request.headers.get('x-tracking-code', '')
    if not re.fullmatch(r'[0-9a-f-]{36}\.[A-Za-z0-9_-]{20,40}', code):
        raise HTTPException(404, 'Không tìm thấy hồ sơ.')
    content = await _body(request, submissions.MAX_FILE_BYTES)
    return await run_in_threadpool(submissions.add_file, code, name, content)


@router.get('/gate-submissions')
def queue(response: Response, status: Status | None = None, user: AuthenticatedUser = Reviewer):
    response.headers['Cache-Control'] = 'private, no-store'
    return submissions.queue(status)


@router.post('/gate-submissions/{submission_id}/review', dependencies=[Depends(same_origin_write)])
def review(submission_id: str, payload: Review, user: AuthenticatedUser = Reviewer):
    return submissions.review(submission_id, payload.decision, payload.note.strip(), user.username)


@router.get('/gate-submissions/{submission_id}/files/{stored}')
def download(submission_id: str, stored: str, user: AuthenticatedUser = Reviewer):
    content, item = submissions.file_content(submission_id, stored)
    return Response(content, media_type=item['media_type'], headers={
        'Content-Disposition': f"attachment; filename*=UTF-8''{quote(item['name'])}",
        'Cache-Control': 'private, no-store'})
