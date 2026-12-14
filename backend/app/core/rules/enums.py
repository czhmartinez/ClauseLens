"""内规引擎领域枚举。"""
from __future__ import annotations

from enum import Enum


class JudgeMethod(str, Enum):
    DETERMINISTIC = "确定性"
    HYBRID = "混合"
    LLM = "LLM"


class Severity(str, Enum):
    HIGH = "高"
    MEDIUM = "中"
    LOW = "低"


class RuleStatus(str, Enum):
    PASS = "通过"
    VIOLATED = "违反"
    NEEDS_CONFIRM = "需确认"
    NOT_APPLICABLE = "不适用"
