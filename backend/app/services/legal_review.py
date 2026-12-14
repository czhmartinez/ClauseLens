"""常法审核服务（T4.4）。"""
from __future__ import annotations

from app.request_tracing import traced

from app.config import get_settings
from app.core.legal.law_router import select_laws_for_ctype
from app.core.legal.retriever import LawRetriever
from app.core.legal.reviewer import ChatFn, LegalReviewer
from app.core.llm.router import Sensitivity
from app.schemas.legal import LegalReviewResult


@traced
def review_legal(retriever: LawRetriever | None, full_text: str, *, ctype: str | None = None,
                 depth: str = "专家", sensitivity: Sensitivity = Sensitivity.GENERAL,
                 chat: ChatFn | None = None, audit_db=None, audit_user=None,
                 case_search_enabled: bool | None = None,
                 business_context: str = "", on_token=None,
                 ocr_context: str = "", known_entities=(),
                 scope_label: str = "合同正文") -> LegalReviewResult:
    """常法审核入口。

    ``ctype`` 非空时按合同类型选库（如劳动合同 → 劳动合同法 + 民法典），
    避免民法典 1322 条主导 top_k 检索。
    ``audit_db`` 非空时把本次脱敏 mapping 落审计（探索2）；None → 跳过不报错。
    ``case_search_enabled`` None 时读全局设置（默认 off）；判例仅作参考，非 grounding 依据。
    ``business_context`` / ``ocr_context``：签约背景、OCR 区块（已渲染）；与正文同一出口
    （预留预算 → 拼接 → 脱敏），见 ``core.llm.outbound.prepare_outbound``。
    ``known_entities``：已抽取的主体名等，脱敏时优先精确替换。
    ``scope_label``：截断提示里的对象名；分段编排传“审查分段”。
    ``on_token``：常法 token 流回调（反馈·常法百分比），累计字符数 → SSE 推"模型生成中"近似进度。
    """
    law_names = select_laws_for_ctype(ctype)
    if case_search_enabled is None:
        case_search_enabled = bool(getattr(get_settings(), "case_search_enabled", False))
    return LegalReviewer(retriever, chat=chat, sensitivity=sensitivity,
                         case_search_enabled=case_search_enabled,
                         audit_db=audit_db, audit_user=audit_user, on_token=on_token,
                         scope_label=scope_label).review(
        full_text, depth=depth, law_names=law_names, business_context=business_context,
        ocr_context=ocr_context, known_entities=known_entities,
    )
