"""add legal_risk.basis_source + legal_risk.web_citations — 常法 grounding 落库

产品决策 2026-06-27：常法审查必须把 web_search 返回的官方来源（url + title）落到每条
risk 上，否则历史冷加载时丢，前端只能展示模型自己说的法条编号（红线3 幻觉）。

可加列、nullable、不丢数据：旧记录留 NULL，前端按存在与否优雅降级。

Revision ID: 0003
Revises: 0002
Create Date: 2026-06-27
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: Union[str, None] = "0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # basis_source = 主要法条来源 URL（单字符串，便于直接显示在 LegalPanel"常法依据"行）
    op.add_column("legal_risk", sa.Column("basis_source", sa.Text(), nullable=True))
    # web_citations = 多来源完整列表 [{url, title}]——供前端"来源"区可点击链接展示
    op.add_column("legal_risk", sa.Column("web_citations", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("legal_risk", "web_citations")
    op.drop_column("legal_risk", "basis_source")
