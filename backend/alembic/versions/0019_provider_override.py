"""provider_override：让管理员在界面上改模型端点，不用发版

背景（2026-09-08）：接 AI 网关之后改模型的频率变高了 —— 网关上模型随时增删、team 白名单
也会变，管理员想换个模型不该等一次滚动重启。

2026-09-02 删过一次热改层（0016 建 app_kv、0017 当天 drop），当时的理由是「落盘要挂 PVC，
backend 有状态」。这次不落盘、走 PG，那个理由不成立；「生产从没用过」这条也随接网关失效。

**环境变量仍然是默认值**，这张表只存覆盖：某列为 NULL = 用环境变量那个。所以没写过这张表
的环境行为完全不变，也不需要往里塞初始数据。

use_gateway_key 是走不走 AI 网关的显式开关，不从 base_url 猜 —— 猜的话网关换地址、或者起
第二个网关时会静默判错。它为 true 时 api_key 由后端按当前用户去用户中心取，界面上那一栏
置灰（填了也不会被用）。

is_external 不在这张表里：脱敏逻辑按原有的来，不给界面放开。

Revision ID: 0019
Revises: 0018
Create Date: 2026-09-08
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0019"
down_revision: Union[str, None] = "0018"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "provider_override",
        # 档位名（local / domestic / frontier / adversarial）就是主键：一档最多一条
        sa.Column("tier", sa.String(length=32), primary_key=True),
        # 全部可空 —— NULL 表示「这一项不覆盖，用环境变量的」
        sa.Column("base_url", sa.String(length=512)),
        sa.Column("model", sa.String(length=128)),
        sa.Column("api_key", sa.String(length=512)),
        sa.Column("api_style", sa.String(length=16)),
        sa.Column("timeout_seconds", sa.Float()),
        sa.Column("max_retries", sa.Integer()),
        sa.Column("no_cache", sa.Boolean()),
        sa.Column("enabled", sa.Boolean()),
        sa.Column("use_gateway_key", sa.Boolean()),
        sa.Column("updated_by", sa.String(length=64)),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("provider_override")
