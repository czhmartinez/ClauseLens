"""LLM 内规执行器：只判该条内规、禁法律分析、逐字证据、低置信→需确认。经分级路由。

可信度设计（用户对内规审查可信度的质疑，2026-10-22）：
- **证据可验证**：判「违反」必须给出能在原文定位的逐字证据；定位不到 → 降为需确认（不采信）；
- **低置信**：confidence 低于阈值 → 需确认；
- **长合同截断**：后文没给模型看时，「未约定」类违反 → 需确认。
三条都只为了一件事：**系统说不准的时候，不要冒充「合同有问题」**。
"""
from __future__ import annotations

import json
import logging
import re
import unicodedata
from typing import Callable

from app.core.llm.router import Sensitivity
from app.core.rules.enums import RuleStatus
from app.core.rules.executors.base import BaseExecutor, make_result

INTERNAL_RULE_SYS = (
    "你是示例组织公司的合同审核人，按公司内规审查这一条。你的产出要像资深审核人写给业务同事的意见，"
    "不是逐字查错工具。\n"
    "判断顺序：\n"
    "1) 先想清楚这条内规要防的**业务风险**是什么，并认清我方（本组织及下属分子公司）在合同中的角色"
    "（买方/委托方 vs 卖方/服务方 vs 内部关联方）；再看合同有没有**以任何表述**防住该风险"
    "（不要求用规则原文的词、不要求单独成条、不要求在特定位置）。防住了就判「通过」。\n"
    "2) **抓大放小、直击实质漏洞与跨条款矛盾**：重点核查合同是否存在实质性商业风险或前后文自相矛盾，例如：\n"
    "   - 跨条款数量/频次/标准冲突（如前文写2场培训/交付，后文排期或计费写3场）；\n"
    "   - 生效条件前后冲突（如一条写「双方法定代表人签字并盖章生效」，另一条写「双方盖章之日起生效」）；\n"
    "   - 付款与履约严重失衡（如100%全额预付/先款后服，却无里程碑验收、无服务方迟延/质量违约金）；\n"
    "   - 费用敞口无上限（如差旅、食宿、公杂费由我方承担但未约定舱位/住宿标准及费用封顶上限）；\n"
    "   - 外部文件反客为主（如约定未作为附件列明的工作说明书SOW、报价单或对方单方规则优先于主合同）；\n"
    "   - 知识产权与集团使用受限（如我方付费定制成果知识产权归对方独占，或禁止本组织关联公司共享使用）。\n"
    "   只有风险真实存在、且合同没有其他条款覆盖时，才判「违反」。"
    "仅凭「没出现某个关键词」「没有单独条款」「格式/体例不规范」不得判违反。\n"
    "3) 判「违反」时，reason 必须说明**对我方的实际影响与谈判要点**"
    "（多付多少钱、失去什么救济、哪两条之间矛盾、什么环节会卡住），不要复述规则条文；"
    "说不出实际影响就判「需确认」。\n"
    "4) evidence 必须逐字摘自合同原文（程序会校验，定位不到即不采信）。\n"
    "5) 不报错别字、格式、排版类问题——由专门的文本规范性规则统一处理，不在此重复。\n"
    "6) 严禁输出法律层面分析（合同效力、法条、违法性等留给常法层）；信息不足或低置信时判「需确认」。\n"
    "7) 写法像审批批注，结论先行，不写核对过程、不逐项罗列、不写「综上」：违反或需确认时 reason 用一两句写清"
    "「缺什么或哪两处冲突 + 对我方的后果」，不超过 80 字；通过或不适用时只写一句由哪条约定防住，不超过 40 字。"
    "remediation 写一句可执行的修改要求，不超过 50 字。\n"
    "只返回 JSON：{\"status\":\"通过|违反|需确认|不适用\",\"evidence\":\"原文片段\","
    "\"reason\":\"理由\",\"remediation\":\"整改建议\",\"confidence\":0.0}"
)

ChatFn = Callable[[list[dict], Sensitivity], str]

# 单条内规判定可送的正文上限（字符）。放太宽烧 token，放太窄会把「没看到」判成「未约定」。
INTERNAL_MAX_CHARS = 12000
# 「依据缺失」类判定用语：合同被截断时，这类违反降为需确认（后文可能有约定）
_ABSENCE_HINTS = ("未约定", "未明确", "未见", "未载明", "未列明", "缺少", "缺失", "没有约定")

logger = logging.getLogger(__name__)

# 证据最少字数：太短的片段（如「甲方」）在全文里必然能匹配上，验不出真伪
_EVIDENCE_MIN_LEN = 6

# 「占位符」类结论的原文标记：模型说「金额是占位符/未填写」，原文里必须有这类标记才算数。
# 真实误判：表格里两列写着「/」（表示不适用），模型据此断言「金额仍为占位符」。
_PLACEHOLDER_MARKS = ("【", "】", "____", "＿＿", "××", "XX", "xx", "（）", "()")
_PLACEHOLDER_HINTS = ("占位符", "未填写", "留空", "空白处", "模板未替换", "未替换")


def claims_placeholder_but_none(reason: str, evidence: str, full_text: str) -> bool:
    """结论说「有占位符/未填写」，但原文找不到任何占位符标记 —— 结论与原文事实矛盾。"""
    blob = f"{reason or ''}{evidence or ''}"
    if not any(h in blob for h in _PLACEHOLDER_HINTS):
        return False
    return not any(m in (full_text or "") for m in _PLACEHOLDER_MARKS)


def _norm_for_match(s: str) -> str:
    """比对用归一：NFKC（全半角）+ 去掉空白与标点。中文证据常因换行/标点差异无法逐字相等。"""
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", s or ""), flags=re.UNICODE)


def evidence_verifiable(evidence: str, full_text: str) -> bool:
    """证据能否在合同原文里定位（容忍空白/标点差异，不容忍换词改字）。"""
    ev = _norm_for_match(evidence)
    if len(ev) < _EVIDENCE_MIN_LEN:
        return False
    return ev in _norm_for_match(full_text)

_STATUS = {
    "通过": RuleStatus.PASS, "违反": RuleStatus.VIOLATED,
    "需确认": RuleStatus.NEEDS_CONFIRM, "不适用": RuleStatus.NOT_APPLICABLE,
}


class LLMRuleExecutor(BaseExecutor):
    def __init__(self, sensitivity: Sensitivity = Sensitivity.GENERAL,
                 chat: ChatFn | None = None, min_confidence: float = 0.5,
                 business_context: str = "", max_chars: int | None = INTERNAL_MAX_CHARS) -> None:
        self.sensitivity = sensitivity
        self._chat = chat
        self.min_confidence = min_confidence
        self.max_chars = max_chars
        # 签约背景区块（反馈 4）：已渲染的 prompt 尾部；注入在脱敏之后（红线2 安全关键顺序）。
        self._biz_ctx = business_context

    def judge(self, rule, facts, full_text):
        from app.core.llm.outbound import known_entities_from_facts, prepare_outbound
        from app.services.context_inject import detect_our_stance, format_ocr_context, format_scan_notice
        ocr_block = format_ocr_context(facts, full_text)
        stance_block = detect_our_stance(facts, full_text) + format_scan_notice(facts)
        verifiable_text = f"{full_text}{ocr_block}" if ocr_block else full_text
        # 红线2 脱敏外送：与常法同一出口 prepare_outbound（预算 → 拼接 → 脱敏）。chat 为 None
        # （会走真实 select_provider 外发）时脱敏，输出（evidence/reason/remediation 引用的原文片段）
        # 按 mapping 还原；chat 注入时跳过（测试 stub 不碰网络，不污染 stub 断言）。
        # 审计在主 review 层已有，此处不落。上下文块（立场/签约背景/OCR）与正文同批脱敏，
        # 不再先脱敏后拼接，避免背景里的主体名/金额未脱敏外发。
        provider = None
        if self._chat is None:
            from app.core.llm.router import select_provider
            _, provider = select_provider(self.sensitivity)  # 守护：涉密/海外敏感→合规端点
        # 上下文长度：以前截到 6000 字，长合同后半段的付款/交付条款模型根本看不到，
        # 于是把「没看到」判成「未约定」——典型断章取义。放宽到 12000，且**截断必须说出来**：
        # 明确告诉模型后文未提供，涉及后文的条款应判「需确认」而不是「违反」。
        send_text, _restore_fn, audit = prepare_outbound(
            self.sensitivity, provider, body=full_text,
            context_blocks=(stance_block, self._biz_ctx, ocr_block),
            max_chars=self.max_chars, known_entities=known_entities_from_facts(facts),
            redact=self._chat is None)
        snippet = send_text
        truncated = audit["body_truncated"]
        if truncated:
            snippet += (f"\n\n【提示】以上仅为合同前 {INTERNAL_MAX_CHARS} 字，后文未提供。"
                        "凡是可能由后文约定的内容，请判「需确认」，不要直接判「违反」。")
        messages = [
            {"role": "system", "content": INTERNAL_RULE_SYS},
            {"role": "user", "content": (
                f"内规名称：{rule.name}\n"
                f"违反判定条件（检查清单，判断时以它要防的风险为准，不要机械比对字面）：{rule.condition}\n\n"
                f"合同全文：\n{snippet}")},
        ]
        try:
            data = json.loads(self._invoke(messages))
        except Exception as exc:  # noqa: BLE001 - LLM/解析失败一律转人工，不误判
            logger.warning("LLM 内规判定失败 rule=%s: %s", getattr(rule, "name", "?"), exc)
            from app.core.llm.client import failure_reason
            return make_result(rule, RuleStatus.NEEDS_CONFIRM,
                               reason=f"{failure_reason(exc)}，已转人工复核",
                               detail={"llm_error": True})

        def _rst(v):
            return _restore_fn(str(v)) if v else v

        status = _STATUS.get(str(data.get("status")), RuleStatus.NEEDS_CONFIRM)
        conf = data.get("confidence")
        if isinstance(conf, (int, float)) and conf < self.min_confidence and status in (RuleStatus.PASS, RuleStatus.VIOLATED):
            status = RuleStatus.NEEDS_CONFIRM
        reason = _rst(data.get("reason"))
        evidence = _rst(data.get("evidence"))
        detail: dict | None = None
        # 证据可验证：判「违反」必须有能在原文定位的逐字证据。
        # 模型转述/编造的证据无法核对 —— 这种「违反」不采信，转人工（可信度 > 召回）。
        if status == RuleStatus.VIOLATED and not evidence_verifiable(evidence or "", verifiable_text):
            status = RuleStatus.NEEDS_CONFIRM
            detail = {"evidence_unverified": True}
            reason = ("模型判定违反，但其引用的原文证据无法在合同中定位（疑似转述或编造），"
                      "已转人工复核" + (f"（原文理由：{reason}）" if reason else ""))
        # 与原文事实矛盾（说「占位符」但原文没有占位符标记）→ 不采信，转人工
        if status == RuleStatus.VIOLATED and claims_placeholder_but_none(reason or "", evidence or "", verifiable_text):
            status = RuleStatus.NEEDS_CONFIRM
            detail = {**(detail or {}), "contradicts_source": True}
            reason = ("模型称合同存在占位符/未填写内容，但原文未发现占位符标记，结论与原文不符，"
                      "已转人工复核" + (f"（原文理由：{reason}）" if reason else ""))
        # 长合同保护：后文没给模型看时，「未约定/未见」类判定不能直接算违反——
        # 那可能是后文写了（或我们截断了），属于系统性误判来源。降为需确认，转人工。
        if (truncated and status == RuleStatus.VIOLATED and reason
                and any(k in reason for k in _ABSENCE_HINTS)):
            status = RuleStatus.NEEDS_CONFIRM
            reason = (f"合同较长（超过 {INTERNAL_MAX_CHARS} 字），后文未参与本次判定；"
                      f"模型依据「未约定/未见」给出的违反请人工复核（原文理由：{reason}）")
        return make_result(rule, status, evidence=evidence, reason=reason, detail=detail,
                           remediation=_rst(data.get("remediation")) or getattr(rule, "remediation", None))

    def _invoke(self, messages) -> str:
        if self._chat is not None:
            return self._chat(messages, self.sensitivity)
        from app.core.llm import provider_store
        from app.core.llm.router import select_provider

        _, provider = select_provider(self.sensitivity)  # 守护：涉密/海外敏感→本地
        client = provider_store.client_for(provider)
        return client.chat(messages, json_mode=True)
