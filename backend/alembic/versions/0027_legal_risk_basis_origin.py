"""add legal_risk.basis_origin（常法依据来源：模型自选 / 系统按议题匹配）

冷加载与复用需要区分两者：系统匹配的依据须法务复核，没有这一列时历史记录里无法分辨。
纯加列，旧记录为 NULL（按原有规则派生），可逆。

Revision ID: 0027
Revises: 0026
Create Date: 2026-10-24
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0027"
down_revision: Union[str, None] = "0026"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("legal_risk", sa.Column("basis_origin", sa.String(length=16), nullable=True))


def downgrade() -> None:
    op.drop_column("legal_risk", "basis_origin")
