"""add audit_log.prev_hash + content_hash — P1.6 审计哈希链（不可篡改）

P1.6：审计全覆盖 + 防篡改。audit_log 加两列：
- prev_hash：上一条审计的 content_hash（链首为 ""）。
- content_hash：sha256(prev_hash + 本条 canonical payload)。任意一行被改/删 →
  其后所有 content_hash 链式失效，verify_audit_chain() 可定位篡改点。

历史行（迁移前已存在）prev_hash/content_hash 为 NULL：视为"链前记录"，
校验时跳过（不对历史补链，避免改写既有数据）。可加列、nullable、不丢数据。

Revision ID: 0005
Revises: 0004
Create Date: 2026-07-25
"""
from __future__ import annotations

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: Union[str, None] = "0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("audit_log", sa.Column("prev_hash", sa.String(length=64), nullable=True))
    op.add_column("audit_log", sa.Column("content_hash", sa.String(length=64), nullable=True))
    op.create_index("ix_audit_log_content_hash", "audit_log", ["content_hash"])


def downgrade() -> None:
    op.drop_index("ix_audit_log_content_hash", table_name="audit_log")
    op.drop_column("audit_log", "content_hash")
    op.drop_column("audit_log", "prev_hash")
