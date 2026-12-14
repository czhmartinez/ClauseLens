"""add contract_template + 制式合同标记（contract.template_id / review_record.template_snapshot）

制式合同模板库：预置内容已经法务/财务认可，合同显式标记模板（用户选/友空间传 code）后
与模板做确定性 diff，预置内容内规免审（免审范围由 diff 决定、不由声明决定）。
- contract_template.code 唯一：友空间对接字典键（is_standard=1 时 template_code 必填）。
- contract.template_id 可空外键：非标合同为 NULL，零行为变化。
- review_record.template_snapshot 可空 JSON：偏离快照落库，历史可解释"为何免审"（红线3）。

新建独立表 + 纯加列、不动现有数据（可逆：downgrade 对称 drop）。

Revision ID: 0013
Revises: 0012
Create Date: 2026-08-12
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: Union[str, None] = "0012"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "contract_template",
        sa.Column("id", sa.Integer(), autoincrement=True, primary_key=True),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("ctype", sa.String(length=128), nullable=True),
        sa.Column("version", sa.String(length=32), nullable=False, server_default="1.0"),
        sa.Column("full_text", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_by", sa.String(length=64), nullable=True),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), server_default=sa.func.now(), onupdate=sa.func.now()),
    )
    op.create_index("ix_contract_template_code", "contract_template", ["code"], unique=True)
    op.create_index("ix_contract_template_ctype", "contract_template", ["ctype"])
    op.add_column("contract", sa.Column("template_id", sa.Integer(), nullable=True))
    op.create_foreign_key("contract_template_id_fkey", "contract", "contract_template",
                          ["template_id"], ["id"])
    op.add_column("review_record", sa.Column("template_snapshot", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("review_record", "template_snapshot")
    op.drop_constraint("contract_template_id_fkey", "contract", type_="foreignkey")
    op.drop_column("contract", "template_id")
    op.drop_index("ix_contract_template_ctype", table_name="contract_template")
    op.drop_index("ix_contract_template_code", table_name="contract_template")
    op.drop_table("contract_template")
