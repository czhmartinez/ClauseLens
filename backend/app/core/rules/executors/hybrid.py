"""混合执行器：需外部数据者 v1 降级“需确认”，其余走 LLM 语义判定。

其中「付款条件与履约进度匹配性」先跑**确定性算术前置校验**（分期比例/金额闭合）：
证据齐全且不闭合 → 直接判违反（纯代码、可复算）；证据不全 → 交回 LLM 语义判定。
"""
from __future__ import annotations

from app.core.llm.router import Sensitivity
from app.core.rules.enums import RuleStatus
from app.core.rules.executors.base import BaseExecutor, make_result
from app.core.rules.executors.deterministic import payment as payment_rule
from app.core.rules.executors.llm_rule import ChatFn, LLMRuleExecutor

# 需比对工商/税务登记/主数据等外部数据，v1 暂无接口 → 降级需确认（v2 接主数据后转确定性）。
EXTERNAL_DATA_KEYWORDS = ("主体信息准确性",)
# 付款分期算术前置校验挂靠的规则（混合判定里含「付款比例」这一确定性部分）。
PAYMENT_ARITHMETIC_KEYWORDS = ("付款条件与履约进度匹配性", "付款与履约进度匹配性")


class HybridExecutor(BaseExecutor):
    def __init__(self, sensitivity: Sensitivity = Sensitivity.GENERAL, chat: ChatFn | None = None,
                 business_context: str = "", **llm_options) -> None:
        self._llm = LLMRuleExecutor(sensitivity=sensitivity, chat=chat, business_context=business_context, **llm_options)

    def judge(self, rule, facts, full_text):
        if any(k in (rule.name or "") for k in EXTERNAL_DATA_KEYWORDS):
            return make_result(
                rule, RuleStatus.NEEDS_CONFIRM,
                reason="需比对工商/税务登记等外部数据，v1 降级为需确认（v2 接主数据后转确定性）",
            )
        if any(k in (rule.name or "") for k in PAYMENT_ARITHMETIC_KEYWORDS):
            hit = payment_rule.judge(rule, facts)
            if hit is not None:
                return self._with_prepay_note(hit, facts)   # 确定性证据成立：不烧 LLM、结论可复算
            return self._with_prepay_note(self._llm.judge(rule, facts, full_text), facts, rule)
        return self._llm.judge(rule, facts, full_text)

    @staticmethod
    def _with_prepay_note(result, facts, rule=None):
        """100% 预付提示（R-10d，纯代码）追加到本规则结果：
        已判违反则在原因后追加一句并留 detail 标记（不打 advisory，避免把违反移出门槛）；
        否则（通过/需确认）转为 advisory 提示，保留原判定理由供复核。不改比例合计判定。"""
        note = payment_rule.prepay_hit(facts)
        if note is None:
            return result
        detail = {**(result.detail or {}), "prepay_100": note}
        if result.status == RuleStatus.VIOLATED:
            return result.model_copy(update={
                "reason": f"{result.reason or ''}；另：{payment_rule.PREPAY_REASON}", "detail": detail})
        if (result.detail or {}).get("llm_error"):
            return result            # LLM 故障的需确认保持原样，不用提示盖掉
        adv = payment_rule.prepay_advisory(rule, facts) if rule is not None else None
        if adv is None:
            return result
        prior = f"（模型判定：{result.status.value}，{result.reason}）" if result.reason else ""
        return adv.model_copy(update={
            "reason": f"{payment_rule.PREPAY_REASON}{prior}", "detail": {**detail, "advisory": True}})
