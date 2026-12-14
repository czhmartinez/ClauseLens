"""app_kv：进程外键值存储（后端去状态化）

Revision ID: 0016
Revises: 0015

原先落在容器盘 / 进程内的四样小状态搬进这张表（见 app/core/app_kv.py）：
provider_overrides / app_overrides（/settings 的改动）、yonyou_token（用友应用级 token）、
law_kb_state（灌法条库指纹）。搬完后 backend 不再需要任何 PVC —— local-path 的 RWO 卷
钉死单节点、发版只能 Recreate（几十秒空窗），多副本也起不来；这是那条路的第一块砖。
只增一张表，不动现有数据，downgrade 即 drop。
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0016"
down_revision: Union[str, None] = "0015"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "app_kv",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("value", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("app_kv")
