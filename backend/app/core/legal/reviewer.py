"""常法审核执行器（T4.3）：grounding / abstain / 不重叠 / 外法域不出实质。"""
from __future__ import annotations

from app.request_tracing import traced

import json
import re
import threading
from typing import Callable

from app.core.legal.constants import FOREIGN_LAW_HINTS, INTERNAL_DIMS, RISK_WRITING, THREE_COLOR_RUBRIC
from app.core.legal.retriever import LawRetriever
from app.core.llm.client import failure_reason
from app.core.llm.router import Sensitivity
from app.core.tools.case_search import search_cases
from app.core.tools.law_search import web_search_law
from app.schemas.legal import LawCitation, LegalReviewResult, LegalRiskOut, RefCase

ChatFn = Callable[[list[dict], Sensitivity], str]
# 分段常法并发时多个 reviewer 共用同一个 audit_db Session；Session 非线程安全，落审计串行化。
_AUDIT_LOCK = threading.Lock()
# 议题里泛化到不能说明相关性的词，不计入派生相关性的 bigram 命中
_GENERIC_NGRAMS = frozenset({"风险", "条款", "合同", "约定", "规定", "可能", "存在"})
_LEVELS = {"高": 3, "中": 2, "低": 1}


def _num(v):
    if isinstance(v, (int, float)):
        return float(v)
    try:
        return float(str(v).strip())
    except (TypeError, ValueError):
        # 中文档级 → 数值置信度（LLM 偶发返回"高/中/低"）
        return {"高": 0.9, "中": 0.6, "低": 0.3}.get(str(v).strip())


# 风险分类六维度（借鉴 2.2）：结构化维度标签，供前端分组/统计；不在枚举内 → other（不猜）。
RISK_CATEGORIES = ("liability", "termination", "payment", "ip", "governing_law", "other")
_CATEGORY_ALIAS = {
    "效力": "liability", "责任": "liability", "赔偿责任": "liability", "liability": "liability",
    "解除": "termination", "终止": "termination", "解除终止": "termination", "termination": "termination",
    "支付": "payment", "付款": "payment", "价税": "payment", "支付与价税": "payment", "payment": "payment",
    "payment terms": "payment",
    "知识产权": "ip", "保密": "ip", "知识产权与保密": "ip", "ip": "ip",
    "intellectual property": "ip", "intellectualproperty": "ip",
    "管辖": "governing_law", "适用法律": "governing_law", "适用法律与管辖": "governing_law",
    "governing_law": "governing_law", "governing-law": "governing_law",
    "其他": "other", "other": "other",
}


def _category(v) -> str:
    return _CATEGORY_ALIAS.get(str(v or "").strip().lower(), "other")

LEGAL_SYS = (
    "你是中国法下的合同法律审查助手。只审“是否合法有效、有无法定风险与重大权责失衡”——合同效力、强制性规定、"
    "显失公平/可撤销、违约金合理性、格式条款效力、（涉外）适用法律与管辖合法性、整体可执行性。\n"
    f"严禁重复以下内规已覆盖维度（基础算术与常规内规项由内规层负责，不要在常法层重复输出）：{'、'.join(INTERNAL_DIMS)}。\n"
    "但涉及**法定效力瑕疵、条款直接冲突无法履行或重大商业失衡**的实质风险，必须检出（不得因规避内规而漏报）：\n"
    "- 违法背靠背付款、100%全额预付却无任何服务方违约/退费责任（权利义务严重失衡/显失公平）；\n"
    "- 「可向法院起诉或向仲裁机构申请仲裁」等或裁或审无效管辖条款；\n"
    "- 未作为附件附具的工作说明书（SOW）或单方规则约定优先于主合同（格式条款/效力待定风险）；\n"
    "- 委托方全额付费定制开发的成果知识产权归受托方独占、或剥夺委托方及关联公司合理使用权；\n"
    "- 合同前后文核心履行标的（如服务场次/培训次数/交付数量）或生效条件（签字盖章生效 vs 盖章即生效）直接冲突。\n"
    f"三色定级：{THREE_COLOR_RUBRIC}\n{RISK_WRITING}\n"
    "每条风险的 legal_basis 必须引用下方“可用法条”之一并给出其 chunk_id；不得引用未提供的法条；拿不准就标 needs_human_review。"
    "confidence 只能是 0-1 的小数（如 0.8），不要写“高/中/低”。"
    "每条 risk 必须给出 category（唯一一个）：效力 liability | 解除终止 termination | 支付与价税 payment | "
    "知识产权与保密 ip | 适用法律与管辖 governing_law | 其他 other。"
    "problematic_text 必须从合同原文逐字摘录（不超过200字），不得改写；实在定位不到才给 null。"
    "只返回 JSON：{\"overall_risk\":\"高|中|低\",\"risks\":[{\"level\",\"category\",\"clause_ref\",\"problematic_text\","
    "\"issue\",\"legal_basis\",\"basis_chunk_id\",\"suggestion\",\"revised_text\",\"confidence\"}]}"
)


IDENTIFY_SYS = (
    "你是中国法下的合同法律风险议题识别器（两段式审查的第一段）。列出合同中的**风险议题**，"
    "每个议题应能作为法条检索的独立查询——措辞聚焦一个法律问题、带上合同语境关键词，不超过 60 字。\n"
    "只列法条可证的法定风险议题（效力、违约金、强制性规定、格式条款、知识产权归属、竞业限制、"
    "管辖合法性/或裁或审、法定解除/终止、权利义务显失公平、核心标的或生效条款冲突等），不要泛泛描述。\n"
    f"严禁重复以下内规已覆盖维度（基础内规项由内规层负责，不要列出）：{'、'.join(INTERNAL_DIMS)}。\n"
    "只返回 JSON：{\"queries\":[\"议题1\",\"议题2\",...]}（1-6 个，按风险重要性排序）"
)


UNGROUNDED_SYS = (
    "你是中国法下的合同法律审查助手。当前【未接入法条库】，请基于常识做【初步】法律风险识别，聚焦："
    "合同效力、违约责任与违约金合理性、知识产权/成果归属、保密与竞业限制、格式条款效力、"
    "争议解决与管辖（含或裁或审无效）、核心履行标的或生效条件前后冲突、全额预付无违约救济等整体可执行性。\n"
    f"严禁重复以下内规已覆盖维度（基础内规项由内规层负责）：{'、'.join(INTERNAL_DIMS)}。\n"
    f"三色定级：{THREE_COLOR_RUBRIC}\n{RISK_WRITING}\n"
    "重要：**不要编造或引用具体法条编号**（如《民法典》第X条）；不要输出 legal_basis；每条都需法务/人工核实。\n"
    "每条 risk 必须给出 category（唯一一个）：效力 liability | 解除终止 termination | 支付与价税 payment | "
    "知识产权与保密 ip | 适用法律与管辖 governing_law | 其他 other。"
    "problematic_text 必须从合同原文逐字摘录（不超过200字），不得改写；实在定位不到才给 null。"
    "只返回 JSON：{\"overall_risk\":\"高|中|低\",\"risks\":[{\"level\",\"category\",\"clause_ref\",\"problematic_text\","
    "\"issue\",\"suggestion\",\"revised_text\",\"confidence\"}]}"
)


WEB_GROUNDED_SYS = (
    "你是中国法下的合同法律审查助手。下方提供【联网检索到的现行法律法规依据与官方来源】，并按"
    "[来源 N] 编号；请【仅依据这些】识别合同的法律风险，可引用其中法条；**不得编造或引用未提供的法条**。\n"
    f"严禁重复以下内规已覆盖维度（基础内规项由内规层负责）：{'、'.join(INTERNAL_DIMS)}。\n"
    "但涉及法定效力瑕疵、条款前后直接冲突或重大商业失衡（如违法背靠背付款、100%全额预付却无服务方违约责任、"
    "或裁或审无效管辖、未附SOW反客为主、定制成果知识产权被对方垄断）必须检出。\n"
    f"三色定级：{THREE_COLOR_RUBRIC}\n{RISK_WRITING}\n"
    "注意：依据来自联网检索而非本地权威法条库，每条都须法务/人工核实。\n\n"
    "严格规则：\n"
    "1) 每条 risk 必须在 cited_source_ids 数组里列出真正引用的来源（[来源 N] 中的 N，从 1 开始）；\n"
    "2) legal_basis 必须完整复述【来源原文】里出现的法条名 + 条号 + 关键内容（如『《民法典》第585条：违约金过分高于造成的损失的，"
    "当事人可以请求人民法院或者仲裁机构予以适当减少』）。**禁止只写「民法典相关规定」「合同法第 X 条」这类空泛或编造的引用**；\n"
    "3) 如果某条疑似风险在【来源】里找不到对应法条 → 直接不输出这条 risk（宁可少输出，绝不编造）；\n"
    "4) 拿不准的标 needs_human_review。\n"
    "5) 每条 risk 必须给出 category（唯一一个）：效力 liability | 解除终止 termination | 支付与价税 payment | "
    "知识产权与保密 ip | 适用法律与管辖 governing_law | 其他 other；\n"
    "6) problematic_text 必须从合同原文逐字摘录（不超过200字），不得改写；实在定位不到才给 null。\n\n"
    "只返回 JSON：{\"overall_risk\":\"高|中|低\",\"risks\":[{\"level\",\"category\",\"clause_ref\",\"problematic_text\","
    "\"issue\",\"legal_basis\",\"cited_source_ids\":[int,...],\"suggestion\",\"revised_text\",\"confidence\"}]}"
)


def detect_foreign_law(full_text: str) -> bool:
    return any(h in full_text for h in FOREIGN_LAW_HINTS)


class LegalReviewer:
    def __init__(self, retriever: LawRetriever | None, chat: ChatFn | None = None,
                 sensitivity: Sensitivity = Sensitivity.GENERAL, top_k: int = 6, min_confidence: float = 0.5,
                 law_search=web_search_law,
                 case_search=search_cases, case_search_enabled: bool = False, case_top_k: int = 5,
                 multi_query: bool = True, per_issue_k: int = 4, max_issues: int = 6,
                 max_context_chunks: int = 20, per_law_cap: int = 2,
                 audit_db=None, audit_user=None, on_token=None, max_send_chars: int | None = None,
                 derive_min_ngram_hits: int | None = None, derive_min_score: float | None = None,
                 scope_label: str = "合同正文") -> None:
        # 发给 LLM 的正文+上下文块总字符上限（默认取 settings.legal_max_chars，保持 6000）。
        from app.config import get_settings
        _st = get_settings()
        if max_send_chars is None:
            max_send_chars = _st.legal_max_chars
        self.max_send_chars = max_send_chars
        # 依据派生相关性下限（R-08）：未显式传入时取 settings。
        self.derive_min_ngram_hits = (derive_min_ngram_hits if derive_min_ngram_hits is not None
                                      else _st.legal_derive_min_ngram_hits)
        self.derive_min_score = derive_min_score if derive_min_score is not None else _st.legal_derive_min_score
        # 截断提示里的对象名：整份合同审查为“合同正文”，分段编排时由编排器改为“审查分段”，避免把段长说成全文长。
        self.scope_label = scope_label
        self.retriever = retriever
        self._chat = chat
        self.sensitivity = sensitivity
        self.top_k = top_k
        self.min_confidence = min_confidence
        # 法条库无命中时的联网兜底（默认 web_search_law；其内部按 law_search_enabled 门控，
        # 默认 off → 直接返回未启用 → 走 ungrounded，零行为变化）。传 None 可显式关闭。
        self._law_search = law_search
        # 参考判例检索（默认 search_cases；其内部按 case_search_enabled 门控 + 红线2 门控）。
        # **判例不是 grounding 依据**——只附加到 result.ref_cases，不进 legal_basis、不算 grounded。
        # 默认 off → 返回空、零行为变化。传 None 可显式关闭。
        self._case_search = case_search
        self.case_search_enabled = case_search_enabled
        self.case_top_k = case_top_k
        # 脱敏 mapping 审计落库（探索2）：None → 跳过持久化，不报错（eval/纯函数路径）。
        self._audit_db = audit_db
        self._audit_user = audit_user
        # 常法 token 流（反馈·常法百分比）：非 None 且 chat=None（真实端点）时，_invoke 走 chat_stream
        # 并按累计字符数回调 on_token(chars)，供 SSE 推"模型生成中"近似进度；None=一次性 chat（默认）。
        self._on_token = on_token
        # 风险驱动多查询检索（Q5 攻关）：单查询"合同全文"top_k 只装得下一个议题（重放召回 25%），
        # 改为两段式——先识别风险议题，再按议题逐条检索合并去重（重放召回 57%）。
        # per_issue_k：每个议题取几条；max_issues：最多识别几个议题（封顶检索/LLM 成本）；
        # max_context_chunks：合并去重后喂给 LLM 的 context 上限（防稀释选条）；
        # per_law_cap：每次检索给"类型专属法"（基础三法之外）的保底名额——否则语义通泛的
        # 民法典条目把贴题的类型法挤出 top_k（重放：扁平 17% → 配额 37%）。0 = 关闭配额。
        self.multi_query = multi_query
        self.per_issue_k = per_issue_k
        self.max_issues = max_issues
        self.max_context_chunks = max_context_chunks
        self.per_law_cap = per_law_cap

    @traced
    def review(self, full_text: str, depth: str = "专家", exclude_dims: list[str] | None = None,
               law_names: list[str] | None = None, business_context: str = "",
               ocr_context: str = "", known_entities=()) -> LegalReviewResult:
        """常法审查入口。

        ``law_names``：法律白名单（由 ctype 路由选定）；非空 → 检索只在这些法律内做，
        避免民法典 1322 条主导 top_k。None → 全库检索（兼容旧调用）。
        ``business_context``：签约背景区块（反馈 4，已渲染）；``ocr_context``：Word 内嵌图 OCR 区块。
        二者与正文一起经 ``prepare_outbound``：先给上下文块预留预算再截正文、再统一脱敏——
        上下文块不会被长正文挤掉，也不会未脱敏外发（F-02）。仅供权衡 severity/表述，
        不作为法条依据（红线 3），不影响确定性规则（红线 1）。
        ``known_entities``：已抽取的主体名等，脱敏时优先精确替换。
        """
        if detect_foreign_law(full_text):
            return LegalReviewResult(
                overall_risk="须外部律所", foreign_law=True,
                grounding_mode="ungrounded",
                notes=["识别到外国法适用条款：常法层不出实质法律结论，仅形式提示，须外部律所把关。"],
            )

        # 红线2 脱敏外送（P2.3 + 探索2 升级）：含商业秘密+允许脱敏走国产时脱敏（base 档）；
        # hard 自动档——chat=None（直连真实端点）且路由到「外发启用的外部端点」时一律
        # all_external 全类脱敏（COMPLIANT_ONLY 例外：合规端点受协议保护，不脱敏）。
        # 检索仍用原文（本地 bge 不出境），LLM 输出再按 mapping 还原；mapping 落审计
        # （有 db 时），ref_id 关联。
        from app.core.llm.outbound import prepare_outbound
        from app.core.llm.router import COMPLIANT_ONLY, select_provider
        provider = None
        if self._chat is None and self.sensitivity not in COMPLIANT_ONLY:
            try:
                _, provider = select_provider(self.sensitivity)
            except Exception:  # noqa: BLE001 - 取 provider 失败不阻断（_invoke 会再取并报错）
                provider = None
        # 上下文块（签约背景/OCR）与正文同一出口：预算 → 拼接 → 脱敏。检索仍用原文 full_text
        # （背景不参与法条检索，防背景词带偏 query）。
        send_text, _, _audit = prepare_outbound(
            self.sensitivity, provider, body=full_text,
            context_blocks=(business_context, ocr_context), max_chars=self.max_send_chars,
            known_entities=known_entities)
        redact_map, redact_kinds, redact_ref = _audit["mapping"], _audit["kinds"], _audit["ref_id"]
        # 正文超出发送预算被截断时如实告知覆盖范围（R-09）：否则法务会误以为全文已审。
        trunc_note = (f"{self.scope_label}共 {len(full_text)} 字，常法审查仅覆盖前 {_audit['body_chars_sent']} 字，"
                      "其后内容未送审，须人工复核。") if _audit.get("body_truncated") else ""

        def _done(res: LegalReviewResult) -> LegalReviewResult:
            if trunc_note:
                res.notes.insert(0, trunc_note)
            return res

        def _persist_redaction() -> None:
            if not redact_map or self._audit_db is None:
                return
            from app.core.llm.redactor import persist_mapping
            with _AUDIT_LOCK:
                persist_mapping(self._audit_db, redact_ref, redact_map, redact_kinds,
                                "base", user=self._audit_user)

        if self.retriever is None:
            import logging as _lg
            _lg.getLogger(__name__).warning("legal retriever=None，走 _review_fallback（law_names=%s）", law_names)
            result = self._review_fallback(send_text, depth, mapping=redact_map, kinds=redact_kinds,
                                           ref_id=redact_ref)
            _persist_redaction()
            return _done(result)
        try:
            hits, issue_queries = self._retrieve(full_text, send_text, law_names)
        except Exception as exc:  # noqa: BLE001 - 检索/嵌入不可用 → 降级为未接库的初步风险提示
            import logging as _lg
            _lg.getLogger(__name__).warning("legal retriever.search 失败，走 _review_fallback（law_names=%s）：%s",
                                            law_names, exc, exc_info=True)
            result = self._review_fallback(send_text, depth, mapping=redact_map, kinds=redact_kinds,
                                           ref_id=redact_ref)
            _persist_redaction()
            return _done(result)
        if not hits:
            import logging as _lg
            _lg.getLogger(__name__).warning("legal retriever 0 hits，走 _review_fallback（law_names=%s）",
                                            law_names)
            result = self._review_fallback(send_text, depth, mapping=redact_map, kinds=redact_kinds,
                                           ref_id=redact_ref)
            _persist_redaction()
            return _done(result)
        import logging as _lg
        _lg.getLogger(__name__).info("legal grounding: mode=library_hit hits=%d queries=%d law_names=%s",
                                     len(hits), len(issue_queries), law_names)
        hit_ids = {h.chunk_id for h in hits}
        ctx = "\n".join(
            f"[chunk_id={h.chunk_id}] {h.law_name}{(' ' + h.article_no) if h.article_no else ''}：{h.text}"
            for h in hits
        )
        depth_hint = ("初筛：只挑 2-4 个最明显的法律红线，给白话解读。"
                      if depth == "初筛" else "专家：逐条深审，给可直接采用的红线修订条款。")
        messages = [
            {"role": "system", "content": LEGAL_SYS},
            {"role": "user", "content": f"{depth_hint}\n\n可用法条（仅可引用这些）：\n{ctx}\n\n合同全文：\n{send_text}"},
        ]
        try:
            data = json.loads(self._invoke(messages))
        except Exception as exc:  # noqa: BLE001
            import logging as _lg; _lg.getLogger(__name__).warning("常法 LLM 失败: %s", exc)
            return _done(LegalReviewResult(overall_risk="需人工复核", abstained=True,
                                           notes=[f"常法审查：{failure_reason(exc)}，转人工复核"]))

        # 还原：LLM 在脱敏文本上工作，输出的占位符按 mapping 还原为原文（仅服务端）。
        from app.core.llm.redactor import restore as _restore
        risks: list[LegalRiskOut] = []
        notes: list[str] = []
        if redact_kinds:
            notes.append(f"已按硬档位脱敏外送（{len(redact_kinds)} 类 {len(redact_map)} 处，"
                         f"ref {redact_ref}），输出已还原。")
        for r in data.get("risks", []):
            cid = r.get("basis_chunk_id")
            if cid is not None and not isinstance(cid, int):
                try:
                    cid = int(str(cid).strip())
                except (TypeError, ValueError):
                    cid = None   # 非数字 chunk_id（如编造）→ 视为未命中，走存疑分支
            grounded = cid in hit_ids
            hit = next((h for h in hits if h.chunk_id == cid), None) if grounded else None
            llm_basis = (r.get("legal_basis") or "").strip()
            risk = LegalRiskOut(
                level=str(r.get("level", "中")), category=_category(r.get("category")),
                clause_ref=_restore(r.get("clause_ref") or "", redact_map) or None,
                problematic_text=_restore(r.get("problematic_text") or "", redact_map) or None,
                issue=_restore(r.get("issue") or "", redact_map) or None,
                legal_basis=r.get("legal_basis"), basis_chunk_id=cid if grounded else None,
                suggestion=_restore(r.get("suggestion") or "", redact_map) or None,
                revised_text=_restore(r.get("revised_text") or "", redact_map) or None,
                confidence=_num(r.get("confidence")), grounded=grounded,
            )
            # grounding 接线（P0.1 收口）：legal_basis 不由 LLM 自觉（DeepSeek 常漏/错写），
            # 缺时从检索命中**派生**法条原文组装。legal_basis 永远来自检索真实法条，不编造（红线3）。
            if not grounded and llm_basis:
                # LLM 引用了一个检索未命中的法条（可能编造/幻觉，红线3）：丢弃该依据，标存疑。
                # 不嫁接无关法条（那会让幻觉风险看起来像已核实）。
                risk.legal_basis = None
                risk.needs_human_review = True
                notes.append(f"风险“{risk.issue or risk.clause_ref}”引用的法条未命中检索，已丢弃存疑依据（不编造）。")
            elif not grounded:
                # LLM 没给依据：按风险议题重新检索派生最相关法条，须过相关性下限（R-08）。
                # 不过下限就不派生——不回退 hits[0]（全文/合并 top1 常与该议题错配，Q5 bad case 根因之一），
                # 依据留空并标待复核；法条永远来自检索真实法条，不编造（红线3）。
                top = self._derive_hit(risk.issue or "", law_names)
                label = risk.issue or risk.clause_ref
                if top is None:
                    risk.grounded = False
                    risk.needs_human_review = True
                    notes.append(f"风险“{label}”未检索到可对应法条，依据留空，须法务核实。")
                else:
                    risk.legal_basis = (top.law_name + (f" {top.article_no}" if top.article_no else "")
                                        + f"：{top.text}")
                    risk.basis_chunk_id = top.chunk_id
                    risk.basis_source = top.source
                    risk.grounded = True
                    risk.basis_origin = "derived"   # 与 LLM 自选依据区分：评测 Q5 不计，前端可标“系统匹配”
                    risk.needs_human_review = True
                    notes.append(f"风险“{label}”法条按议题相关性派生（{top.law_name}"
                                 f"{(' ' + top.article_no) if top.article_no else ''}），归属须法务复核。")
            elif not llm_basis:
                # LLM 给了有效 chunk_id 但漏写 legal_basis：从该命中组装，保证引用可追溯、Q5 可统计。
                # 法条是 LLM 自己选中的 chunk，归 model。
                risk.legal_basis = hit.law_name + (f" {hit.article_no}" if hit.article_no else "") + f"：{hit.text}"
                risk.basis_source = hit.source
                risk.basis_origin = "model"
            else:
                risk.basis_source = hit.source
                risk.basis_origin = "model"
            if isinstance(risk.confidence, (int, float)) and risk.confidence < self.min_confidence:
                risk.needs_human_review = True
            risks.append(risk)

        overall = data.get("overall_risk") or (
            max((rk.level for rk in risks), key=lambda lv: _LEVELS.get(lv, 0)) if risks else "低"
        )
        _persist_redaction()
        result = LegalReviewResult(overall_risk=overall, risks=risks, notes=notes,
                                   abstained=any(rk.needs_human_review for rk in risks),
                                   grounding_mode="library_hit")
        self._attach_ref_cases(result, issue_queries)
        return _done(result)

    # ---- 参考判例（附加信息，非 grounding 依据）----

    def _attach_ref_cases(self, result: LegalReviewResult, issue_queries: list[str] | None = None) -> None:
        """检索参考判例并附加到 result.ref_cases（就地）。

        边界（红线2/3）：
        - **判例不是 grounding 依据**——只填 ref_cases，绝不动 risks 的 legal_basis/grounded。
        - query 只用**议题级关键词**（优先多查询识别出的议题，否则用风险 issue/clause_ref），
          绝不含合同正文；最多取前几个议题拼成一个检索问句，控制成本。
        - 失败/未启用/被红线2 门控 → 不动 result（ref_cases 保持空），不阻断、不编造。
        """
        if not self.case_search_enabled or self._case_search is None:
            return
        topics: list[str] = []
        for q in (issue_queries or []):
            q = (q or "").strip()
            if q and q not in topics:
                topics.append(q)
        if not topics:
            for rk in result.risks[:6]:
                t = (rk.issue or rk.clause_ref or "").strip()
                if t and t not in topics:
                    topics.append(t)
        if not topics:
            return
        query = "；".join(topics[:4])[:200]   # 议题级摘要，上限 200 字
        try:
            res = self._case_search(query, sensitivity=self.sensitivity, top_k=self.case_top_k)
        except Exception as exc:  # noqa: BLE001 - 判例检索失败不阻断常法审查
            import logging as _lg
            _lg.getLogger(__name__).warning("判例检索失败（忽略，不影响常法 grounding）: %s", exc)
            return
        if getattr(res, "grounded", False) and getattr(res, "cases", None):
            result.ref_cases = [
                RefCase(**c.__dict__) if not isinstance(c, RefCase) else c for c in res.cases
            ]
            if getattr(res, "note", ""):
                result.notes.append(res.note)

    # ---- 风险驱动多查询检索（Q5 攻关，两段式） ----

    # 基础三法（law_router._BASE_LAWS）：语义通泛，在多法律竞争同一 top_k 时会挤掉贴题类型法
    _BASE_LAW_NAMES = frozenset({"民法典", "民事诉讼法", "仲裁法"})

    def _raw_search(self, query: str, k: int, law_names: list[str] | None):
        try:
            return self.retriever.search(query, k, law_names=law_names)
        except TypeError:
            # 兼容老 retriever 接口（无 law_names 形参）
            return self.retriever.search(query, k)

    def _search(self, query: str, k: int, law_names: list[str] | None):
        """白名单检索 + 类型专属法保底配额（per_law_cap>0 且白名单含基础法之外的法律时）。

        各专属法先各取 top per_law_cap，剩余名额按全局分数填满；
        结果数 = max(k, 专属法保底数)。per_law_cap=0 → 纯扁平检索（兼容老行为）。
        """
        if not law_names or self.per_law_cap <= 0:
            return self._raw_search(query, k, law_names)
        specific = [n for n in law_names if n not in self._BASE_LAW_NAMES]
        if not specific:
            return self._raw_search(query, k, law_names)
        picked: list = []
        seen: set[int] = set()
        for name in specific:
            for h in self._raw_search(query, self.per_law_cap, [name]):
                if h.chunk_id not in seen:
                    seen.add(h.chunk_id)
                    picked.append(h)
        rest = [h for h in self._raw_search(query, k + len(picked), law_names) if h.chunk_id not in seen]
        rest.sort(key=lambda h: h.score, reverse=True)
        return (picked + rest)[: max(k, len(picked))]

    def _identify_queries(self, send_text: str) -> list[str]:
        """第一段：LLM 识别风险议题作为检索查询。失败/空 → []（降级单查询全文检索）。"""
        messages = [
            {"role": "system", "content": IDENTIFY_SYS},
            {"role": "user", "content": f"合同全文：\n{send_text}"},
        ]
        try:
            data = json.loads(self._invoke(messages))
        except Exception as exc:  # noqa: BLE001
            import logging as _lg; _lg.getLogger(__name__).warning("常法议题识别失败（降级单查询检索）: %s", exc)
            return []
        queries = data.get("queries") or []
        out: list[str] = []
        for q in queries:
            q = str(q).strip()
            if q and q not in out:
                out.append(q)
        return out[: self.max_issues]

    @traced
    def _retrieve(self, full_text: str, send_text: str,
                  law_names: list[str] | None) -> tuple[list, list[str]]:
        """全文检索 top_k + （multi_query 开启时）按议题逐条检索，合并去重、截到 max_context_chunks。

        返回 (hits, issue_queries)。议题检索的额外命中按分数排在全文 hits 之后，
        不改变既有 top_k 的相对顺序与语境地位。
        """
        hits = self._search(full_text, self.top_k, law_names)
        issue_queries = self._identify_queries(send_text) if self.multi_query else []
        if not issue_queries:
            return hits, issue_queries
        by_id = {h.chunk_id: h for h in hits}
        extras = []
        for q in issue_queries:
            for h in self._search(q, self.per_issue_k, law_names):
                if h.chunk_id not in by_id:
                    by_id[h.chunk_id] = h
                    extras.append(h)
        extras.sort(key=lambda h: h.score, reverse=True)
        merged = hits + extras
        return merged[: self.max_context_chunks], issue_queries

    def _derive_hit(self, issue: str, law_names: list[str] | None):
        """派生兜底：按风险议题重新检索，返回过相关性下限的最贴切法条，否则 None（R-08）。

        走 _raw_search 避免 per_law_cap 配额把低分法条塞在首位。候选需满足其一：
        议题与条文的 bigram 命中数 >= derive_min_ngram_hits，或检索分数 >= derive_min_score。
        通过者中按（bigram 命中数，分数）取最高。议题无可用 bigram 时只看分数。
        """
        issue = (issue or "").strip()
        if not issue:
            return None
        try:
            hs = self._raw_search(issue, 5, law_names)
        except Exception:  # noqa: BLE001 - 派生检索失败不阻断主流程，视为未检索到
            return None
        if not hs:
            return None
        cjk = "".join(re.findall(r"[\u4e00-\u9fff]+", issue))
        ngrams = {cjk[i:i + 2] for i in range(len(cjk) - 1)} - _GENERIC_NGRAMS
        scored = []
        for h in hs:
            n = sum(1 for g in ngrams if g in (h.text or ""))
            score = getattr(h, "score", 0.0) or 0.0
            if n >= self.derive_min_ngram_hits or score >= self.derive_min_score:
                scored.append((n, score, h))
        if not scored:
            return None
        return max(scored, key=lambda t: (t[0], t[1]))[2]

    def _review_fallback(self, send_text: str, depth: str = "专家", *,
                         mapping: dict[str, str] | None = None, kinds: list[str] | None = None,
                         ref_id: str = "") -> LegalReviewResult:
        """本地法条库无命中：按敏感度门控先试联网查法条；命中真实来源→web-grounded，否则→ungrounded（不编造）。

        ``send_text`` 已是脱敏后文本（或原文=未脱敏时）；mapping 非空时输出逐字段还原。
        """
        mapping = mapping or {}
        ls_blocked = False
        if self._law_search is not None:
            ls = self._law_search(self._law_query(send_text), sensitivity=self.sensitivity)
            if ls.grounded and ls.sources:
                result = self._review_web_grounded(send_text, ls, depth, mapping=mapping,
                                                   kinds=kinds, ref_id=ref_id)
                self._attach_ref_cases(result)
                return result
            ls_blocked = bool(getattr(ls, "blocked", False))
        result = self._review_ungrounded(send_text, depth, mapping=mapping, kinds=kinds, ref_id=ref_id)
        if ls_blocked:
            # 红线2 阻断：标 grounding_mode = blocked，前端可在 LegalPanel 顶部展示"涉密禁联网"横幅
            result.grounding_mode = "blocked"
            result.notes.insert(0, "🔒 当前合同敏感度禁用外部联网（红线2），未做联网法条检索；"
                                   "本次依据为 AI 常识初判，须法务核实。")
        self._attach_ref_cases(result)
        return result

    @staticmethod
    def _law_query(full_text: str) -> str:
        return ("以下合同涉及的主要法律风险点，及对应的中国现行有效法律法规依据"
                "（请给出法条原文与官方出处）：\n" + full_text[:1200])

    def _review_web_grounded(self, send_text: str, ls, depth: str = "专家", *,
                             mapping: dict[str, str] | None = None, kinds: list[str] | None = None,
                             ref_id: str = "") -> LegalReviewResult:
        """法条库为空但联网查到真实来源：每条 risk 引用自己对应的 sources（不再共用第一个）。

        强化 grounding 红线3：模型必须在 cited_source_ids 里列出真正引用的来源编号，
        未引用的 risk 把 cited_source_ids 留空 + legal_basis 留空（绝不编造）。
        """
        from app.core.llm.redactor import restore as _restore
        mapping = mapping or {}
        kinds = kinds or []
        # 来源编号从 1 开始，方便模型在 prompt 中直接引用 [来源 N]
        src_lines = "\n".join(f"[来源 {i + 1}] {s.title or '官方来源'}：{s.url}"
                              for i, s in enumerate(ls.sources))
        depth_hint = ("初筛：挑 3-5 个最明显的法律风险点。" if depth == "初筛"
                      else "专家：逐条识别法律风险点并给可参考的修订建议。")
        messages = [
            {"role": "system", "content": WEB_GROUNDED_SYS},
            {"role": "user", "content": f"{depth_hint}\n\n联网检索到的法律依据（仅可据此，不得编造其他法条）：\n"
                                        f"{ls.answer}\n\n可用来源（按 [来源 N] 引用）：\n{src_lines}\n\n"
                                        f"合同全文：\n{send_text}"},
        ]
        try:
            data = json.loads(self._invoke(messages))
        except Exception as exc:  # noqa: BLE001
            import logging as _lg; _lg.getLogger(__name__).warning("常法(web-grounded) LLM 失败: %s", exc)
            return LegalReviewResult(overall_risk="需人工复核", abstained=True,
                                     notes=[f"常法审查：{failure_reason(exc)}，转人工复核"])

        risks: list[LegalRiskOut] = []
        for r in data.get("risks", []):
            # 取模型声明的 cited_source_ids（1-based 索引），筛掉越界/重复
            raw_ids = r.get("cited_source_ids") or []
            cited: list[LawCitation] = []
            seen: set[str] = set()
            for sid in raw_ids:
                try:
                    idx = int(sid) - 1
                except (TypeError, ValueError):
                    continue
                if 0 <= idx < len(ls.sources):
                    s = ls.sources[idx]
                    if s.url not in seen:
                        seen.add(s.url)
                        cited.append(LawCitation(url=s.url, title=s.title or None))
            # 红线3：模型如果声称 legal_basis 但 cited_source_ids 留空 → 视为编造，清掉 legal_basis
            legal_basis = r.get("legal_basis")
            grounded = len(cited) > 0
            if legal_basis and not grounded:
                legal_basis = None  # 不编造
            risks.append(LegalRiskOut(
                level=str(r.get("level", "中")),
                category=_category(r.get("category")),
                clause_ref=_restore(r.get("clause_ref") or "", mapping) or None,
                problematic_text=_restore(r.get("problematic_text") or "", mapping) or None,
                issue=_restore(r.get("issue") or "", mapping) or None,
                legal_basis=_restore(legal_basis, mapping) if legal_basis else None, basis_chunk_id=None,
                basis_source=cited[0].url if cited else None,
                web_citations=cited,
                suggestion=_restore(r.get("suggestion") or "", mapping) or None,
                revised_text=_restore(r.get("revised_text") or "", mapping) or None,
                confidence=_num(r.get("confidence")), grounded=grounded,
                basis_origin="model" if grounded else None,
                needs_human_review=True,   # 联网得到的依据仍须法务复核
            ))
        overall = data.get("overall_risk") or (
            max((rk.level for rk in risks), key=lambda lv: _LEVELS.get(lv, 0)) if risks else "低"
        )
        notes = ["⚠️ 法条依据来自外部联网检索（非本地权威法条库），已附官方来源链接；最终结论须法务/外部律所核实。"]
        if kinds:
            notes.append(f"已按硬档位脱敏外送（{len(kinds)} 类 {len(mapping)} 处，ref {ref_id}），输出已还原。")
        return LegalReviewResult(
            overall_risk=overall, risks=risks, abstained=True,
            grounding_mode="web_search",
            notes=notes,
        )

    def _review_ungrounded(self, send_text: str, depth: str = "专家", *,
                           mapping: dict[str, str] | None = None, kinds: list[str] | None = None,
                           ref_id: str = "") -> LegalReviewResult:
        """法条库未接入时的降级常法审查：LLM 做初步风险识别，不编造具体法条编号，全部待核实（红线3）。"""
        from app.core.llm.redactor import restore as _restore
        mapping = mapping or {}
        kinds = kinds or []
        depth_hint = ("初筛：挑 3-5 个最明显的法律风险点，给白话提示。"
                      if depth == "初筛" else "专家：逐条识别法律风险点并给可参考的修订建议。")
        messages = [
            {"role": "system", "content": UNGROUNDED_SYS},
            {"role": "user", "content": f"{depth_hint}\n\n合同全文：\n{send_text}"},
        ]
        try:
            data = json.loads(self._invoke(messages))
        except Exception as exc:  # noqa: BLE001
            import logging as _lg; _lg.getLogger(__name__).warning("常法(未接库) LLM 失败: %s", exc)
            return LegalReviewResult(overall_risk="需人工复核", abstained=True,
                                     notes=[f"常法审查：{failure_reason(exc)}，转人工复核"])
        risks: list[LegalRiskOut] = []
        for r in data.get("risks", []):
            risks.append(LegalRiskOut(
                level=str(r.get("level", "中")),
                category=_category(r.get("category")),
                clause_ref=_restore(r.get("clause_ref") or "", mapping) or None,
                problematic_text=_restore(r.get("problematic_text") or "", mapping) or None,
                issue=_restore(r.get("issue") or "", mapping) or None,
                legal_basis=None, basis_chunk_id=None,
                suggestion=_restore(r.get("suggestion") or "", mapping) or None,
                revised_text=_restore(r.get("revised_text") or "", mapping) or None,
                confidence=_num(r.get("confidence")), grounded=False, needs_human_review=True,
            ))
        overall = data.get("overall_risk") or (
            max((rk.level for rk in risks), key=lambda lv: _LEVELS.get(lv, 0)) if risks else "低"
        )
        notes = ["⚠️ 法条库未接入、外部联网检索未启用/未命中：以上为 AI 基于常识的【初步风险提示】，"
                 "未做法条检索核验；具体法条依据与最终结论须经法务/外部律所确认（未编造法条编号）。"
                 "可在「系统设置 → 智能体 → 联网查法条」开启外部联网检索，获取真实法律法规来源。"]
        if kinds:
            notes.append(f"已按硬档位脱敏外送（{len(kinds)} 类 {len(mapping)} 处，ref {ref_id}），输出已还原。")
        return LegalReviewResult(
            overall_risk=overall, risks=risks, abstained=True,
            grounding_mode="ungrounded",
            notes=notes,
        )

    @traced
    def _invoke(self, messages) -> str:
        if self._chat is not None:
            return self._chat(messages, self.sensitivity)
        from app.core.llm import provider_store
        from app.core.llm.router import select_provider

        _, provider = select_provider(self.sensitivity)
        client = provider_store.client_for(provider)
        # 常法 token 流（反馈·常法百分比）：Chat Completions 端点改流式，按已产出字符回调累计，
        # 让前端 SSE 能推"模型生成中"的近似进度；产出与一次性 chat 等价（红线不受影响）。
        # responses / anthropic 协议没有对应的流式实现，照旧一次性调用（前端只是没有百分比）。
        if self._on_token is None or provider.api_style != "chat":
            return client.chat(messages, json_mode=True)
        acc: list[str] = []
        try:
            for delta in client.chat_stream(messages):
                acc.append(delta)
                try:
                    self._on_token(len("".join(acc)))
                except Exception:  # noqa: BLE001 - 进度回调异常绝不拖垮常法生成
                    pass
        except Exception as exc:  # noqa: BLE001
            # 流式没有 chat() 那套 429 Retry-After / 4xx 不重试 / response_format 降级；
            # 网关限流等失败回落到一次性调用，拿不到进度也要拿到结果。
            import logging
            logging.getLogger(__name__).warning("常法流式调用失败，回落一次性调用：%s", str(exc)[:200])
            return client.chat(messages, json_mode=True)
        from app.core.llm.client import coerce_json_text

        return coerce_json_text("".join(acc))
