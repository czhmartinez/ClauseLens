"""审查历史列表 API（§7 持久化）。

``GET /reviews``：join ``Contract``，支持类型/敏感度/gate/合同名/日期筛选 + 分页，
``created_at desc`` 排序。详情仍复用现成的 ``GET /review/{review_id}``（不在此模块）。
纯读库，不触达任何执行器/路由/grounding。
"""
from __future__ import annotations

from app.request_tracing import traced

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session, load_only

from app.audit.audit_log import write_audit, write_review_delete_audit
from app.core.contract_lock import ContractBusy, ContractLock
from app.core.roles import Role
from app.core.time_display import shanghai_day_boundary_utc
from app.db import get_db
from app.deps import DECISION_ROLES, CurrentUser, assert_can_view_any, get_current_user
from app.models import Contract, LegalRisk, ReviewRecord, RuleResult

router = APIRouter(prefix="/reviews", tags=["review-history"])


@router.get("/{review_id}/evidence-pack.docx")
@traced
def download_evidence_pack(
    review_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """审查证据包导出（借鉴 3.3）：Word 报告，高风险在前、逐条带原文/法条/建议。

    复用 python-docx（中文渲染由 Word 字体保证）；纯读库组装，不触达执行器/路由。
    """
    from fastapi.responses import Response

    from app.services.evidence_pack import build_evidence_docx

    rec = db.get(ReviewRecord, review_id)
    if rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="审查记录不存在")
    con = db.get(Contract, rec.contract_id)
    assert_can_view_any((rec.created_by, con.uploader if con else None), user)
    try:
        content, fname = build_evidence_docx(db, review_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    write_audit(db, kind="review", action="export_evidence_pack", user_id=user.name,
                ai_or_human="human", verdict={"review_id": review_id})
    from urllib.parse import quote

    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(fname)}"},
    )


@router.get("")
@traced
def list_reviews(
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    ctype: str | None = None,
    gate: str | None = None,
    sensitivity: str | None = None,
    q: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
):
    conds = []
    if user.role not in DECISION_ROLES:
        # 业务：自己跑的 + 自己合同被别人跑的（与详情页同一口径，别出现"列表里没有但点链接能开"）
        conds.append(or_(ReviewRecord.created_by == user.name, Contract.uploader == user.name))
    if ctype:
        conds.append(Contract.ctype == ctype)
    if gate:
        conds.append(ReviewRecord.gate_status == gate)
    if sensitivity:
        conds.append(Contract.sensitivity == sensitivity)
    if q:
        conds.append(Contract.filename.ilike(f"%{q}%"))
    d_from = shanghai_day_boundary_utc(date_from)
    if d_from is not None:
        conds.append(ReviewRecord.created_at >= d_from)
    d_to = shanghai_day_boundary_utc(date_to, next_day=True)
    if d_to is not None:
        # date_to 含北京时间当日：< 次日北京时间 0 点对应的 UTC。
        conds.append(ReviewRecord.created_at < d_to)

    # 同理只取用得上的列（合同全文不参与列表渲染）
    base = (select(ReviewRecord, Contract).join(Contract, ReviewRecord.contract_id == Contract.id)
            .options(load_only(Contract.id, Contract.filename, Contract.ctype,
                               Contract.sensitivity, Contract.extracted_facts)))
    for c in conds:
        base = base.where(c)

    total = db.execute(
        select(func.count()).select_from(base.order_by(None).subquery())
    ).scalar_one()

    rows = db.execute(
        base.order_by(ReviewRecord.created_at.desc(), ReviewRecord.id.desc())
        .offset((page - 1) * size).limit(size)
    ).all()

    items = []
    for rec, con in rows:
        gross = None
        try:
            ef = con.extracted_facts if isinstance(con.extracted_facts, dict) else None
            amt = (ef or {}).get("amounts") if ef else None
            if isinstance(amt, dict) and isinstance(amt.get("gross_amount"), (int, float)) and amt["gross_amount"] > 0:
                gross = round(float(amt["gross_amount"]), 2)
        except (AttributeError, TypeError):
            pass
        items.append({
            "review_id": rec.id, "contract_id": rec.contract_id,
            "filename": con.filename, "ctype": con.ctype, "sensitivity": con.sensitivity,
            "depth": rec.depth, "gate_status": rec.gate_status,
            "route": rec.route_model, "amount": gross,
            "created_by": rec.created_by,
            "created_at": rec.created_at.isoformat() if rec.created_at else None,
        })
    return {"items": items, "total": total, "page": page, "size": size}


def _purge_review(db: Session, rec: ReviewRecord, *, user_name: str) -> tuple[int, int]:
    """删一条审查记录 + 其子行 + 写删除留痕（单条/批量共用）。

    子行无 ``ON DELETE CASCADE`` → 先删子行再删父行（postgres 外键 RESTRICT）。
    ``write_review_delete_audit`` 内部 commit，会一并落库上面的删除（删除 + 留痕同一提交）。
    """
    review_id = rec.id
    n_rules = db.execute(
        select(func.count()).select_from(RuleResult).where(RuleResult.review_id == review_id)
    ).scalar_one()
    n_risks = db.execute(
        select(func.count()).select_from(LegalRisk).where(LegalRisk.review_id == review_id)
    ).scalar_one()
    contract_id, gate_status = rec.contract_id, rec.gate_status
    db.execute(delete(RuleResult).where(RuleResult.review_id == review_id))
    db.execute(delete(LegalRisk).where(LegalRisk.review_id == review_id))
    db.delete(rec)
    write_review_delete_audit(db, review_id=review_id, contract_id=contract_id,
                              gate_status=gate_status, n_rules=n_rules, n_risks=n_risks,
                              user_id=user_name)
    return n_rules, n_risks


def _can_delete(db: Session, user: CurrentUser, rec: ReviewRecord) -> bool:
    """管理员可删任意；审查创建者或合同上传者可删自己的审查记录。"""
    if user.role == Role.ADMIN.value or rec.created_by == user.name:
        return True
    con = db.get(Contract, rec.contract_id)
    return con is not None and con.uploader == user.name


def _acquire_delete_locks(contract_ids: list[int]) -> list[ContractLock]:
    """删除前非阻塞取得全部相关合同锁，防止删到正在审查的合同。"""
    locks: list[ContractLock] = []
    try:
        for contract_id in sorted(set(contract_ids)):
            lock = ContractLock(contract_id)
            if not lock.acquire():
                raise ContractBusy(contract_id)
            locks.append(lock)
        return locks
    except Exception:
        for lock in reversed(locks):
            lock.release()
        raise


class BatchDeleteRequest(BaseModel):
    review_ids: list[int]


@router.post("/batch-delete")
@traced
def batch_delete_reviews(
    body: BatchDeleteRequest,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """批量删除审查记录。管理员可删任意；创建者或合同上传者可删其所属记录。

    不存在 / 无权限的 id 跳过并在 ``skipped`` 里说明，不让整批失败；返回实删与跳过清单。
    """
    targets: list[ReviewRecord] = []
    skipped: list[dict] = []
    for rid in dict.fromkeys(body.review_ids):  # 去重保序
        rec = db.get(ReviewRecord, rid)
        if rec is None:
            skipped.append({"review_id": rid, "reason": "不存在"})
            continue
        if not _can_delete(db, user, rec):
            skipped.append({"review_id": rid, "reason": "无权限"})
            continue
        targets.append(rec)
    try:
        locks = _acquire_delete_locks([rec.contract_id for rec in targets])
    except ContractBusy as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    try:
        deleted = []
        for rec in targets:
            _purge_review(db, rec, user_name=user.name)
            deleted.append(rec.id)
    finally:
        for lock in reversed(locks):
            lock.release()
    return {"deleted": deleted, "skipped": skipped}


@router.delete("/{review_id}")
@traced
def delete_review(
    review_id: int,
    db: Session = Depends(get_db),
    user: CurrentUser = Depends(get_current_user),
):
    """彻底删除一条审查记录（含内规 ``RuleResult`` + 常法 ``LegalRisk`` 子行）。

    权限：管理员可删任意；审查创建者或合同上传者可删所属记录。
    合同（``Contract``）与审计留痕（``AuditLog``）**保留**，并另记一条删除留痕。
    """
    rec = db.get(ReviewRecord, review_id)
    if rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="审查记录不存在")
    if not _can_delete(db, user, rec):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="只能删除自己创建或上传合同的审查记录")
    try:
        locks = _acquire_delete_locks([rec.contract_id])
    except ContractBusy as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    try:
        n_rules, n_risks = _purge_review(db, rec, user_name=user.name)
    finally:
        for lock in reversed(locks):
            lock.release()
    return {"deleted": review_id, "deleted_rule_results": n_rules, "deleted_legal_risks": n_risks}
