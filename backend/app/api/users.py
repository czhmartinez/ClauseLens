"""账户管理：仅管理员。新增/删除账户，维护用户名/密码/角色（层级）。

权限模型说明：角色即权限层级（业务/法务/财务/管理员），全系统 require_role 门控
随角色即时生效（get_current_user 查库取实时角色）。删除/降级护栏：
- 不能删除或降级自己（防管理员自锁）；
- 系统至少保留一个管理员；
- 存在副驾会话的账户不可删（copilot_session.user_id 外键，删前须先处理会话）。
全部写操作走 write_audit 留痕（哈希链）。
"""
from __future__ import annotations

from app.request_tracing import traced

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.roles import Role
from app.core.security import hash_password
from app.db import get_db
from app.deps import CurrentUser, require_role
from app.models import CopilotSession, UserAccount

router = APIRouter(prefix="/users", tags=["users"])

_NAME_MAX = 64
_PW_MIN = 6
_PW_MAX = 128

ROLE_VALUES = {r.value for r in Role}


class UserCreate(BaseModel):
    name: str = Field(min_length=1, max_length=_NAME_MAX)
    password: str = Field(min_length=_PW_MIN, max_length=_PW_MAX)
    role: Role


class UserUpdate(BaseModel):
    role: Role | None = None
    password: str | None = Field(default=None, min_length=_PW_MIN, max_length=_PW_MAX)


class UserOut(BaseModel):
    id: int
    name: str
    role: str
    external_user_id: str | None
    created_at: datetime


def _out(u: UserAccount) -> UserOut:
    return UserOut(id=u.id, name=u.name, role=u.role,
                   external_user_id=u.external_user_id, created_at=u.created_at)


def _audit(db: Session, operator: str, action: str, target: str, basis: dict) -> None:
    from app.audit.audit_log import write_audit
    write_audit(db, kind="user_manage", action=action, user_id=operator,
                ai_or_human="human", basis={"target": target, **basis})


def _admin_count(db: Session) -> int:
    return db.execute(
        select(func.count()).select_from(UserAccount).where(UserAccount.role == Role.ADMIN.value)
    ).scalar_one()


def _get(db: Session, user_id: int) -> UserAccount:
    u = db.get(UserAccount, user_id)
    if u is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="账户不存在")
    return u


def _clean_name(raw: str) -> str:
    name = raw.strip()
    if not name:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="用户名不能为空")
    return name


@router.get("", response_model=list[UserOut])
@traced
def list_users(db: Session = Depends(get_db),
               user: CurrentUser = Depends(require_role(Role.ADMIN))) -> list[UserOut]:
    rows = db.execute(select(UserAccount).order_by(UserAccount.id)).scalars().all()
    return [_out(u) for u in rows]


@router.post("", response_model=UserOut, status_code=status.HTTP_201_CREATED)
@traced
def create_user(body: UserCreate, db: Session = Depends(get_db),
                user: CurrentUser = Depends(require_role(Role.ADMIN))) -> UserOut:
    name = _clean_name(body.name)
    if db.execute(select(UserAccount).where(UserAccount.name == name)).scalar_one_or_none():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="用户名已存在")
    row = UserAccount(name=name, role=body.role.value, password_hash=hash_password(body.password))
    db.add(row)
    db.commit()
    db.refresh(row)
    _audit(db, user.name, "create", name, {"role": body.role.value})
    return _out(row)


@router.patch("/{user_id}", response_model=UserOut)
@traced
def update_user(user_id: int, body: UserUpdate, db: Session = Depends(get_db),
                user: CurrentUser = Depends(require_role(Role.ADMIN))) -> UserOut:
    row = _get(db, user_id)
    if row.name == user.name and body.role is not None and body.role.value != Role.ADMIN.value:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="不能降级自己的管理员角色")
    if row.role == Role.ADMIN.value and body.role is not None and body.role.value != Role.ADMIN.value \
            and _admin_count(db) <= 1:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="系统至少保留一个管理员")
    changed: dict = {}
    if body.role is not None and body.role.value != row.role:
        row.role = body.role.value
        changed["role"] = body.role.value
    if body.password is not None:
        row.password_hash = hash_password(body.password)
        changed["password"] = "已重置"
    if not changed:
        return _out(row)
    db.commit()
    db.refresh(row)
    _audit(db, user.name, "update", row.name, changed)
    return _out(row)


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
@traced
def delete_user(user_id: int, db: Session = Depends(get_db),
                user: CurrentUser = Depends(require_role(Role.ADMIN))) -> None:
    row = _get(db, user_id)
    if row.name == user.name:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="不能删除当前登录账户")
    if row.role == Role.ADMIN.value and _admin_count(db) <= 1:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="系统至少保留一个管理员")
    sessions = db.execute(
        select(func.count()).select_from(CopilotSession).where(CopilotSession.user_id == row.id)
    ).scalar_one()
    if sessions > 0:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail=f"该账户存在 {sessions} 条副驾会话记录，无法删除")
    name, role = row.name, row.role
    db.delete(row)
    db.commit()
    _audit(db, user.name, "delete", name, {"role": role})
