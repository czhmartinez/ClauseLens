"""履约保证金比例（确定性）。阈值校验，禁用大模型。"""
from __future__ import annotations

from app.core.rules.enums import RuleStatus
from app.core.rules.executors.base import make_result


def judge(rule, facts, settings):
    ratio = facts.deposit_ratio
    max_ratio = (rule.check_params or {}).get("max_ratio", settings.deposit_max_ratio)
    if ratio is None:
        return make_result(rule, RuleStatus.NOT_APPLICABLE, reason="未约定/未抽到保证金比例，本规则不适用")

    detail = {"deposit_ratio": ratio, "max_ratio": max_ratio}
    if ratio > max_ratio + 1e-9:
        return make_result(
            rule, RuleStatus.VIOLATED, evidence=f"保证金比例={ratio:.2%}",
            reason=f"保证金比例 {ratio:.2%} 超过上限 {max_ratio:.0%}", detail=detail,
            remediation=f"将履约保证金比例下调至不超过 {max_ratio:.0%}",
        )
    return make_result(rule, RuleStatus.PASS, evidence=f"保证金比例={ratio:.2%}",
                       reason="保证金比例在上限内", detail=detail)
