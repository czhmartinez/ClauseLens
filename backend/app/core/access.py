"""资源归属边界的取数形态（读与写同一口径）。

口径本身只在 ``app.deps`` 一处（``DECISION_ROLES`` / ``can_view`` / ``assert_can_view*``）：
- **决策层**（管理员 / 法务 / 财务）全局可见；
- **业务岗**仅见与本人相关的资源：
  - 合同：``Contract.uploader == 本人``（上传人）；
  - 审查记录：``created_by == 本人``（本人跑过）**或** 所属合同是本人上传的（法务代跑也能看到）。

本模块只提供「按 id 取资源 + 校验」与「列表 SQL 条件」两种形态：不存在 → 404，存在但无权 → 403
（与 ``deps.assert_can_view`` 同一响应）。

红线不受影响：本模块只决定「谁能看到/操作某条已存在的数据」，不参与脱敏、分级路由、
grounding 与任何确定性判定。
"""
from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.deps import DECISION_ROLES, CurrentUser, assert_can_view, assert_can_view_any, can_view
from app.models import Contract, ReviewRecord


def is_decision(user: CurrentUser) -> bool:
    return user.role in DECISION_ROLES


def _not_found(what: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{what}不存在")


# ---------- 条件（列表查询用） ----------
def contract_scope_conds(user: CurrentUser) -> list:
    """列表查询条件：决策层空列表（不过滤）；业务岗只看本人上传。"""
    return [] if is_decision(user) else [Contract.uploader == user.name]


def review_scope_conds(user: CurrentUser) -> list:
    """审查记录可见条件：本人创建，或所属合同由本人上传。"""
    if is_decision(user):
        return []
    mine = select(Contract.id).where(Contract.uploader == user.name)
    return [or_(ReviewRecord.created_by == user.name, ReviewRecord.contract_id.in_(mine))]


# ---------- 单条（详情/操作前取资源） ----------
def visible_contract(db: Session, contract_id: int, user: CurrentUser) -> Contract:
    """取可见合同：不存在 → 404，无权 → 403。"""
    c = db.get(Contract, contract_id)
    if c is None:
        raise _not_found("合同")
    assert_can_view(c.uploader, user)
    return c


def visible_review(db: Session, review_id: int, user: CurrentUser) -> ReviewRecord:
    """取可见审查记录（双归属人：跑审查的人 / 合同上传人）：不存在 → 404，无权 → 403。"""
    rec = db.get(ReviewRecord, review_id)
    if rec is None:
        raise _not_found("审查记录")
    c = db.get(Contract, rec.contract_id)
    assert_can_view_any([rec.created_by, c.uploader if c else None], user)
    return rec


def can_view_contract(user: CurrentUser, c: Contract) -> bool:
    return can_view(c.uploader, user)
