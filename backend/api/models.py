"""Model page: parameters, errors and trial runs. Staff only."""
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from backend.auth.current_user import AuthenticatedUser, require_role
from backend.auth.roles import Role
from backend.services import model_info

router = APIRouter(prefix='/models', tags=['Mô hình dự báo'])
Staff = Annotated[AuthenticatedUser, Depends(require_role(Role.FIELD_STAFF, Role.INSPECTOR))]


class TrialRequest(BaseModel):
    trees: int = Field(ge=50, le=500)
    max_depth: int = Field(ge=3, le=15)
    min_leaf: int = Field(ge=1, le=20)


@router.get('/info')
def info(user: Staff):
    return model_info.info()


@router.get('/lab')
def lab_status(user: Staff):
    return model_info.status()


@router.post('/lab', status_code=202)
def lab_start(body: TrialRequest, user: Staff):
    return model_info.start(body.trees, body.max_depth, body.min_leaf)
