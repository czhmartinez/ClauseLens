"""user_account 加 employee_no（用户中心的工号口径）

背景（2026-09-07）：接 AI 网关时发现本系统只存了 external_user_id（友空间 userId），
没有工号。网关那侧按工号记账、按工号算额度，两边对不上就没法核对某个人花了多少。

工号来自用户中心登录时的 payload —— 之前只写进了审计日志（sso_auto_provision 那条
的 verdict），没落到账号上。这次补一列，登录时跟 role 一样每次对齐。

不加唯一约束：用户中心的工号口径是「抽不到就回落成 userid」，理论上不会撞，但那是
上游的保证不是本库的；加了唯一约束一旦上游回落逻辑变化，这里会在登录时直接 500。
连接键仍然是 external_user_id，这一列只做对账用。

可加列、nullable、不动现有数据（旧行 NULL = 那个人还没再登录过），可逆。

Revision ID: 0018
Revises: 0017
Create Date: 2026-09-07
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0018"
down_revision: Union[str, None] = "0017"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("user_account", sa.Column("employee_no", sa.String(length=64), nullable=True))


def downgrade() -> None:
    op.drop_column("user_account", "employee_no")
