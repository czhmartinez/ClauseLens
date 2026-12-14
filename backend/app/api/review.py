"""审查 API（T7.2）。POST 触发双层审查并落库；GET 取审查结果。"""
from __future__ import annotations

from app.request_tracing import traced

import io
import json
import time
from concurrent.futures import as_completed
from app.request_tracing import TraceThreadPoolExecutor as ThreadPoolExecutor
from types import SimpleNamespace
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.audit.audit_log import write_audit, write_review_audit, write_review_audit_step
from app.config import get_settings
from app.core.access import visible_contract, visible_review
from app.core.contract_lock import ContractBusy, ContractWork, HeavyBusy, LockLost
from app.core.llm import provider_store
from app.core.llm.router import Sensitivity, route
from app.core.parsing.models import ExtractedFacts
from app.core.rules.ctype_match import match_category
from app.core.rules.gate import compute_gate
from app.core.rules.repository import RuleRepository
from app.db import get_db, new_session_like, release_conn
from app.deps import CurrentUser, get_chat, get_current_user, get_retriever
from app.models import Contract, ContractTemplate, LegalRisk, ReviewRecord, RuleResult
from app.services.internal_review import build_engine
from app.services.context_inject import (
    format_business_context,
    legal_context_parts,
    restore_severities,
)
from app.services.redline_export import build_redline_docx
from app.services.review_serialization import (
    contract_aux, overall_risk, serialize_gate, serialize_internal_row, serialize_legal_block, serialize_legal_risk,
)
from app.services.review_service import (
    ReviewResult,
    _maybe_agent_chat,
    review_contract,
    review_internal_step,
    review_legal_step,
)
from app.services.template_deviation import resolve_contract_template


def _deviation_dict(template, report) -> dict | None:
    """制式合同偏离报告响应体：diff 统计 + 模板标识（免审范围由 diff 决定、可审计 红线3）。"""
    if report is None:
        return None
    d = report.to_dict()
    d["template"] = {"code": template.code, "name": template.name, "version": template.version}
    return d


def _snapshot(template, report) -> dict | None:
    return report.snapshot(template) if (template is not None and report is not None) else None


def _sensitivity(value) -> Sensitivity:
    try:
        return Sensitivity(value)
    except ValueError:
        return Sensitivity.GENERAL


def _apply_ctype(db: Session, c: Contract, requested: str | None) -> str:
    """审查时透传 + 持久化合同类型。

    接入页下拉切换类型只改前端 store、本函数把请求体里的类型写回合同（若不同），
    使"先解析后改类型"的内规/常法判定拿到新类别——此前重跑仍用旧空类型 → 0 条。
    返回供匹配的 ctype（空串 = 未指定，留给调用方按分类别处理）。
    """
    if requested and c.ctype != requested:
        c.ctype = requested
        db.commit()
    return c.ctype or ""


def _lock_contract(contract_id: int) -> ContractWork:
    """合同互斥（拿不到 409）+ 全站重活闸（第 5 个排队，超时 503）。"""
    work = ContractWork(contract_id)
    try:
        ok = work.acquire()
    except HeavyBusy as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc
    if not ok:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(ContractBusy(contract_id)),
        )
    return work


def _require_held(lock: ContractWork) -> None:
    """挂死请求在 TTL 后不得把别人的审查盖掉。"""
    if not lock.still_held():
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(LockLost(lock.contract_id or 0)),
        )


router = APIRouter(prefix="/review", tags=["review"])


def _emit_review_events(db, contract_id: int, review_id: int, gate, legal) -> None:
    """审查完成发 webhook（P2.5）：review.completed 必发；有高风险加发 risk.high。

    payload 只含元数据（review/合同 id、门槛、风险等级分布），**不含合同正文**（推送不外泄内容）。
    推送失败只记日志、不影响审查主流程。
    """
    try:
        from app.services.webhook_service import REVIEW_COMPLETED, RISK_HIGH, emit

        levels = [rk.level for rk in legal.risks]
        base = {
            "review_id": review_id, "contract_id": contract_id,
            "gate": getattr(gate, "status", None),
            "overall_risk": legal.overall_risk,
            "risk_levels": levels, "high_count": levels.count("高"),
            "grounding_mode": getattr(legal, "grounding_mode", None),
        }
        emit(db, REVIEW_COMPLETED, base)
        if "高" in levels:
            emit(db, RISK_HIGH, {**base, "note": "识别到高风险，请法务优先复核"})
    except Exception as exc:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).warning("webhook emit 失败（不影响审查）：%s", exc)


class ReviewRunRequest(BaseModel):
    depth: str = "专家"
    relation: str | None = None
    review_id: int | None = None   # 分步审查：/legal 回传 /internal 建好的记录 id
    # 合同类型（接入页下拉可改）：审查时透传并持久化到合同，让"先解析后改类型"也生效——
    # 内规判定按 ctype 匹配规则类别；此前只改前端 store 不回写合同 → 重跑仍用旧空类型 → 0 条。
    ctype: str | None = None
    # 一键审查（反馈 1）：/internal/stream 流尾部连跑常法并推 legal_start/legal_result/legal_error。
    # 默认 False = 现有分步调用零行为变化；/legal 独立端点保留（重跑/分步逃生舱）。
    run_legal: bool = False
    # 强制重审：同一份合同默认复用已有结论（多审批人看到同一结果、不重复烧 LLM）。
    # true 才重新跑；入口在前端只对决策层开放。
    force: bool = False


def _gate_dict(gate):
    if gate is None:
        return None
    return {
        "status": gate.status, "blocking": gate.blocking,
        "violations": [r.rule_id for r in gate.violations],
        "confirms": [r.rule_id for r in gate.confirms],
        "high_violations": [r.rule_id for r in gate.high_violations],
    }


def _rule_dict(r, *, condition: str | None = None, has_position: bool = False):
    return {"rule_id": r.rule_id, "name": r.name, "status": r.status.value, "severity": r.severity.value,
            "judge_method": r.judge_method.value, "evidence": r.evidence, "reason": r.reason,
            "remediation": r.remediation, "detail": r.detail,
            # 内规原文（规则库 condition / 描述），前端展示「内规依据」一行，产品决策要求 #2
            "condition": condition,
            # 立场标记（反馈 8 步骤3）：standard_position 非空 → 前端可出「按公司立场生成建议稿」。
            # 只透"是否有立场"布尔，不透立场全文（立场是谈判底牌，审查页无需展示）。
            "has_position": has_position}


def _condition_lookup(db: Session, rule_ids: list[str]) -> dict[str, str]:
    """批量取规则 condition（避免 N+1）。供 _rule_dict 注入「内规原文」。"""
    if not rule_ids:
        return {}
    repo = RuleRepository(db)
    out: dict[str, str] = {}
    for rid in rule_ids:
        r = repo.get_rule(rid)
        if r and r.condition:
            out[rid] = r.condition
    return out


def _position_lookup(db: Session, rule_ids: list[str]) -> dict[str, bool]:
    """批量取规则是否有立场（standard_position 非空）。供 _rule_dict 注入「按公司立场生成」显隐。"""
    if not rule_ids:
        return {}
    repo = RuleRepository(db)
    out: dict[str, bool] = {}
    for rid in rule_ids:
        r = repo.get_rule(rid)
        out[rid] = bool(r and r.standard_position)
    return out


def _company_verify_dict(facts: ExtractedFacts, settings) -> dict | None:
    """主体真实性核验（顾问层）：只在开关启用时返回非 None；失败/未配 token 如实降级、绝不阻断审查。

    查询词只含公司名/信用代码（公开工商信息，红线2）；结果只展示、不参与判定、不影响 gate（红线1）。
    """
    if not getattr(settings, "company_verify_enabled", False):
        return None
    from app.core.tools.company_verify import verify_company

    try:
        res = verify_company(facts.parties or [], settings=settings)
    except Exception as exc:  # noqa: BLE001 - 核验异常绝不拖垮内规审查
        import logging
        logging.getLogger(__name__).warning("主体核验异常（忽略，审查继续）：%s", exc)
        return {"enabled": True, "parties": [], "roles": [], "note": f"核验异常（{type(exc).__name__}），未核验。"}
    return {
        "enabled": res.enabled,
        "note": res.note,
        "roles": res.roles,
        "parties": [
            {"queried": p.queried, "verified": p.verified, "company_name": p.company_name,
             "credit_code": p.credit_code, "legal_person": p.legal_person,
             "registration_status": p.registration_status, "abnormal_list": p.abnormal_list,
             "warnings": p.warnings, "note": p.note}
            for p in res.parties
        ],
    }


def _latest_review(db, contract_id: int, review_id: int | None = None) -> ReviewRecord | None:
    """指定 id 且属于本合同 → 用它；否则取该合同最新一条（重跑覆盖与结论复用共用）。"""
    if review_id is not None:
        rec = db.get(ReviewRecord, review_id)
        if rec is not None and rec.contract_id == contract_id:
            return rec
    return db.execute(
        select(ReviewRecord).where(ReviewRecord.contract_id == contract_id)
        .order_by(ReviewRecord.id.desc()).limit(1)
    ).scalar_one_or_none()


@traced
def _persist(db, contract_id, result: ReviewResult, user, duration_ms=None, template_snapshot=None) -> int:
    rec = _latest_review(db, contract_id)
    if rec is not None:
        db.execute(delete(RuleResult).where(RuleResult.review_id == rec.id))
        db.execute(delete(LegalRisk).where(LegalRisk.review_id == rec.id))
        rec.depth = result.meta.get("depth")
        rec.route_model = result.meta.get("route")
        rec.gate_status = result.gate.status if result.gate else None
        rec.duration_ms = duration_ms
        rec.grounding_mode = getattr(result.legal, "grounding_mode", None)
        rec.template_snapshot = template_snapshot
    else:
        rec = ReviewRecord(contract_id=contract_id, depth=result.meta.get("depth"),
                           route_model=result.meta.get("route"),
                           gate_status=result.gate.status if result.gate else None, created_by=user,
                           duration_ms=duration_ms,
                           grounding_mode=getattr(result.legal, "grounding_mode", None),
                           template_snapshot=template_snapshot)
        db.add(rec)
        db.flush()
    for r in result.internal_rules:
        db.add(RuleResult(review_id=rec.id, rule_id=r.rule_id, status=r.status.value,
                          severity=r.severity.value, judge_method=r.judge_method.value,
                          evidence=r.evidence, reason=r.reason, remediation=r.remediation, detail=r.detail))
    for rk in result.legal.risks:
        db.add(LegalRisk(review_id=rec.id, level=rk.level, category=rk.category, clause_ref=rk.clause_ref,
                         problematic_text=rk.problematic_text, issue=rk.issue, legal_basis=rk.legal_basis,
                         basis_chunk_id=rk.basis_chunk_id,
                         basis_source=rk.basis_source, basis_origin=rk.basis_origin,
                         web_citations=[c.model_dump() for c in rk.web_citations] or None,
                         suggestion=rk.suggestion,
                         revised_text=rk.revised_text, confidence=rk.confidence))
    db.commit()
    return rec.id


@traced
def _persist_internal(db, contract_id, internal, *, depth, route_model, user, duration_ms=None,
                      template_snapshot=None, review_id: int | None = None) -> int:
    """分步审查第一步：落 ReviewRecord + RuleResult。同一合同重跑覆盖最新一条，不新建。

    重跑会清掉该条上的旧内规行和常法行（常法得再跑，避免内规已换、常法还是上一轮）。
    """
    rec = _latest_review(db, contract_id, review_id)
    if rec is not None:
        db.execute(delete(RuleResult).where(RuleResult.review_id == rec.id))
        db.execute(delete(LegalRisk).where(LegalRisk.review_id == rec.id))
        rec.depth = depth
        rec.route_model = route_model
        rec.gate_status = internal.gate.status if internal.gate else None
        rec.duration_ms = duration_ms
        rec.template_snapshot = template_snapshot
        rec.grounding_mode = None
    else:
        rec = ReviewRecord(contract_id=contract_id, depth=depth, route_model=route_model,
                           gate_status=internal.gate.status if internal.gate else None, created_by=user,
                           duration_ms=duration_ms, template_snapshot=template_snapshot)
        db.add(rec)
        db.flush()
    for r in internal.rules:
        db.add(RuleResult(review_id=rec.id, rule_id=r.rule_id, status=r.status.value,
                          severity=r.severity.value, judge_method=r.judge_method.value,
                          evidence=r.evidence, reason=r.reason, remediation=r.remediation, detail=r.detail))
    db.commit()
    return rec.id


@traced
def _attach_legal(db, review_id: int, legal) -> list:
    """分步审查第二步：把 ``LegalRisk`` 补到既有 review_id + 把 grounding_mode 补到 ReviewRecord；
    返回该记录已落库的内规行。

    重跑常法先清旧行再插入（对抗复核同款幂等）——互斥只挡住并发，挡不住第一次结束后再点一次。
    """
    db.execute(delete(LegalRisk).where(LegalRisk.review_id == review_id))
    for rk in legal.risks:
        db.add(LegalRisk(review_id=review_id, level=rk.level, category=rk.category, clause_ref=rk.clause_ref,
                         problematic_text=rk.problematic_text, issue=rk.issue, legal_basis=rk.legal_basis,
                         basis_chunk_id=rk.basis_chunk_id,
                         basis_source=rk.basis_source, basis_origin=rk.basis_origin,
                         web_citations=[c.model_dump() for c in rk.web_citations] or None,
                         suggestion=rk.suggestion,
                         revised_text=rk.revised_text, confidence=rk.confidence))
    # G4 落 grounding_mode 真值：前端冷加载历史时优先用本列，老记录 NULL 才回退反推
    mode = getattr(legal, "grounding_mode", None)
    if mode:
        rec = db.get(ReviewRecord, review_id)
        if rec is not None:
            rec.grounding_mode = mode
    db.commit()
    return db.execute(select(RuleResult).where(RuleResult.review_id == review_id)).scalars().all()


# ---------- 结果复用：同一份合同，多个审批人看到同一结论（不重复跑 LLM） ----------
# 背景：一份合同通常要过多道审批。每人点一次都重跑，既浪费 token，又因为模型非确定性
# 让不同审批人看到不同结论。这里以「合同」为复用键：已有落库结论且输入没变 → 直接返回。
# 结论失效条件（任何一项变了都不复用）：合同类型改变 / 敏感度路由档改变 / 制式模板改变 /
# 调用方显式 force（前端只对决策层开放「重新审查」）。重跑覆盖最新一条（_persist / _persist_internal）。

def _reuse_block_reason(db, c: Contract, body, rec: ReviewRecord) -> str | None:
    """不能复用的原因；None = 可以复用。"""
    if body.force:
        return "force"
    has_rules = db.execute(
        select(RuleResult.id).where(RuleResult.review_id == rec.id).limit(1)
    ).first()
    if has_rules is None:
        return "该记录没有内规结论"
    requested = (body.ctype or "").strip()
    if requested and requested != (c.ctype or ""):
        return "合同类型已变更"
    if rec.route_model and rec.route_model != route(_sensitivity(c.sensitivity)).tier.value:
        return "敏感度/路由档已变更"
    current_code = None
    if c.template_id:
        t = db.get(ContractTemplate, c.template_id)
        current_code = t.code if t is not None else None
    if (rec.template_snapshot or {}).get("code") != current_code:
        return "制式模板已变更"
    return None


def _reuse_meta(rec: ReviewRecord) -> dict:
    return {"review_id": rec.id, "created_by": rec.created_by, "depth": rec.depth,
            "created_at": rec.created_at.isoformat() if rec.created_at else None,
            "duration_ms": rec.duration_ms}


def _reuse_internal_payload(db, rec: ReviewRecord) -> dict:
    """把已落库的内规结论还原成 /internal 的响应形状（不重跑、不新建记录）。"""
    rules = db.execute(select(RuleResult).where(RuleResult.review_id == rec.id)
                       .order_by(RuleResult.id)).scalars().all()
    con = db.get(Contract, rec.contract_id)
    aux = contract_aux(con) if con is not None else {}
    repo = RuleRepository(db)
    internal, category = [], None
    for r in rules:
        rule = repo.get_rule(r.rule_id) if r.rule_id else None
        category = category or (rule.category_id if rule else None)
        internal.append(serialize_internal_row(r, rule))
    # 门槛与冷加载同一函数：blocking 按 compute_gate 口径（仅高危阻断），不再用 gate_status 反推
    gate = serialize_gate(rec.gate_status, rules)
    snap = rec.template_snapshot or None
    deviation = None
    if snap:
        deviation = {**snap, "template": {"code": snap.get("code"), "name": snap.get("name"),
                                          "version": snap.get("version")},
                     "deviation_clauses": []}
    return {"review_id": rec.id, "matched_category": category, "gate": gate, "internal": internal,
            "duration_ms": rec.duration_ms, "deviation": deviation,
            # 主体核验是顾问层的实时查询结果、不落库：复用轮次如实给 None（前端据此不展示该卡）
            "company_verify": None,
            "template_note": ("复用该合同已有审查结果（模板偏离统计来自原审查快照）" if snap else None),
            "reused": True, "reused_from": _reuse_meta(rec), **aux}


def _reuse_legal_payload(db, rec: ReviewRecord) -> dict | None:
    """已有常法结论 → 还原 /legal 的响应形状；没跑过常法返回 None。"""
    risks = db.execute(select(LegalRisk).where(LegalRisk.review_id == rec.id)
                       .order_by(LegalRisk.id)).scalars().all()
    if not risks:
        return None
    return {
        "review_id": rec.id,
        # 与实时 /legal 的 legal 块同形状（含 grounded / needs_human_review 派生、overall_risk 取落库最高等级）
        "legal": serialize_legal_block(list(risks), rec.grounding_mode),
        "meta": {"route": rec.route_model,
                 "adversarial_enabled": bool(getattr(get_settings(), "adversarial_review", False))},
        "duration_ms": rec.duration_ms,
        "reused": True, "reused_from": _reuse_meta(rec),
    }


def _audit_reuse(db, *, contract_id: int, rec: ReviewRecord, stage: str, user: str) -> None:
    """复用也要留痕：审批链上「谁在什么时候看了这条结论」可追溯。"""
    write_audit(db, kind="review", action="review_reused", user_id=user,
                contract_id=contract_id, ai_or_human="human",
                verdict={"review_id": rec.id, "stage": stage,
                         "origin_user": rec.created_by, "origin_depth": rec.depth})


def _review_text(c: Contract, facts: ExtractedFacts | None) -> str:
    """审查输入文本：优先用内容解析产出的 cleaned_text（AI 修复 OCR/错别字，修复点解析预览可核对），
    无修复则原文。判定层逻辑不受影响（红线1：修复是输入净化、与 LLM 抽取同级；勾稽/阈值仍纯代码）。"""
    return (getattr(facts, "cleaned_text", None) if facts is not None else None) or c.full_text or ""


@router.post("/{contract_id}")
@traced
def run_review(contract_id: int, body: ReviewRunRequest, db: Session = Depends(get_db),
               user: CurrentUser = Depends(get_current_user), chat=Depends(get_chat), retriever=Depends(get_retriever)):
    c = visible_contract(db, contract_id, user)
    facts = ExtractedFacts.model_validate(c.extracted_facts or {})
    try:
        sensitivity = Sensitivity(c.sensitivity)
    except ValueError:
        sensitivity = Sensitivity.GENERAL

    t0 = time.perf_counter()
    template, deviation, template_note = resolve_contract_template(db, c)
    _rt = _review_text(c, facts)
    legal_biz, legal_ocr_ctx, legal_ents = legal_context_parts(facts, _rt)
    lock = _lock_contract(contract_id)
    try:
        result = review_contract(db, ctype=_apply_ctype(db, c, body.ctype), facts=facts, full_text=_rt,
                                 depth=body.depth, sensitivity=sensitivity, relation=body.relation,
                                 retriever=retriever, internal_chat=chat, legal_chat=chat,
                                 audit_user=user.name, deviation=deviation,
                                 business_context=legal_biz, ocr_context=legal_ocr_ctx,
                                 known_entities=legal_ents)
        duration_ms = int((time.perf_counter() - t0) * 1000)
        _require_held(lock)
        # 软化不落库：落库前恢复原 severity（与分步路径同口径）。
        restore_severities(result.internal_rules, getattr(result, "context_applied", []) or [])
        review_id = _persist(db, contract_id, result, user.name, duration_ms=duration_ms,
                             template_snapshot=_snapshot(template, deviation))
        write_review_audit(db, result, contract_id=contract_id, user_id=user.name, model=result.meta.get("route"))
        _emit_review_events(db, contract_id, review_id, result.gate, result.legal)
        conds = _condition_lookup(db, [r.rule_id for r in result.internal_rules])
        poss = _position_lookup(db, [r.rule_id for r in result.internal_rules])
        return {
            "review_id": review_id, "matched_category": result.matched_category,
            "gate": _gate_dict(result.gate),
            "internal": [_rule_dict(r, condition=conds.get(r.rule_id), has_position=poss.get(r.rule_id, False)) for r in result.internal_rules],
            "legal": result.legal.model_dump(), "meta": result.meta,
            "deviation": _deviation_dict(template, deviation), "template_note": template_note,
            **contract_aux(c, facts),
        }
    finally:
        lock.release()


# ---- 第4 分步审查：内规 / 常法 各自独立触发（用户在接入页逐步推进）----

@router.post("/{contract_id}/internal")
@traced
def run_internal(contract_id: int, body: ReviewRunRequest, db: Session = Depends(get_db),
                 user: CurrentUser = Depends(get_current_user), chat=Depends(get_chat)):
    c = visible_contract(db, contract_id, user)
    # 多审批人协议：已有结论且输入没变 → 复用，不重跑不新建记录（审计留「谁看过」）
    rec = _latest_review(db, contract_id)
    if rec is not None and _reuse_block_reason(db, c, body, rec) is None:
        _audit_reuse(db, contract_id=contract_id, rec=rec, stage="internal", user=user.name)
        return _reuse_internal_payload(db, rec)
    facts = ExtractedFacts.model_validate(c.extracted_facts or {})
    sens = _sensitivity(c.sensitivity)
    t0 = time.perf_counter()
    template, deviation, template_note = resolve_contract_template(db, c)
    lock = _lock_contract(contract_id)
    try:
        internal = review_internal_step(db, ctype=_apply_ctype(db, c, body.ctype), facts=facts,
                                        full_text=_review_text(c, facts),
                                        relation=body.relation, sensitivity=sens, internal_chat=chat,
                                        deviation=deviation)
        duration_ms = int((time.perf_counter() - t0) * 1000)
        _require_held(lock)
        # 签约背景软化不落库：落库前恢复原 severity（冷加载永远显示系统原始判定，快照解释当次软化）。
        context_applied = list(getattr(internal, "context_applied", []) or [])
        restore_severities(internal.rules, context_applied)
        review_id = _persist_internal(db, contract_id, internal, depth=body.depth,
                                      route_model=route(sens).tier.value, user=user.name, duration_ms=duration_ms,
                                      template_snapshot=_snapshot(template, deviation),
                                      review_id=body.review_id)
        conds = _condition_lookup(db, [r.rule_id for r in internal.rules])
        poss = _position_lookup(db, [r.rule_id for r in internal.rules])
        return {"review_id": review_id, "matched_category": internal.matched_category,
                "gate": _gate_dict(internal.gate),
                "internal": [_rule_dict(r, condition=conds.get(r.rule_id), has_position=poss.get(r.rule_id, False)) for r in internal.rules],
                "company_verify": _company_verify_dict(facts, get_settings()),
                "duration_ms": duration_ms,
                "context_applied": context_applied,
                "deviation": _deviation_dict(template, deviation), "template_note": template_note,
                **contract_aux(c, facts)}
    finally:
        lock.release()


@router.post("/{contract_id}/internal/stream")
@traced
def run_internal_stream(contract_id: int, body: ReviewRunRequest, db: Session = Depends(get_db),
                        user: CurrentUser = Depends(get_current_user), chat=Depends(get_chat),
                        retriever=Depends(get_retriever)):
    """内规审查 SSE 流式：**逐条规则判定推真实进度**（done/total），末尾推完整结果并落库。

    run_legal=True（一键审查）时流尾部连跑常法：legal_start → review_legal_step →
    legal_result（复用 /legal 的落库/审计/webhook 原语义）或 legal_error（不吞错）。"""
    c = visible_contract(db, contract_id, user)
    # 复用：已有内规结论且输入没变 → 直接推一次 result（不重跑、不新建记录）。
    # 若要连跑常法，则常法也必须已有结论才走复用；否则落到正常流程重跑。
    rec = _latest_review(db, contract_id)
    if rec is not None and _reuse_block_reason(db, c, body, rec) is None:
        legal_payload = _reuse_legal_payload(db, rec) if body.run_legal else None
        if not body.run_legal or legal_payload is not None:
            _audit_reuse(db, contract_id=contract_id, rec=rec, stage="internal", user=user.name)
            payload = _reuse_internal_payload(db, rec)

            def _reuse_gen():
                yield f"data: {json.dumps({'phase': 'result', 'data': payload}, ensure_ascii=False)}\n\n"
                if legal_payload is not None:
                    yield f"data: {json.dumps({'phase': 'legal_result', 'data': legal_payload}, ensure_ascii=False)}\n\n"

            return StreamingResponse(_reuse_gen(), media_type="text/event-stream")
    facts = ExtractedFacts.model_validate(c.extracted_facts or {})
    sens = _sensitivity(c.sensitivity)
    settings = get_settings()
    internal_chat = _maybe_agent_chat(settings, chat, "internal", ())
    ctype, full_text, relation = _apply_ctype(db, c, body.ctype), _review_text(c, facts), body.relation
    depth, route_model, user_name = body.depth, route(sens).tier.value, user.name
    run_legal_flag = body.run_legal
    # 签约背景区块（反馈 4）：从 facts 渲染一次，内规（引擎注入）与常法（review_legal_step 参数）共用。
    biz_ctx = format_business_context(facts)
    # 常法上下文：签约背景+立场 / OCR / 已知主体分开传，由 prepare_outbound 统一预算+脱敏（F-02）。
    legal_ctx, legal_ocr, legal_entities = legal_context_parts(facts, full_text)
    # 制式合同：与声明模板确定性 diff（纯代码 红线1）；零实质偏离 → 预置内容免审（仅确定性照跑）。
    template, deviation, template_note = resolve_contract_template(db, c)
    zero_dev = deviation is not None and deviation.zero_substantive and not deviation.low_consistency
    aux = contract_aux(c, facts, ctype)    # 类型方向提示 + 跨条款对账提示（不计门槛）
    # 模板降级成纯值再进生成器：ORM 对象跨会话用会踩 expired-attribute 的雷（下面 gen 里
    # 换了自己的会话）。这两个函数只要 code/name/version 三个字段。
    tpl = SimpleNamespace(code=template.code, name=template.name,
                          version=template.version) if template is not None else None
    # 在返回 SSE 之前拿锁：拿不到直接 409，而不是 200 里夹一条 error 事件。
    # 一键审查（run_legal）的常法阶段也在这把锁里：TTL 15 分钟覆盖内规 + 常法。
    lock = _lock_contract(contract_id)

    def _sse(obj: dict) -> str:
        return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"

    def _legal_stage(sdb, review_id: int | None):
        """一键审查的常法阶段（反馈 1）：复用 review_legal_step 与 /legal 端点的落库/审计/webhook 原语义。

        review_id=None（类型未匹配规则类、无内规记录）时照常跑常法但不落库不回传 id，
        前端按"仅常法结果"展示，用户可改类型后重跑内规补齐。"""
        if not run_legal_flag:
            return
        yield _sse({"phase": "legal_start"})
        lt0 = time.perf_counter()
        # 常法 token 流百分比（反馈·常法进度）：reviewer 按累计产出字符回调，换算成"模型生成中"
        # 近似进度推给前端（分母=按深度档预估输出字符量；进度封顶 95%，JSON 解析成功由 legal_result 跳 100%）。
        # 口径诚实：标"模型生成中"，非精确完成度。约每 300 字符推一次，节流防刷屏。
        est = 1600 if depth == "初筛" else 5200   # 预估输出字符数（初筛 2-4 条风险 / 专家逐条深审）
        state = {"last": 0}

        def _on_token(chars: int):
            pct = min(95, int(chars / est * 100))
            if pct > state["last"]:
                state["last"] = pct
                # 生成器内嵌套 yield：用列表收集，return 前一并推
                pending.append({"phase": "legal_progress", "pct": pct})

        pending: list[dict] = []
        # 常法 LLM 80 秒级：开跑前把连接还掉（内规落库已提交），别攥着事务被服务端掐断。
        release_conn(sdb)
        try:
            legal = review_legal_step(full_text=full_text, ctype=ctype, depth=depth, sensitivity=sens,
                                      retriever=retriever, legal_chat=chat, audit_db=sdb, audit_user=user_name,
                                      business_context=legal_ctx, on_token=_on_token,
                                      ocr_context=legal_ocr, known_entities=legal_entities)
            for ev in pending:
                yield _sse(ev)
        except Exception as exc:  # noqa: BLE001 - SSE 流内不吞错：如实推 legal_error，前端走错误 UI
            import logging
            logging.getLogger(__name__).warning("一键审查常法阶段失败：%s", exc)
            yield _sse({"phase": "legal_error", "detail": f"常法审查失败（{type(exc).__name__}），可点 ③ 重试"})
            return
        legal_ms = int((time.perf_counter() - lt0) * 1000)
        if not lock.still_held():
            yield _sse({"phase": "legal_error", "detail": str(LockLost(contract_id))})
            return
        if review_id is not None:
            internal_rows = _attach_legal(sdb, review_id, legal)
            rec = sdb.get(ReviewRecord, review_id)
            write_review_audit_step(sdb, contract_id=contract_id, review_id=review_id, legal=legal,
                                    gate_status=rec.gate_status if rec else None, internal_rows=internal_rows,
                                    user_id=user_name, model=route_model, route=route_model)
            _emit_review_events(sdb, contract_id, review_id, None, legal)
        yield _sse({"phase": "legal_result", "data": {
            "review_id": review_id, "legal": legal.model_dump(),
            "meta": {"route": route_model,
                     "adversarial_enabled": bool(getattr(settings, "adversarial_review", False))},
            "duration_ms": legal_ms}})

    def gen():
        try:
            t0 = time.perf_counter()
            if deviation is not None:
                # 制式偏离摘要先推：前端即时出「免审/偏离」横幅，不等逐条判定
                yield _sse({"phase": "template", "zero_deviation": zero_dev,
                            "deviation": _deviation_dict(tpl, deviation)})
            # 生成器**自己开一个会话**：注入的 db 是请求级的，而 SSE 的 body 是在依赖清理之后
            # 才被消费的（FastAPI ≥0.106 的 yield 依赖在响应发送前就退出）。
            with new_session_like(db) as sdb:
                yield from _stream_rules(sdb, t0)
        finally:
            lock.release()

    def _stream_rules(sdb, t0):
        match = match_category(sdb, ctype, relation)
        if match.category_id is None:
            release_conn(sdb)
            yield _sse({"phase": "result", "data": {
                "matched_category": None, "gate": None, "internal": [],
                "company_verify": _company_verify_dict(facts, settings),
                "duration_ms": int((time.perf_counter() - t0) * 1000),
                "deviation": _deviation_dict(tpl, deviation), "template_note": template_note,
                **aux}})
            if run_legal_flag:
                yield from _legal_stage(sdb, None)
            return
        rules = [r for r in RuleRepository(sdb).list_rules(category_id=match.category_id, enabled_only=True)
                 if getattr(r, "enabled", True) is not False]
        # 判定在线程池里跑：把规则从会话里摘出来，任何漏加载的属性会当场 DetachedInstanceError，
        # 而不是几个线程静默共用一个 Session（那种错只在生产偶发，最难查）。
        sdb.expunge_all()
        # 规则已在内存。判定阶段是几十秒 LLM，不能攥着事务（漏还 = 90 秒掐断 + 占满 PgBouncer 槽）。
        release_conn(sdb)
        if zero_dev:
            # 零实质偏离：只跑确定性执行器（价税/日期/主体/份数/保证金——每单填的数模板管不到 红线1），
            # LLM/混合规则全免（预置内容已审定）。未知 judge_method 保留（judge_one 转需确认，不调 LLM）。
            from app.core.rules.enums import JudgeMethod
            kept = []
            for r in rules:
                try:
                    if JudgeMethod(r.judge_method) == JudgeMethod.DETERMINISTIC:
                        kept.append(r)
                except ValueError:
                    kept.append(r)
            yield _sse({"phase": "template_skip", "skipped_llm": len(rules) - len(kept),
                        "kept_deterministic": len(kept)})
            rules = kept
        engine = build_engine(sens, internal_chat, settings, business_context=biz_ctx)
        total = len(rules)
        results: list = [None] * total
        workers = max(1, min(getattr(settings, "rule_concurrency", 8), total))
        if workers <= 1:
            for i, rule in enumerate(rules):
                results[i] = engine.judge_one(rule, facts, full_text)
                yield _sse({"phase": "rule", "done": i + 1, "total": total, "name": rule.name})
        else:
            # 并发判定（线程安全：规则间无依赖、LLMClient 每次新建）；按原 index 归位保序——
            # gate/落库/前端展示顺序与串行一致，SSE 按完成先后推 done/total 真实进度。
            with ThreadPoolExecutor(max_workers=workers) as pool:
                judge = provider_store.scoped(engine.judge_one)
                futures = {pool.submit(judge, rule, facts, full_text): i
                           for i, rule in enumerate(rules)}
                done = 0
                for fut in as_completed(futures):
                    i = futures[fut]
                    results[i] = fut.result()
                    done += 1
                    yield _sse({"phase": "rule", "done": done, "total": total, "name": rules[i].name})
        from app.services.context_inject import apply_context_softening
        context_applied = apply_context_softening(results, facts)   # 软化在 gate 之前（gate 读软化后 severity）
        gate = compute_gate(results, settings.gate_block_only_high_severity)
        internal = SimpleNamespace(matched_category=match.category_id, gate=gate, rules=results)
        duration_ms = int((time.perf_counter() - t0) * 1000)
        # 软化不落库：落库前恢复原 severity（冷加载显示系统原始判定；context_applied 快照进响应+审计）
        restore_severities(results, context_applied)
        if not lock.still_held():
            yield _sse({"phase": "error", "detail": str(LockLost(contract_id))})
            return
        review_id = _persist_internal(sdb, contract_id, internal, depth=depth,
                                      route_model=route_model, user=user_name, duration_ms=duration_ms,
                                      template_snapshot=_snapshot(tpl, deviation),
                                      review_id=body.review_id)
        conds = _condition_lookup(sdb, [r.rule_id for r in results])
        poss = _position_lookup(sdb, [r.rule_id for r in results])
        yield _sse({"phase": "result", "data": {
            "review_id": review_id, "matched_category": match.category_id, "gate": _gate_dict(gate),
            "internal": [_rule_dict(r, condition=conds.get(r.rule_id), has_position=poss.get(r.rule_id, False)) for r in results],
            "company_verify": _company_verify_dict(facts, settings),
            "duration_ms": duration_ms,
            "context_applied": context_applied,
            "deviation": _deviation_dict(tpl, deviation), "template_note": template_note,
            **aux}})
        yield from _legal_stage(sdb, review_id)

    return StreamingResponse(gen(), media_type="text/event-stream")


@router.post("/{contract_id}/legal")
@traced
def run_legal(contract_id: int, body: ReviewRunRequest, db: Session = Depends(get_db),
              user: CurrentUser = Depends(get_current_user), chat=Depends(get_chat), retriever=Depends(get_retriever)):
    c = visible_contract(db, contract_id, user)
    # 复用：该合同已有常法结论且输入没变 → 返回同一份结果（多审批人看到相同风险点）
    target = (db.get(ReviewRecord, body.review_id) if body.review_id is not None
              else _latest_review(db, contract_id))
    if target is not None and target.contract_id == contract_id \
            and _reuse_block_reason(db, c, body, target) is None:
        payload = _reuse_legal_payload(db, target)
        if payload is not None:
            _audit_reuse(db, contract_id=contract_id, rec=target, stage="legal", user=user.name)
            return payload
    sens = _sensitivity(c.sensitivity)
    t0 = time.perf_counter()
    facts = ExtractedFacts.model_validate(c.extracted_facts or {})
    ft = _review_text(c, facts)
    legal_ctx, legal_ocr, legal_entities = legal_context_parts(facts, ft)
    ctype = _apply_ctype(db, c, body.ctype)
    rec = None
    if body.review_id is not None:
        rec = db.get(ReviewRecord, body.review_id)
        if rec is None or rec.contract_id != contract_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="审查记录不存在或与合同不匹配")
    # 合同/审查记录已读完。常法 LLM 80 秒级；retriever=None 走 fallback 时 search() 不会还连接。
    release_conn(db)
    lock = _lock_contract(contract_id)
    try:
        legal = review_legal_step(full_text=ft, ctype=ctype,
                                  depth=body.depth, sensitivity=sens,
                                  retriever=retriever, legal_chat=chat, audit_db=db, audit_user=user.name,
                                  business_context=legal_ctx, ocr_context=legal_ocr,
                                  known_entities=legal_entities)
        duration_ms = int((time.perf_counter() - t0) * 1000)
        _require_held(lock)
        route_model = route(sens).tier.value
        # 分步落库：把常法结果补到 /internal 建好的同一条 ReviewRecord 上 + 合规留痕
        if rec is not None:
            internal_rows = _attach_legal(db, rec.id, legal)
            write_review_audit_step(db, contract_id=contract_id, review_id=rec.id, legal=legal,
                                    gate_status=rec.gate_status, internal_rows=internal_rows,
                                    user_id=user.name, model=route_model, route=route_model)
            _emit_review_events(db, contract_id, rec.id, None, legal)
        return {"review_id": body.review_id, "legal": legal.model_dump(),
                "meta": {"route": route_model,
                         # SPEC-19：对抗复核开关透出（前端据此显示「对抗复核」按钮；/settings/app 仅 admin 可读，
                         # 审查页不能依赖它）。False 时前端不显示入口；侥幸调用仍有 409 兜底。
                         "adversarial_enabled": bool(getattr(get_settings(), "adversarial_review", False))},
                "duration_ms": duration_ms}
    finally:
        lock.release()


@router.post("/{review_id}/adversarial")
@traced
def run_adversarial(review_id: int, db: Session = Depends(get_db),
                    user: CurrentUser = Depends(get_current_user),
                    chat=Depends(get_chat), retriever=Depends(get_retriever)):
    """多智能体对抗复核（SPEC-19，默认关）：对常法发现做挑战者质疑 + 漏报猎人补漏 + 代码仲裁。

    显式触发（不自动跑、不隐式烧 token）；幂等（重跑覆盖旧裁决）；裁决只标注不删除。
    409：开关未启用 / 未跑常法步 / 外法域合同不适用。
    """
    from app.services.adversarial_review import run_adversarial_review

    rec = visible_review(db, review_id, user)   # 归属校验在前
    settings = get_settings()
    if not getattr(settings, "adversarial_review", False):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="对抗复核未启用（可在「设置 → 智能体」开启）")
    lock = _lock_contract(rec.contract_id)
    try:
        result = run_adversarial_review(db, review_id, chat=chat, retriever=retriever,
                                        settings=settings, user=user.name,
                                        still_held=lock.still_held)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except LockLost as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    finally:
        lock.release()
    return {"review_id": review_id, **result}


class PositionSuggestIn(BaseModel):
    rule_id: str
    contract_id: int


@router.post("/{review_id}/position-suggest")
@traced
def position_suggest(review_id: int, body: PositionSuggestIn, db: Session = Depends(get_db),
                     user: CurrentUser = Depends(get_current_user), chat=Depends(get_chat)):
    """按公司立场生成建议稿（反馈 8 步骤3）：对该条内规的 standard_position 调一次 LLM
    产出可直接套用的替换文本。显式点击触发（不自动跑、不隐式烧 token，对齐关键信息提炼先例）。

    红线3：立场全部来自 standard_position（playbook 真实填值）；立场为空 → 409 不编造。
    红线2：经 select_provider 分级路由 + maybe_redact 脱敏（涉密走合规端点）。
    404：review/合同/规则不存在或不匹配。409：该规则无立场（playbook 未填）。
    """
    from app.services.position_negotiator import resolve_position

    rec = visible_review(db, review_id, user)
    if rec.contract_id != body.contract_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="审查记录不存在或与合同不匹配")
    c = visible_contract(db, body.contract_id, user)
    rule = RuleRepository(db).get_rule(body.rule_id)
    if rule is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="规则不存在")
    position = resolve_position(rule.standard_position, scenario=None)
    if not position:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="该规则未设公司立场（playbook 未填），按通用整改建议处理")

    # 该条判定结果（取这条 review 里该规则的行），作 before/上下文
    row = db.execute(select(RuleResult).where(
        RuleResult.review_id == review_id, RuleResult.rule_id == body.rule_id)).scalars().first()
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="该规则不在本次审查结果中")

    sens = _sensitivity(c.sensitivity)
    facts = ExtractedFacts.model_validate(c.extracted_facts or {})
    full_text = _review_text(c, facts)
    # 红线2：脱敏外送（含商业秘密/外发外部端点先脱敏），输出按 mapping 还原
    from app.core.llm.router import maybe_redact, select_provider
    _, provider = select_provider(sens)
    send_text, mapping, _, _ = maybe_redact(sens, full_text, provider=provider)

    from app.services.position_negotiator import _first, _STANCE_KEYS, _CLAIM_KEYS, _FALLBACK_KEYS, _FLOOR_KEYS
    stance = _first(position, _STANCE_KEYS)
    claim = _first(position, _CLAIM_KEYS) or stance
    fallback = _first(position, _FALLBACK_KEYS)
    floor = _first(position, _FLOOR_KEYS)
    position_block = f"立场「{stance}」；主张条款「{claim}」"
    if fallback:
        position_block += f"；可让渡至「{fallback}」"
    if floor:
        position_block += f"；底线「{floor}」（不可突破）"

    prompt = (
        "你是公司合同谈判起草助手。基于公司 playbook 立场，把下面这条内规违反对应的合同条款改写成"
        "可直接套用的替换文本（成稿语言，不是整改方向）。\n"
        f"内规名称：{rule.name}\n违反判定条件：{rule.condition}\n"
        f"当前问题：{row.reason or ''}\n原文证据：{row.evidence or ''}\n"
        f"【公司立场】{position_block}\n\n"
        "只返回 JSON：{\"revised_text\":\"改写后的合同条款原文\",\"rationale\":\"一句话说明依据了立场哪一点\"}"
    )
    messages = [{"role": "system", "content": "你是公司合同谈判起草助手，严格按给定立场出成稿，不编造立场之外的主张。"},
                {"role": "user", "content": f"{prompt}\n\n合同全文：\n{send_text[:4000]}"}]
    try:
        if chat is not None:
            raw = chat(messages, sens)
        else:
            raw = provider_store.client_for(provider).chat(messages, json_mode=True)
        data = json.loads(raw)
    except Exception as exc:  # noqa: BLE001
        import logging
        logging.getLogger(__name__).warning("立场生成失败 rule=%s: %s", body.rule_id, exc)
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="立场生成失败（模型暂不可用），请重试或转人工")

    from app.core.llm.redactor import restore
    revised = restore(str(data.get("revised_text") or ""), mapping).strip()
    rationale = restore(str(data.get("rationale") or ""), mapping).strip()
    if not revised:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="模型未返回可用建议稿，请重试或转人工")

    from app.audit.audit_log import write_audit
    write_audit(db, kind="review", action="position_suggest", user_id=user.name,
                contract_id=body.contract_id, ai_or_human="ai",
                verdict={"review_id": review_id, "rule_id": body.rule_id, "len": len(revised)},
                basis={"stance": stance, "rationale_preview": rationale[:80]},
                route=route(sens).tier.value)
    return {"rule_id": body.rule_id, "revised_text": revised, "rationale": rationale,
            "stance": stance, "route": route(sens).tier.value}


@router.get("/{review_id}")
@traced
def get_review(review_id: int, db: Session = Depends(get_db), user: CurrentUser = Depends(get_current_user)):
    rec = visible_review(db, review_id, user)
    repo = RuleRepository(db)
    rules = db.execute(select(RuleResult).where(RuleResult.review_id == review_id)).scalars().all()
    risks = db.execute(select(LegalRisk).where(LegalRisk.review_id == review_id)).scalars().all()
    internal = []
    for r in rules:
        rule = repo.get_rule(r.rule_id) if r.rule_id else None
        internal.append(serialize_internal_row(r, rule))
    # G4 grounding_mode 真值：历史冷加载时优先用本列（无 = 老记录 NULL，前端回退反推）。
    # 单层 dict 结构供前端读 d.grounding_mode（与 LegalReviewResult.grounding_mode 一致命名）。
    con = db.get(Contract, rec.contract_id)
    return {
        "review_id": rec.id, "contract_id": rec.contract_id, "depth": rec.depth,
        "gate_status": rec.gate_status, "route": rec.route_model, "internal": internal,
        # 溯源（多审批人复用同一结论时，前端要显示「谁的、什么时候的」）
        "created_by": rec.created_by,
        "created_at": rec.created_at.isoformat() if rec.created_at else None,
        "duration_ms": rec.duration_ms,
        "grounding_mode": rec.grounding_mode,
        # 冷加载诚实回传（决策可信度）：常法是否已审（grounding_mode 非空=已落库）；
        # 未审时前端必须显示「待常法审查」，不得渲染成低风险。
        "legal_reviewed": rec.grounding_mode is not None,
        "sensitivity": con.sensitivity if con else "一般国内",
        # 制式合同偏离快照（0013）：历史冷加载渲染「预置内容免审/偏离摘要」徽标；非标为 None。
        "template_snapshot": rec.template_snapshot,
        # SPEC-19：对抗复核开关透出（冷加载路径，/settings/app 仅 admin 可读，审查页据此显示入口）
        "adversarial_enabled": bool(getattr(get_settings(), "adversarial_review", False)),
        # problematic_text/revised_text 必须回传：前端 AnnotatedDoc 靠 problematic_text 在原文定位常法批注、
        # 做条目↔原文跳转；TrackChangesDoc 用 revised_text/suggestion 叠加修订。漏了则历史冷加载无常法高亮。
        # basis_source / web_citations（0003 新增）：联网检索的法条来源，让 LegalPanel 展示可点击官方链接。
        # 逐条与实时 LegalRiskOut 同形状（含 grounded / needs_human_review 派生、对抗复核裁决 0014）
        "legal": [serialize_legal_risk(x, rec.grounding_mode) for x in risks],
        # 门槛、整体风险与实时路径同口径由后端给出，前端不再反推（冷加载 / 复用 / 实时三路径一致）
        "gate": serialize_gate(rec.gate_status, rules),
        "legal_overall_risk": overall_risk(risks, rec.grounding_mode) if rec.grounding_mode is not None else None,
        **(contract_aux(con) if con is not None else {}),
    }


_DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@router.get("/{review_id}/export.docx")
@traced
def export_redline(review_id: int, db: Session = Depends(get_db),
                   user: CurrentUser = Depends(get_current_user)):
    """导出带批注的 Word 红线（FR-4.7-04）。纯代码生成，不调 LLM。"""
    visible_review(db, review_id, user)   # 归属校验：他人的审查记录不外带
    try:
        data, fname = build_redline_docx(db, review_id)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    from app.audit.audit_log import write_audit
    write_audit(db, kind="export", action="export_redline_docx", user_id=user.name, ai_or_human="human",
                verdict={"review_id": review_id, "filename": fname})
    headers = {
        "Content-Disposition": f"attachment; filename=redline.docx; filename*=UTF-8''{quote(fname)}",
    }
    return StreamingResponse(io.BytesIO(data), media_type=_DOCX_MIME, headers=headers)
