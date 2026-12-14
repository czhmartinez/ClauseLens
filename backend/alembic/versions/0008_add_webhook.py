"""add webhook_subscription — P2.5 开放集成 Webhook

外部系统订阅事件（审查完成/高危风险），事件发生时 POST 推送（HMAC 签名）。
新建独立表、不动现有数据（可逆：downgrade drop 表）。

Revision ID: 0008
Revises: 0007
Create Date: 2026-07-25
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: Union[str, None] = "0007"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "webhook_subscription",
        sa.Column("id", sa.Integer(), autoincrement=True, primary_key=True),
        sa.Column("url", sa.String(length=512), nullable=False),
        sa.Column("events", sa.String(length=255), nullable=False),
        sa.Column("secret", sa.String(length=128), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("webhook_subscription")
