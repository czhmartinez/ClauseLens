"""审查结果统一序列化：实时路径、冷加载（GET /review/{id}）、复用（/internal·/legal 命中已有记录）共用同一口径。

口径只放后端一处：落库行 → 本模块 → 响应。gate.blocking 与 compute_gate 一致（仅高危阻断），
grounded / needs_human_review / 整体风险由后端给出，前端只做形状映射。

needs_human_review / grounded 没有落库列，按落库字段派生（与 core/legal/reviewer.py 的赋值规则一一对应）：
  - grounded：命中法条库 chunk，或联网 citation 非空。
  - needs_human_review：整次常法为 web_search / ungrounded（这两种模式下 reviewer 对每条都置 True）；
    或单条未 grounded；或置信度低于阈值；或漏报猎人补漏、或依据为系统按议题匹配（basis_origin=derived，须复核）。
  已知下界：库内命中模式里「LLM 未给依据、按议题检索派生」的条目 reviewer 置 True，但落库后与
  「LLM 自带 chunk_id」不可区分，冷加载按 False 给出——补救需新增一列，见交付报告。
"""
from __future__ import annotations

from app.request_tracing import traced

from typing import Iterable

from app.config import get_settings
from app.core.rules.enums import JudgeMethod, RuleStatus, Severity
from app.core.rules.executors.base import RuleResult
from app.core.rules.gate import Gate, compute_gate
from app.core.parsing.models import ExtractedFacts
from app.schemas.legal import (
    NEEDS_REVIEW, LawCitation, LegalReviewResult, LegalRiskOut, no_basis_without_risks,
)

# 与 core/legal/reviewer.py LegalReviewer(min_confidence=0.5) 默认值一致
LEGAL_MIN_CONFIDENCE = 0.5
_LEVEL_ORDER = {"低": 1, "中": 2, "高": 3}


@traced
def gate_to_dict(gate: Gate | None) -> dict | None:
    """Gate → 响应 dict（violations 等给 rule_id 列表，与实时路径 review._gate_dict 同形状）。"""
    if gate is None:
        return None
    return {
        "status": gate.status, "blocking": gate.blocking,
        "violations": [r.rule_id for r in gate.violations],
        "confirms": [r.rule_id for r in gate.confirms],
        "high_violations": [r.rule_id for r in gate.high_violations],
    }


def _rule_result(row) -> RuleResult:
    return RuleResult(
        rule_id=row.rule_id or "", name="", status=RuleStatus(row.status),
        judge_method=JudgeMethod(row.judge_method), severity=Severity(row.severity),
        evidence=row.evidence, reason=row.reason, remediation=row.remediation, detail=row.detail,
    )


@traced
def serialize_gate(gate_status: str | None, rule_rows: Iterable) -> dict | None:
    """落库行 → gate。列表与 blocking 由 compute_gate 重算（含 advisory 排除、抽取失败降级），
    status 取落库真值（当时可能带抽取状态等重算拿不到的上下文）。无 gate_status 视为未跑内规。"""
    if not gate_status:
        return None
    results = [_rule_result(r) for r in rule_rows]
    gate = compute_gate(results, get_settings().gate_block_only_high_severity)
    gate.status = gate_status
    return gate_to_dict(gate)


@traced
def serialize_internal_row(r, rule) -> dict:
    """RuleResult 落库行（+规则库行）→ 内规结果 dict；冷加载与复用共用。"""
    return {
        "rule_id": r.rule_id, "name": rule.name if rule else None, "status": r.status,
        "severity": r.severity, "judge_method": r.judge_method, "evidence": r.evidence,
        "reason": r.reason, "remediation": r.remediation, "detail": r.detail,
        # 内规原文（condition）：问题条目下方展示「内规依据」一行
        "condition": rule.condition if rule else None,
        # 立场标记：只透「是否有立场」，不透立场全文（谈判底牌）
        "has_position": bool(rule and rule.standard_position),
    }


@traced
def derive_grounded(basis_chunk_id, web_citations) -> bool:
    return basis_chunk_id is not None or bool(web_citations)


@traced
def derive_needs_human_review(row, grounding_mode: str | None) -> bool:
    cites = row.web_citations or []
    if not derive_grounded(row.basis_chunk_id, cites):
        return True
    if grounding_mode in ("web_search", "ungrounded") or cites:
        return True
    if row.adv_origin == "hunter" or getattr(row, "basis_origin", None) == "derived":
        return True
    conf = row.confidence
    return isinstance(conf, (int, float)) and conf < LEGAL_MIN_CONFIDENCE


@traced
def serialize_legal_risk(row, grounding_mode: str | None) -> dict:
    """LegalRisk 落库行 → 与实时 LegalRiskOut.model_dump() 同形状的 dict。"""
    out = LegalRiskOut(
        level=row.level, category=row.category or "other", clause_ref=row.clause_ref,
        problematic_text=row.problematic_text, issue=row.issue, legal_basis=row.legal_basis,
        basis_chunk_id=row.basis_chunk_id, basis_source=row.basis_source,
        web_citations=[LawCitation.model_validate(c) for c in (row.web_citations or [])],
        suggestion=row.suggestion, revised_text=row.revised_text, confidence=row.confidence,
        grounded=derive_grounded(row.basis_chunk_id, row.web_citations),
        needs_human_review=derive_needs_human_review(row, grounding_mode),
        adv_verdict=row.adv_verdict, adv_reason=row.adv_reason, adv_origin=row.adv_origin,
        basis_origin=getattr(row, "basis_origin", None),
    )
    return out.model_dump()


@traced
def overall_risk(risk_rows: Iterable, grounding_mode: str | None = None) -> str:
    """无依据且未生成风险项的审查不能按低风险回显（与 LegalReviewResult 同一规则）。"""
    levels = [r.level for r in risk_rows]
    if no_basis_without_risks(levels, grounding_mode):
        return NEEDS_REVIEW
    return max(levels, key=lambda lv: _LEVEL_ORDER.get(lv, 0)) if levels else "低"


@traced
def serialize_legal_block(risk_rows: list, grounding_mode: str | None) -> dict:
    """/legal 响应里的 legal 块（与 LegalReviewResult.model_dump() 同键）。"""
    risks = [LegalRiskOut.model_validate(serialize_legal_risk(r, grounding_mode)) for r in risk_rows]
    block = LegalReviewResult(
        overall_risk=overall_risk(risk_rows, grounding_mode), risks=risks,
        abstained=any(r.needs_human_review for r in risks),
        grounding_mode=grounding_mode or "ungrounded",
    ).model_dump()
    return block


@traced
def contract_aux(contract, facts: ExtractedFacts | None = None, ctype: str | None = None) -> dict:
    """内规步响应的两项顾问信息（纯代码、按合同现算、不落库，不计入门槛）：
    - ctype_warning：合同类型与我方买卖方向冲突 / 集团内部关联交易的提示（只提示不改类型）；
    - cross_clause_hints：跨条款对账提示（数量/生效/附件口径）。
    文本口径与审查一致：AI 修复后的 cleaned_text 优先，否则原文。实时、冷加载、复用三路径共用。"""
    from app.core.parsing.cross_clause import find_cross_clause_hints
    from app.core.parsing.party_direction import ctype_warning_for

    if facts is None:
        facts = ExtractedFacts.model_validate(getattr(contract, "extracted_facts", None) or {})
    text = getattr(facts, "cleaned_text", None) or getattr(contract, "full_text", "") or ""
    return {
        "ctype_warning": ctype_warning_for(ctype if ctype is not None else getattr(contract, "ctype", None),
                                           facts, text),
        "cross_clause_hints": find_cross_clause_hints(text),
    }
