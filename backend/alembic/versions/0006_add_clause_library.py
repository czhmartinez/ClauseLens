"""add clause_library — P2.1 标准条款库

按合同类型/风险点组织的标准条款：检测到风险自动推荐+一键插入；法务自助维护。
新建独立表、不动现有数据（可逆：downgrade drop 表）。

Revision ID: 0006
Revises: 0005
Create Date: 2026-07-25
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: Union[str, None] = "0005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "clause_library",
        sa.Column("id", sa.Integer(), autoincrement=True, primary_key=True),
        sa.Column("ctype", sa.String(length=128), nullable=True),
        sa.Column("category", sa.String(length=64), nullable=False),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("risk_tags", sa.JSON(), nullable=True),
        sa.Column("source", sa.String(length=255), nullable=True),
        sa.Column("owner_dept", sa.String(length=32), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("version", sa.String(length=32), nullable=False, server_default="1.0"),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), onupdate=sa.func.now()),
    )
    op.create_index("ix_clause_library_ctype", "clause_library", ["ctype"])
    op.create_index("ix_clause_library_category", "clause_library", ["category"])


def downgrade() -> None:
    op.drop_index("ix_clause_library_category", table_name="clause_library")
    op.drop_index("ix_clause_library_ctype", table_name="clause_library")
    op.drop_table("clause_library")
