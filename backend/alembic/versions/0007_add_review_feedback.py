"""add review_feedback — P2.4 纠错晶体化

法务对审查结果的纠错（误判/漏判/改法）落表，可沉淀为新规则/评测用例。
新建独立表、不动现有数据（可逆：downgrade drop 表）。

Revision ID: 0007
Revises: 0006
Create Date: 2026-07-25
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: Union[str, None] = "0006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "review_feedback",
        sa.Column("id", sa.Integer(), autoincrement=True, primary_key=True),
        sa.Column("review_id", sa.Integer(), sa.ForeignKey("review_record.id"), nullable=False),
        sa.Column("target_type", sa.String(length=16), nullable=False),
        sa.Column("target_key", sa.String(length=128), nullable=False),
        sa.Column("target_name", sa.String(length=255), nullable=True),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("system_output", sa.Text(), nullable=True),
        sa.Column("correction", sa.Text(), nullable=False),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("crystallized", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("crystallized_to", sa.JSON(), nullable=True),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
    )
    op.create_index("ix_review_feedback_review_id", "review_feedback", ["review_id"])


def downgrade() -> None:
    op.drop_index("ix_review_feedback_review_id", table_name="review_feedback")
    op.drop_table("review_feedback")
