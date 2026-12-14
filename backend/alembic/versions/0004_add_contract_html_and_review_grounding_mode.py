"""add contract.original_html + review_record.grounding_mode — UI 表格保留 + 常法真值持久化

产品决策 2026-06-28：
1) contract.original_html：粘贴/docx 导入的原文 HTML（带表格结构），跨页透传供
   审查页右栏 / 修订页右栏渲染。R-001 守护：判定层仍只读 full_text 纯文本。
2) review_record.grounding_mode：常法 grounding 真值（library_hit/web_search/ungrounded/blocked），
   前端历史冷加载优先用本列，老记录 NULL 时回退反推（不丢数据）。

可加列、nullable、不丢数据。

Revision ID: 0004
Revises: 0003
Create Date: 2026-06-28
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0004"
down_revision: Union[str, None] = "0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("contract", sa.Column("original_html", sa.Text(), nullable=True))
    op.add_column("review_record", sa.Column("grounding_mode", sa.String(length=16), nullable=True))


def downgrade() -> None:
    op.drop_column("review_record", "grounding_mode")
    op.drop_column("contract", "original_html")
