"""Add optimistic-lock revisions for shared mutable state.

Revision ID: 0021
Revises: 0020
Create Date: 2026-09-10
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("contract", sa.Column("key_info_version", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("provider_override", sa.Column("version", sa.Integer(), nullable=False, server_default="0"))
    op.add_column("app_setting", sa.Column("version", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    op.drop_column("app_setting", "version")
    op.drop_column("provider_override", "version")
    op.drop_column("contract", "key_info_version")
