"""legal_risk 加对抗复核三列（adv_verdict / adv_reason / adv_origin，SPEC-19）

背景（2026-08-19）：多智能体对抗复核（挑战者逐条质疑常法发现 + 漏报猎人补漏 +
代码仲裁）的裁决需落库——历史冷加载必须回传与实时一致的裁决标注（可审计，
不做 live-only）。裁决只标注不删除；高危被驳回存 disputed 升级法务裁决。

可加列、全 nullable、不动现有数据（旧行 NULL = 未跑对抗复核），可逆。

Revision ID: 0014
Revises: 0013
Create Date: 2026-08-19
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: Union[str, None] = "0013"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("legal_risk", sa.Column("adv_verdict", sa.String(length=16), nullable=True))
    op.add_column("legal_risk", sa.Column("adv_reason", sa.Text(), nullable=True))
    op.add_column("legal_risk", sa.Column("adv_origin", sa.String(length=16), nullable=True))


def downgrade() -> None:
    op.drop_column("legal_risk", "adv_origin")
    op.drop_column("legal_risk", "adv_reason")
    op.drop_column("legal_risk", "adv_verdict")
