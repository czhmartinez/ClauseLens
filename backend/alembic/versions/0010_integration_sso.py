"""友空间 SSO 集成：user_account 加 external_user_id 映射列 + integration_ticket 一次性票据表

- ``user_account.external_user_id`` String(128) NULL + 唯一索引：友空间 userId → 本系统账号映射。
  加列 nullable、不动现有数据（既有行全 NULL=未映射）。
- ``integration_ticket`` 新表：一次性跳转票据（jti 落库，兑换时标记 used_at 防重放）。

可逆：downgrade 删表 + 删列。

Revision ID: 0010
Revises: 0009
Create Date: 2026-07-30
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: Union[str, None] = "0009"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("user_account", sa.Column("external_user_id", sa.String(length=128), nullable=True))
    op.create_unique_constraint("uq_user_account_external_user_id", "user_account", ["external_user_id"])
    op.create_table(
        "integration_ticket",
        sa.Column("id", sa.String(length=64), primary_key=True),
        sa.Column("user_name", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("integration_ticket")
    op.drop_constraint("uq_user_account_external_user_id", "user_account", type_="unique")
    op.drop_column("user_account", "external_user_id")
