"""删掉 app_kv 表（0016 建的，随即改走环境变量方案）

Revision ID: 0017
Revises: 0016

0016（PR #3，2026-09-02 09:46 合入并上线）建了 app_kv 承接 /settings 热改覆盖、用友应用级 token、
灌库指纹。同日拍板改走 B 方案：配置只认环境变量、热改覆盖层整个删除、指纹不要、用友 token
回进程内——这张表没有任何读写方了。生产实测建表后无人写入（0 行），drop 不丢数据。
downgrade 原样建回（与 0016 同定义）。
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0017"
down_revision: Union[str, None] = "0016"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_table("app_kv")


def downgrade() -> None:
    op.create_table(
        "app_kv",
        sa.Column("key", sa.String(64), primary_key=True),
        sa.Column("value", sa.JSON().with_variant(postgresql.JSONB(), "postgresql"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
