"""add review_record.duration_ms — 出解时长（首页驾驶舱「平均出解时长」KPI）

可加列、nullable、不丢数据：旧记录留 NULL，均值聚合只算非空行。

Revision ID: 0002
Revises: 0001
Create Date: 2026-06-25
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: Union[str, None] = "0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("review_record", sa.Column("duration_ms", sa.Integer(), nullable=True))


def downgrade() -> None:
    op.drop_column("review_record", "duration_ms")
