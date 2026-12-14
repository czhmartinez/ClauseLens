"""鉴权路由：登录签发 JWT、取当前用户。"""
from __future__ import annotations

from app.request_tracing import traced

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import create_access_token, verify_password
from app.db import get_db
from app.deps import CurrentUser, get_current_user
from app.models import UserAccount

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginRequest(BaseModel):
    username: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    role: str


class MeResponse(BaseModel):
    name: str
    role: str


@router.post("/login", response_model=TokenResponse)
@traced
def login(body: LoginRequest, db: Session = Depends(get_db)) -> TokenResponse:
    user = db.execute(
        select(UserAccount).where(UserAccount.name == body.username)
    ).scalar_one_or_none()
    if user is None or not user.password_hash or not verify_password(
        body.password, user.password_hash
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="用户名或密码错误"
        )
    token = create_access_token(subject=user.name, role=user.role)
    return TokenResponse(access_token=token, role=user.role)


@router.get("/me", response_model=MeResponse)
@traced
def me(user: CurrentUser = Depends(get_current_user)) -> MeResponse:
    return MeResponse(name=user.name, role=user.role)
