"""确定性执行器：按规则名分派到对应纯代码校验。严禁调用大模型。"""
from __future__ import annotations

from app.config import get_settings
from app.core.rules.enums import RuleStatus
from app.core.rules.executors.base import BaseExecutor, guard_extraction, make_result
from app.core.rules.executors.deterministic import (
    copies,
    date as date_rule,
    deposit,
    entity,
    price_tax,
)

# 各规则依赖的抽取字段（hard=必须已知才能下结论，soft=只影响“通过”）。
# 抽取失败守卫在 DeterministicExecutor.judge 统一应用，各 judge 不重复处理（F-17）。
_DEPENDS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "price_tax": (("amounts",), ()),
    "date": (("sign_date",), ("expire_date",)),
    "entity": (("parties",), ()),
    "deposit": (("deposit_ratio",), ()),
    "copies": (("copies", "signature_clause"), ()),
}


class DeterministicExecutor(BaseExecutor):
    def __init__(self, settings=None) -> None:
        self.settings = settings or get_settings()

    def judge(self, rule, facts, full_text):
        name = rule.name or ""
        if "价税分离" in name:
            kind, result = "price_tax", price_tax.judge(rule, facts, self.settings)
        elif "日期" in name:
            kind, result = "date", date_rule.judge(rule, facts, self.settings)
        elif "主体信息完整" in name:
            kind, result = "entity", entity.judge(rule, facts, self.settings, full_text)
        elif "保证金" in name:
            kind, result = "deposit", deposit.judge(rule, facts, self.settings)
        elif "份数" in name or "生效" in name:
            kind, result = "copies", copies.judge(rule, facts, full_text, self.settings)
        else:
            return make_result(rule, RuleStatus.NEEDS_CONFIRM, reason="确定性规则未识别类型，需人工复核")
        hard, soft = _DEPENDS[kind]
        return guard_extraction(rule, facts, result, hard, soft)


__all__ = ["DeterministicExecutor", "price_tax", "date_rule", "entity", "copies", "deposit"]
