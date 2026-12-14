"""双层编排（T5.1）：先内规、后常法，两段独立；常法显式排除内规维度（红线4）。"""
from __future__ import annotations

from app.request_tracing import traced

from dataclasses import dataclass, field

from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.core.legal.constants import INTERNAL_DIMS
from app.core.legal.retriever import LawRetriever
from app.core.llm.router import Sensitivity, route
from app.core.parsing.models import ExtractedFacts
from app.core.rules.executors.base import RuleResult
from app.core.rules.gate import Gate
from app.schemas.legal import LegalReviewResult
from app.services.internal_review import review_internal

# 用于“不重叠”自检：常法风险文本若触及这些内规维度关键词则告警（防越界）。
_DIM_KEYWORDS = ["价税", "发票", "主体信息", "付款节点", "随货", "争议解决", "HSE", "廉政"]


@dataclass
class ReviewResult:
    matched_category: str | None
    gate: Gate | None
    internal_rules: list[RuleResult]
    legal: LegalReviewResult
    meta: dict = field(default_factory=dict)


def _nonoverlap_warnings(legal: LegalReviewResult) -> list[str]:
    warnings: list[str] = []
    for rk in legal.risks:
        blob = f"{rk.issue or ''}{rk.problematic_text or ''}"
        hit = [k for k in _DIM_KEYWORDS if k in blob]
        if hit:
            warnings.append(f"常法风险疑似触及内规维度{hit}：{rk.issue}")
    return warnings


@traced
def review_contract(
    db: Session, *, ctype: str, facts: ExtractedFacts, full_text: str,
    depth: str = "专家", sensitivity: Sensitivity = Sensitivity.GENERAL, relation: str | None = None,
    retriever: LawRetriever | None = None, internal_chat=None, legal_chat=None,
    settings: Settings | None = None, audit_user=None, deviation=None,
    business_context: str = "", ocr_context: str = "", known_entities=(),
) -> ReviewResult:
    settings = settings or get_settings()

    # agent 模式（openai_sdk）：内规 LLM 判定与常法 LLM 都改走 agent（Bounded Agent：确定性执行器/
    # judge_method 原样/grounding 解析全不变；默认 off → chat=None → 现有路径，零行为变化）。
    backend = None
    if settings.agent_mode in ("openai_sdk", "claude_sdk"):
        from app.core.agent import get_agent_backend
        backend = get_agent_backend(settings)  # OpenAIAgentsBackend / ClaudeAgentBackend，均有 as_chat

    agent_internal = internal_chat is None and backend is not None and getattr(settings, "agent_internal", False)
    if agent_internal:
        internal_chat = backend.as_chat(kind="internal", tool_names=())  # 内规判定无需联网工具
    internal = review_internal(db, ctype, facts, full_text, relation=relation, sensitivity=sensitivity,
                               chat=internal_chat, deviation=deviation)

    agent_legal = legal_chat is None and backend is not None and getattr(settings, "agent_legal", False)
    if agent_legal:
        legal_chat = backend.as_chat(kind="legal", tool_names=("search_law",))  # 常法可主动查法条（agent_legal=true 时）
    # 法条库未接入(retriever=None)时不再直接跳过：常法层降级为「未接库的 AI 初步风险提示」
    # （识别风险点+建议，但不编造具体法条编号、全部标待核实，守红线3）。
    # ctype 传入用于法律白名单路由（如劳动合同 → 劳动合同法 + 民法典）
    # 长合同（超过单次发送预算 legal_max_chars）→ 切段逐段审查后汇总，不依赖 agent_mode：
    # 不分段则正文被截断，后半份合同根本没审（R-09）。短合同走单次，零行为变化。
    # audit_db=db：脱敏 mapping 落审计（探索2），同一事务库；分段路径内部串行化写入。
    from app.services.agent_orchestrator import review_legal_orchestrated
    orch = review_legal_orchestrated(retriever, full_text, ctype=ctype, depth=depth,
                                      sensitivity=sensitivity, chat=legal_chat, settings=settings,
                                      audit_db=db, audit_user=audit_user,
                                      business_context=business_context, ocr_context=ocr_context,
                                      known_entities=known_entities)
    legal = orch.legal
    orchestrated = orch.orchestrated

    meta = {
        "depth": depth,
        "sensitivity": getattr(sensitivity, "value", sensitivity),
        "route": route(sensitivity).tier.value,
        "exclude_dims": INTERNAL_DIMS,
        "nonoverlap_warnings": _nonoverlap_warnings(legal),
        "agent_mode": settings.agent_mode,
        "agent_internal": agent_internal,
        "agent_legal": agent_legal,
        "agent_orchestrated": orchestrated,   # P3.1：长合同是否走了分段编排
    }
    return ReviewResult(
        matched_category=internal.matched_category, gate=internal.gate,
        internal_rules=internal.rules, legal=legal, meta=meta,
    )


def _maybe_agent_chat(settings, chat, kind: str, tool_names: tuple[str, ...]):
    """agent 模式下把 chat 换成 agent.as_chat（默认 off / 已显式传 chat → 原样返回）。

    内规（kind="internal"）默认不走 agent：内规判定无工具（tool_names=()），agent Runner
    编排纯增延迟，直连 chat 结果等价。``agent_internal=true`` 可回切验证。
    常法（kind="legal"）默认直连（agent_legal=False）：grounding 解析器只认本地法条库 chunk_id，
    agent 的 search_law 工具引用无法并入依据（未命中引用被丢弃/派生兜底），工具轮次纯增延迟；
    且 reviewer 在法条库未命中时已直调 web_search_law（fallback 路径）。``agent_legal=true`` 可回切。
    起草/副驾不受影响（带 search_law 工具，编排有实际价值）。"""
    if chat is None and settings.agent_mode in ("openai_sdk", "claude_sdk"):
        if kind == "internal" and not getattr(settings, "agent_internal", False):
            return chat
        if kind == "legal" and not getattr(settings, "agent_legal", False):
            return chat
        from app.core.agent import get_agent_backend

        return get_agent_backend(settings).as_chat(kind=kind, tool_names=tool_names)
    return chat


@traced
def review_internal_step(db: Session, *, ctype: str, facts: ExtractedFacts, full_text: str,
                         relation: str | None = None, sensitivity: Sensitivity = Sensitivity.GENERAL,
                         internal_chat=None, settings: Settings | None = None, deviation=None):
    """第4 分步：只跑内规审核（确定性 + 内规 LLM），返回 InternalResult。
    ``deviation``：制式合同偏离报告（零实质偏离 → 内规 LLM 免跑）。"""
    settings = settings or get_settings()
    internal_chat = _maybe_agent_chat(settings, internal_chat, "internal", ())
    return review_internal(db, ctype, facts, full_text, relation=relation, sensitivity=sensitivity,
                           chat=internal_chat, deviation=deviation)


@traced
def review_legal_step(*, full_text: str, ctype: str | None = None, depth: str = "专家",
                      sensitivity: Sensitivity = Sensitivity.GENERAL,
                      retriever: LawRetriever | None = None, legal_chat=None, settings: Settings | None = None,
                      audit_db=None, audit_user=None, business_context: str = "", on_token=None,
                      ocr_context: str = "", known_entities=()):
    """第4 分步：只跑常法审核，返回 LegalReviewResult。``ctype`` 用于法律白名单路由。
    ``audit_db`` 非空时把脱敏 mapping 落审计（探索2）。
    ``business_context`` / ``ocr_context``：签约背景、OCR 区块（已渲染），与正文同批脱敏外发。
    ``known_entities``：已抽取的主体名等，脱敏时优先精确替换。
    ``on_token``：常法 token 流回调（反馈·常法百分比）。"""
    settings = settings or get_settings()
    legal_chat = _maybe_agent_chat(settings, legal_chat, "legal", ("search_law",))
    # 接入页 /legal 实际走这里：长合同（超过 legal_max_chars）改分段编排，与 agent_mode 无关（R-09）。
    from app.services.agent_orchestrator import review_legal_orchestrated
    return review_legal_orchestrated(
        retriever, full_text, ctype=ctype, depth=depth, sensitivity=sensitivity, chat=legal_chat,
        settings=settings, audit_db=audit_db, audit_user=audit_user, business_context=business_context,
        on_token=on_token, ocr_context=ocr_context, known_entities=known_entities).legal
