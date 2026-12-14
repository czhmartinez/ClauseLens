"""角色枚举（与 user_account.role 取值对齐）。"""
from __future__ import annotations

from enum import Enum


class Role(str, Enum):
    BUSINESS = "业务"
    LEGAL = "法务"
    FINANCE = "财务"
    ADMIN = "管理员"
