"""标准条款库 API（P2.1）。法务自助维护 + 风险触发推荐。

- ``GET  /clauses``           条款列表（按 ctype/category/关键词筛选、分页）
- ``POST /clauses``           新增条款（法务/财务/管理员）
- ``PUT  /clauses/{id}``      编辑条款（含启停）
- ``DELETE /clauses/{id}``    删除条款（管理员）
- ``POST /clauses/recommend`` 按审查问题点推荐标准条款（风险名/常法 issue → 匹配 risk_tags/category）

红线3：条款文本由法务/管理员显式录入（source 记来源），不编造；推荐只做匹配检索、不改写条款。
"""
from __future__ import annotations

from app.request_tracing import traced

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.core.roles import Role
from app.db import get_db
from app.deps import CurrentUser, get_current_user, require_role
from app.models import ClauseLibrary

router = APIRouter(prefix="/clauses", tags=["clauses"])


def _bump_version(version: str) -> str:
    head, _, tail = (version or "1.0").rpartition(".")
    if tail.isdigit():
        return f"{head}.{int(tail) + 1}" if head else f"1.{int(tail) + 1}"
    return f"{version}.1"


class ClauseIn(BaseModel):
    ctype: str | None = None
    category: str
    title: str
    body: str
    risk_tags: list[str] | None = None
    source: str | None = None
    owner_dept: str | None = None
    enabled: bool = True


class ClauseUpdate(BaseModel):
    expected_version: str
    ctype: str | None = None
    category: str | None = None
    title: str | None = None
    body: str | None = None
    risk_tags: list[str] | None = None
    source: str | None = None
    owner_dept: str | None = None
    enabled: bool | None = None


def _out(c: ClauseLibrary) -> dict:
    return {
        "id": c.id, "ctype": c.ctype, "category": c.category, "title": c.title, "body": c.body,
        "risk_tags": c.risk_tags or [], "source": c.source, "owner_dept": c.owner_dept,
        "enabled": c.enabled, "version": c.version,
    }


@router.get("")
@traced
def list_clauses(
    ctype: str | None = None, category: str | None = None, q: str | None = None,
    enabled_only: bool = Query(True),
    page: int = Query(1, ge=1), size: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db), _: CurrentUser = Depends(get_current_user),
):
    stmt = select(ClauseLibrary)
    if enabled_only:
        stmt = stmt.where(ClauseLibrary.enabled.is_(True))
    if ctype:
        stmt = stmt.where(or_(ClauseLibrary.ctype == ctype, ClauseLibrary.ctype.is_(None)))
    if category:
        stmt = stmt.where(ClauseLibrary.category == category)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(ClauseLibrary.title.ilike(like), ClauseLibrary.body.ilike(like)))
    rows = db.execute(stmt.order_by(ClauseLibrary.category, ClauseLibrary.id)
                      .offset((page - 1) * size).limit(size)).scalars().all()
    return {"items": [_out(c) for c in rows], "page": page, "size": size}


@router.post("", status_code=201)
@traced
def create_clause(body: ClauseIn, db: Session = Depends(get_db),
                  user: CurrentUser = Depends(require_role(Role.ADMIN, Role.LEGAL, Role.FINANCE))):
    c = ClauseLibrary(**body.model_dump())
    db.add(c)
    db.commit()
    db.refresh(c)
    from app.audit.audit_log import write_audit
    write_audit(db, kind="clause", action="create", user_id=user.name, ai_or_human="human",
                verdict={"clause_id": c.id, "title": c.title, "category": c.category})
    return _out(c)


@router.put("/{clause_id}")
@traced
def update_clause(clause_id: int, body: ClauseUpdate, db: Session = Depends(get_db),
                  user: CurrentUser = Depends(require_role(Role.ADMIN, Role.LEGAL, Role.FINANCE))):
    c = db.get(ClauseLibrary, clause_id)
    if c is None:
        raise HTTPException(status_code=404, detail="条款不存在")
    changes = body.model_dump(exclude_unset=True)
    expected_version = changes.pop("expected_version")
    if not changes:
        raise HTTPException(status_code=400, detail="无可更新字段")
    before = {k: getattr(c, k) for k in changes}
    next_version = _bump_version(expected_version)
    changed = db.execute(
        update(ClauseLibrary)
        .where(ClauseLibrary.id == clause_id, ClauseLibrary.version == expected_version)
        .values(**changes, version=next_version)
    )
    if changed.rowcount != 1:
        db.rollback()
        raise HTTPException(status_code=409, detail="条款已被他人更新，请刷新后重试")
    db.commit()
    c = db.get(ClauseLibrary, clause_id)
    from app.audit.audit_log import write_audit
    write_audit(db, kind="clause", action="update", user_id=user.name, ai_or_human="human",
                verdict={"clause_id": clause_id, "changed_fields": sorted(changes.keys())},
                basis={"before": before, "after": changes})
    return _out(c)


@router.delete("/{clause_id}")
@traced
def delete_clause(clause_id: int, db: Session = Depends(get_db),
                  user: CurrentUser = Depends(require_role(Role.ADMIN))):
    c = db.get(ClauseLibrary, clause_id)
    if c is None:
        raise HTTPException(status_code=404, detail="条款不存在")
    title = c.title
    db.delete(c)
    db.commit()
    from app.audit.audit_log import write_audit
    write_audit(db, kind="clause", action="delete", user_id=user.name, ai_or_human="human",
                verdict={"clause_id": clause_id, "title": title})
    return {"deleted": clause_id}


class RecommendRequest(BaseModel):
    ctype: str | None = None
    issues: list[str] = []          # 审查问题点（规则名 / 常法 issue）


@router.post("/recommend")
@traced
def recommend_clauses(body: RecommendRequest, db: Session = Depends(get_db),
                      _: CurrentUser = Depends(get_current_user)):
    """按审查问题点推荐标准条款：issue 命中 risk_tags / category / title 即推荐。

    匹配：ctype 过滤（含通用）→ enabled → 对每个 issue 找 risk_tags/category/title 含其关键词的条款。
    返回去重后的条款列表 + 命中的 issue。纯检索匹配，不改写条款（红线3）。
    """
    rows = db.execute(
        select(ClauseLibrary).where(ClauseLibrary.enabled.is_(True))
    ).scalars().all()
    if body.ctype:
        rows = [c for c in rows if c.ctype is None or c.ctype == body.ctype]

    out: dict[int, dict] = {}
    for issue in body.issues:
        kw = (issue or "").strip()
        if len(kw) < 2:
            continue
        for c in rows:
            hay = " ".join([c.category, c.title, " ".join(c.risk_tags or [])])
            if kw in hay or any(kw in (t or "") for t in (c.risk_tags or [])):
                if c.id not in out:
                    d = _out(c)
                    d["matched_issues"] = []
                    out[c.id] = d
                out[c.id]["matched_issues"].append(issue)
    return {"items": list(out.values()), "total": len(out)}
