"""删掉自己发明的那套 SSO 的票据表（改接本组织用户中心）

Revision ID: 0015
Revises: 0014

原先本系统自己实现了一遍 SSO：/integration/sso/token 收友空间后端的 HMAC 签名、
本地签一次性票落 integration_ticket 表、再由 /integration/exchange 兑换。
2026-08-31 改成统一走本组织用户中心 —— 票由用户中心签，本服务只验签（core/user_center.py），
这张表和它那条路径一起废掉。

为什么不留着：一个"能凭共享密钥换任意账号 token"的端点，不用也是攻击面；
两套身份来源并存更是排查噩梦（同一个人从不同入口进来权限还不一样）。
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0015"
down_revision: Union[str, None] = "0014"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_table("integration_ticket")


def downgrade() -> None:
    op.create_table(
        "integration_ticket",
        sa.Column("id", sa.String(64), primary_key=True),
        sa.Column("user_name", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
