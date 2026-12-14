"""规则引擎：按 judge_method 分派到对应执行器并汇总。"""
from __future__ import annotations

from app.request_tracing import traced

from app.request_tracing import TraceThreadPoolExecutor as ThreadPoolExecutor

from app.core.rules.enums import JudgeMethod, RuleStatus
from app.core.llm import provider_store
from app.core.rules.executors.base import BaseExecutor, RuleResult, make_result


def apply_advisory(rule, result: RuleResult) -> RuleResult:
    """形式/提示类规则（``check_params.advisory``）：违反只作提示，不计入违规。

    用户拍板（2026-10-22）：错别字、格式、体例这类检查不该和实质风险一起按「违反」呈现。
    - 状态降为「需确认」（枚举里没有「提示」），理由前缀标明不计入违规；
    - severity 由规则数据置为「低」，卡片上先按严重度排序时自然靠后；
    - detail 打 advisory=true：门槛计算与统计据此把这类条目单独排除。
    """
    if result.status != RuleStatus.VIOLATED:
        return result
    if not (getattr(rule, "check_params", None) or {}).get("advisory"):
        return result
    return result.model_copy(update={
        "status": RuleStatus.NEEDS_CONFIRM,
        "reason": "【提示 · 不计入违规】" + (result.reason or ""),
        "detail": {**(result.detail or {}), "advisory": True},
    })


class RuleEngine:
    def __init__(self, registry: dict[JudgeMethod, BaseExecutor]) -> None:
        self.registry = registry

    @traced
    def judge_one(self, rule, facts, full_text: str) -> RuleResult:
        """单条规则判定（SSE 逐条流式进度复用此方法）。"""
        try:
            jm = JudgeMethod(rule.judge_method)
        except ValueError:
            return make_result(rule, RuleStatus.NEEDS_CONFIRM, reason=f"未知判定方式:{rule.judge_method}")
        executor = self.registry.get(jm)
        if executor is None:
            return make_result(rule, RuleStatus.NEEDS_CONFIRM, reason=f"无 {jm.value} 执行器")
        return apply_advisory(rule, executor.judge(rule, facts, full_text))

    @traced
    def run(self, rules, facts, full_text: str, *, skip_llm: bool = False, max_workers: int = 8) -> list[RuleResult]:
        """``skip_llm``：跳过 LLM/混合规则（仅跑确定性），评测快测（Q1/Q8）用——不烧 LLM，
        确定性测量不被非确定性 LLM 污染（红线1）。跳过的规则不出现在结果里。

        ``max_workers``>1 时并发判定：规则间无依赖、执行器无共享状态、LLMClient 每次新建
        （线程安全，LLM 调用是同步阻塞 I/O——GIL 不挡）；pool.map 保序，结果顺序与串行一致，
        gate/落库/前端展示不受影响。1=串行（原行为）。"""
        rules = [rule for rule in rules if getattr(rule, "enabled", True) is not False
                 and not (skip_llm and JudgeMethod(rule.judge_method) in (JudgeMethod.LLM, JudgeMethod.HYBRID))]
        workers = max(1, min(max_workers, len(rules)))
        if workers <= 1:
            return [self.judge_one(rule, facts, full_text) for rule in rules]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            judge = provider_store.scoped(self.judge_one)
            return list(pool.map(lambda r: judge(r, facts, full_text), rules))
