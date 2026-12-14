"""审查纠错 API（P2.4 纠错晶体化闭环）。

法务对审查结果纠错 → 落 review_feedback → 可一键沉淀为新规则（needs_review 待归口确认）。
闭环：纠错 → 规则/评测用例 → 下次审查更准（规则库自我进化，竞对无此闭环）。

- ``POST /feedback``                 提交一条纠错（法务/财务/管理员）
- ``GET  /feedback``                 纠错列表（按 review_id/kind/未沉淀筛选）
- ``POST /feedback/{id}/crystallize`` 沉淀为新规则（needs_review=True，待归口确认后才启用）
- ``POST /feedback/decision``        修订决策留痕：修改建议页逐条采纳/驳回（覆盖式，null=重置）
- ``GET  /feedback/decisions``       某次审查的修订决策（修改建议页载入水合）
"""
from __future__ import annotations

from app.request_tracing import traced

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.access import visible_review
from app.core.roles import Role
from app.db import get_db
from app.deps import DECISION_ROLES, CurrentUser, assert_can_view_any, get_current_user, require_role
from app.models import Contract, ReviewFeedback, ReviewRecord, Rule, RuleCategory, RuleChangeLog

router = APIRouter(prefix="/feedback", tags=["feedback"])

_KINDS = {"false_positive", "missed", "wrong_fix"}
# 修订决策（修改建议页逐条采纳/驳回）。采纳=正向纠错；驳回仅作决策记录。
# 决策行不参与纠错沉淀与进化聚合（见 services/evolution.py 的过滤注释）。
_DECISION_KINDS = {"adopt", "reject"}


class FeedbackIn(BaseModel):
    review_id: int
    target_type: str                 # internal_rule | legal_risk
    target_key: str                  # rule_id 或 legal-{i}
    target_name: str | None = None
    kind: str                        # false_positive | missed | wrong_fix
    system_output: str | None = None
    correction: str
    comment: str | None = None


class DecisionIn(BaseModel):
    review_id: int
    target_type: str                 # internal_rule | legal_risk
    target_key: str                  # rule_id 或 legal-{i}
    target_name: str | None = None
    decision: str | None = None      # adopt | reject | null（重置为待定，删除留痕行）
    system_output: str | None = None


def _out(f: ReviewFeedback) -> dict:
    return {
        "id": f.id, "review_id": f.review_id, "target_type": f.target_type, "target_key": f.target_key,
        "target_name": f.target_name, "kind": f.kind, "system_output": f.system_output,
        "correction": f.correction, "comment": f.comment, "crystallized": f.crystallized,
        "crystallized_to": f.crystallized_to, "created_by": f.created_by,
        "created_at": f.created_at.isoformat() if f.created_at else None,
    }


@router.post("", status_code=201)
@traced
def create_feedback(body: FeedbackIn, db: Session = Depends(get_db),
                    user: CurrentUser = Depends(require_role(Role.ADMIN, Role.LEGAL, Role.FINANCE))):
    if body.kind not in _KINDS:
        raise HTTPException(status_code=422, detail=f"kind 只能是 {sorted(_KINDS)}")
    if db.get(ReviewRecord, body.review_id) is None:
        raise HTTPException(status_code=404, detail="审查记录不存在")
    f = ReviewFeedback(**body.model_dump(), created_by=user.name)
    db.add(f)
    db.commit()
    db.refresh(f)
    from app.audit.audit_log import write_audit
    write_audit(db, kind="feedback", action="create", user_id=user.name, ai_or_human="human",
                verdict={"feedback_id": f.id, "review_id": f.review_id, "kind": f.kind, "target": f.target_key})
    return _out(f)


@router.post("/decision")
@traced
def save_decision(body: DecisionIn, db: Session = Depends(get_db),
                  user: CurrentUser = Depends(require_role(Role.ADMIN, Role.LEGAL, Role.FINANCE))):
    """修订决策留痕（修改建议页逐条采纳/驳回）。

    每个 (review_id, target_type, target_key) 至多一行决策——重复拍板覆盖旧决策；
    decision=null 表示重置为待定（删除留痕行）。采纳（adopt）=正向纠错：法务确认
    该条修订建议正确，correction 自动填充被采纳的修订文本（列不可空，不动 schema）。
    驳回（reject）仅作决策记录，不代表系统误判，不参与进化聚合。
    """
    if body.decision not in (None, "adopt", "reject"):
        raise HTTPException(status_code=422, detail="decision 只能是 adopt / reject / null（重置）")
    if body.target_type not in ("internal_rule", "legal_risk"):
        raise HTTPException(status_code=422, detail="target_type 只能是 internal_rule / legal_risk")
    if db.get(ReviewRecord, body.review_id) is None:
        raise HTTPException(status_code=404, detail="审查记录不存在")
    old = db.execute(
        select(ReviewFeedback).where(
            ReviewFeedback.review_id == body.review_id,
            ReviewFeedback.target_type == body.target_type,
            ReviewFeedback.target_key == body.target_key,
            ReviewFeedback.kind.in_(sorted(_DECISION_KINDS)),
        )
    ).scalars().all()
    for row in old:
        db.delete(row)
    removed = len(old)
    if body.decision is None:
        db.commit()
        from app.audit.audit_log import write_audit
        write_audit(db, kind="feedback", action="decision_reset", user_id=user.name, ai_or_human="human",
                    verdict={"review_id": body.review_id, "target": body.target_key, "removed": removed})
        return {"decision": None, "removed": removed}

    f = ReviewFeedback(
        review_id=body.review_id, target_type=body.target_type, target_key=body.target_key,
        target_name=body.target_name, kind=body.decision, system_output=body.system_output,
        correction=(body.system_output or "采纳此条修订建议（正向纠错）") if body.decision == "adopt"
        else "法务驳回此条修订建议",
        created_by=user.name,
    )
    db.add(f)
    db.commit()
    db.refresh(f)
    from app.audit.audit_log import write_audit
    write_audit(db, kind="feedback", action="decision", user_id=user.name, ai_or_human="human",
                verdict={"feedback_id": f.id, "review_id": f.review_id, "kind": f.kind,
                         "target": f.target_key, "replaced": removed})
    return {"decision": f.kind, "removed": removed, "feedback": _out(f)}


@router.get("/decisions")
@traced
def list_decisions(review_id: int, db: Session = Depends(get_db),
                   user: CurrentUser = Depends(get_current_user)):
    """某次审查的修订决策（修改建议页载入时水合本地状态）。"""
    visible_review(db, review_id, user)   # 归属校验：他人审查的决策不外带
    rows = db.execute(
        select(ReviewFeedback).where(
            ReviewFeedback.review_id == review_id,
            ReviewFeedback.kind.in_(sorted(_DECISION_KINDS)),
        ).order_by(ReviewFeedback.id.asc())
    ).scalars().all()
    return {"items": [
        {"target_type": f.target_type, "target_key": f.target_key, "decision": f.kind}
        for f in rows
    ]}


@router.get("")
@traced
def list_feedback(
    review_id: int | None = None, kind: str | None = None,
    pending_only: bool = Query(False, description="只看未沉淀"),
    db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user),
):
    stmt = (select(ReviewFeedback)
            .join(ReviewRecord, ReviewFeedback.review_id == ReviewRecord.id)
            .join(Contract, ReviewRecord.contract_id == Contract.id))
    if user.role not in DECISION_ROLES:
        stmt = stmt.where((ReviewRecord.created_by == user.name) | (Contract.uploader == user.name))
    if review_id is not None:
        stmt = stmt.where(ReviewFeedback.review_id == review_id)
    if kind:
        stmt = stmt.where(ReviewFeedback.kind == kind)
    if pending_only:
        stmt = stmt.where(ReviewFeedback.crystallized.is_(False))
    rows = db.execute(stmt.order_by(ReviewFeedback.id.desc()).limit(500)).scalars().all()
    return {"items": [_out(f) for f in rows]}


@router.get("/evolution/suggestions")
@traced
def evolution_suggestions(db: Session = Depends(get_db),
                          _: CurrentUser = Depends(require_role(Role.ADMIN, Role.LEGAL, Role.FINANCE))):
    """审查质量自进化（P3.3）：聚合纠错数据 → 规则盲区/高频误判 → 新规则/评测用例建议。

    纯确定性聚合（统计纠错频次/盲区分布），不编造；每条建议须人工确认后才沉淀。
    """
    from app.services.evolution import analyze

    rep = analyze(db)
    return {
        "total_feedback": rep.total_feedback,
        "pending_feedback": rep.pending_feedback,
        "false_positive_top": rep.false_positive_top,
        "missed_top": rep.missed_top,
        "suggestions": [
            {"kind": s.kind, "title": s.title, "rationale": s.rationale,
             "suggested_condition": s.suggested_condition, "priority": s.priority,
             "source_feedback_ids": s.source_feedback_ids}
            for s in rep.suggestions
        ],
    }


class CrystallizeRequest(BaseModel):
    category_id: str | None = None    # 目标规则集；默认复用该 review 的 matched_category 或 "custom"
    rule_name: str | None = None      # 新规则名；默认用 target_name + 后缀


@router.post("/{feedback_id}/crystallize")
@traced
def crystallize(feedback_id: int, body: CrystallizeRequest, db: Session = Depends(get_db),
                user: CurrentUser = Depends(require_role(Role.ADMIN, Role.LEGAL))):
    """把纠错沉淀为新规则（默认 needs_review=True 待归口确认、enabled=False 不立即生效）。

    仅漏判（missed）/改法（wrong_fix）适合沉淀为新规则；误判（false_positive）应改原规则，
    这里不自动改（避免误伤既有规则），留人工到规则后台处理。
    """
    f = db.get(ReviewFeedback, feedback_id)
    if f is None:
        raise HTTPException(status_code=404, detail="纠错不存在")
    if f.crystallized:
        raise HTTPException(status_code=400, detail="该纠错已沉淀")
    if f.kind == "false_positive":
        raise HTTPException(status_code=400, detail="误判请到规则后台直接修订原规则，不在此沉淀为新规则")
    if f.kind in _DECISION_KINDS:
        raise HTTPException(status_code=400, detail="修订决策记录（采纳/驳回）不沉淀为新规则")

    cat_id = body.category_id or "custom"
    if db.get(RuleCategory, cat_id) is None:
        # 目标规则集不存在则建一个 custom 集（纠错沉淀的归集处）
        db.add(RuleCategory(id=cat_id, name="纠错沉淀规则", enabled=True, version="1.0"))
        db.flush()
    name = body.rule_name or f"{f.target_name or '纠错规则'}（纠错沉淀）"
    new_id = f"FB-{feedback_id}"
    rule = Rule(
        id=new_id, category_id=cat_id, seq=900 + feedback_id, name=name,
        condition=f.correction, judge_method="LLM", severity="中",
        owner_dept="法务", evidence_required=True, remediation=f.comment,
        needs_review=True, enabled=False, version="1.0",
    )
    db.add(rule)
    db.add(RuleChangeLog(rule_id=new_id, action="create",
                         before=None, after={"source": f"feedback#{feedback_id}", "kind": f.kind},
                         operator=user.name))
    f.crystallized = True
    f.crystallized_to = {"type": "rule", "id": new_id, "needs_review": True, "enabled": False}
    db.commit()
    from app.audit.audit_log import write_audit
    write_audit(db, kind="feedback", action="crystallize", user_id=user.name, ai_or_human="human",
                verdict={"feedback_id": feedback_id, "rule_id": new_id, "needs_review": True})
    return {"crystallized": True, "rule_id": new_id, "needs_review": True, "enabled": False,
            "note": "已沉淀为新规则（待归口确认后启用）"}
