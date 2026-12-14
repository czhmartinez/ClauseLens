"""add contract.biz_key / contract.text_sha256（同一份合同识别，不重复审查）

- biz_key：友空间单据号 / 手工合同编号；修订版共用，不设唯一约束。
- text_sha256：原始输入规范化后的精确指纹，biz_key 缺失时兜底识别。
纯加列，不改现有数据；可逆。存量合同不回填：库里只有经正文重构后的 full_text，
算出的指纹与新口径（原始输入）对不上，回填只会制造「看似有指纹却永远不命中」的假象。

Revision ID: 0024
Revises: 0023
Create Date: 2026-10-23
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0024"
down_revision: Union[str, None] = "0023"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("contract", sa.Column("biz_key", sa.String(length=128), nullable=True))
    op.add_column("contract", sa.Column("text_sha256", sa.String(length=64), nullable=True))
    op.create_index("ix_contract_biz_key", "contract", ["biz_key"])
    op.create_index("ix_contract_text_sha256", "contract", ["text_sha256"])


def downgrade() -> None:
    op.drop_index("ix_contract_text_sha256", table_name="contract")
    op.drop_index("ix_contract_biz_key", table_name="contract")
    op.drop_column("contract", "text_sha256")
    op.drop_column("contract", "biz_key")
