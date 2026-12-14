"""legal_risk 加 category 列（风险分类六维度，借鉴升级 2.2）

背景（2026-07-30）：常法审查 LLM 已按 prompt 输出六维度 category（liability/termination/
payment/ip/governing_law/other），reviewer 归一化后入 LegalRiskOut.category，但落库断点
（LegalRisk 无此列）导致历史冷加载丢失维度标签。补列打通全链路。

可加列、nullable、不动现有数据（旧行 NULL → 前端按 other 兜底），可逆。

Revision ID: 0011
Revises: 0010
Create Date: 2026-07-30
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: Union[str, None] = "0010"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("legal_risk", sa.Column("category", sa.String(length=24), nullable=True))


def downgrade() -> None:
    op.drop_column("legal_risk", "category")
