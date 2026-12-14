"""app_setting：运行时开关也回到界面上可改，不用发版

背景（2026-09-08）：0019 把 provider 三档的热改改回来了，但**运行时开关**（智能体编排 /
联网查法条 / 北大法宝 / 判例检索 / 图片 OCR / 对抗复核）没跟着回来 —— 页面上那张卡一直
标着「只读 · 值来自环境变量」。而这些恰恰是要反复试的东西：法宝刚接上、agent 编排开关
本身就是为了对比效果做的，每试一次都要改 deploy 仓 + 滚动重启，等于不试。

跟 0019 同一套路子、同一套理由：不落盘、走 PG（2026-09-02 删掉 0016 app_kv 时的理由是
「落盘要挂 PVC、backend 有状态」，这条对 PG 不成立；「生产从没用过」也随着接网关与法宝失效）。

**环境变量仍然是默认值**：这张表里没有的键就用环境变量那个，所以没写过它的环境行为完全
不变，也不需要塞初始数据。一行一个开关，值统一存字符串（bool 存 "true"/"false"），按代码
里声明的类型解回来 —— 这些值只有 bool 和一个枚举字符串，上 JSONB 只会换来「None 落成
JSON 'null' 字符串」那个老坑。

**COMPLIANT_TIER 刻意不在可覆盖名单里**：涉密/海外敏感发去哪一档是红线2 的信任锚，不该能
在网页上点两下改掉，它继续只认环境变量（可覆盖名单见 app/core/app_settings.py::OVERRIDABLE）。

可逆：downgrade 直接 drop，不动任何现有数据。

Revision ID: 0020
Revises: 0019
Create Date: 2026-09-08
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "app_setting",
        sa.Column("key", sa.String(length=64), primary_key=True),
        sa.Column("value", sa.String(length=256), nullable=False),
        sa.Column("updated_by", sa.String(length=64), nullable=True),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("app_setting")
