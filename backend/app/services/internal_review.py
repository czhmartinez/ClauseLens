"""内规审核服务（T3.10）：类型匹配 → 引擎 run → 门槛。"""
from __future__ import annotations

from app.request_tracing import traced

from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.llm.router import Sensitivity
from app.core.parsing.models import ExtractedFacts
from app.core.rules.ctype_match import MatchResult, match_category
from app.core.rules.engine import RuleEngine
from app.core.rules.enums import JudgeMethod
from app.core.rules.executors.base import RuleResult
from app.core.rules.executors.deterministic import DeterministicExecutor
from app.core.rules.executors.hybrid import HybridExecutor
from app.core.rules.executors.llm_rule import ChatFn, INTERNAL_MAX_CHARS, LLMRuleExecutor
from app.core.rules.gate import Gate, compute_gate
from app.core.rules.repository import RuleRepository
from app.db import release_conn


@dataclass
class InternalResult:
    matched_category: str | None
    match: MatchResult
    gate: Gate | None
    rules: list[RuleResult] = field(default_factory=list)
    # 制式合同偏离报告（template_deviation.DeviationReport，透传给端点展示 + snapshot 落库）
    deviation: object | None = None
    # 签约背景软化快照（反馈 4）：[{rule_id,name,from,to,context_text}]；软化为内存态不落库，
    # 端点据此渲染「已考虑签约背景 · 原判定 X 级」chip + 审计快照（可解释当次为何软化）。
    context_applied: list[dict] = field(default_factory=list)


@traced
def build_engine(sensitivity: Sensitivity = Sensitivity.GENERAL, chat: ChatFn | None = None, settings=None,
                 business_context: str = "", max_chars: int | None = INTERNAL_MAX_CHARS) -> RuleEngine:
    settings = settings or get_settings()
    return RuleEngine({
        JudgeMethod.DETERMINISTIC: DeterministicExecutor(settings),
        JudgeMethod.LLM: LLMRuleExecutor(sensitivity=sensitivity, chat=chat, business_context=business_context, max_chars=max_chars),
        JudgeMethod.HYBRID: HybridExecutor(sensitivity=sensitivity, chat=chat, business_context=business_context, max_chars=max_chars),
    })


@traced
def review_internal(
    db: Session, ctype: str, facts: ExtractedFacts, full_text: str, *,
    relation: str | None = None, sensitivity: Sensitivity = Sensitivity.GENERAL,
    chat: ChatFn | None = None, settings=None, skip_llm: bool = False,
    deviation=None,
) -> InternalResult:
    """内规审查。``deviation``（制式合同偏离报告）零实质偏离且一致率达标时自动
    skip_llm——确定性执行器永远照跑（红线1），预置内容免审由 diff 决定、不由声明决定。
    签约背景（facts.business_context，反馈 4）：注入 LLM/hybrid 判定 prompt（脱敏后），
    判定后按「reason 点名背景条目」软化 severity 一级（内存态，gate 随软化；软化不落库——
    端点落库前用 context_applied 快照恢复原值）。"""
    settings = settings or get_settings()
    if deviation is not None and deviation.zero_substantive and not deviation.low_consistency:
        skip_llm = True
    match = match_category(db, ctype, relation)
    if match.category_id is None:
        release_conn(db)
        return InternalResult(matched_category=None, match=match, gate=None, rules=[], deviation=deviation)

    from app.services.context_inject import apply_context_softening, format_business_context
    biz_ctx = format_business_context(facts)
    rules = RuleRepository(db).list_rules(category_id=match.category_id, enabled_only=True)
    release_conn(db)   # 规则读完就把连接还了：下面判定阶段是几十秒的 LLM，不能攥着事务
    results = build_engine(sensitivity, chat, settings, business_context=biz_ctx).run(
        rules, facts, full_text, skip_llm=skip_llm,
        max_workers=getattr(settings, "rule_concurrency", 8))
    context_applied = apply_context_softening(results, facts)   # 软化在 gate 计算之前（gate 读软化后 severity）
    gate = compute_gate(results, settings.gate_block_only_high_severity)
    return InternalResult(matched_category=match.category_id, match=match, gate=gate, rules=results,
                          deviation=deviation, context_applied=context_applied)
