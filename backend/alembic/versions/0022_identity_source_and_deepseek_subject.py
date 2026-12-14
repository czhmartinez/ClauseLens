"""记录来源身份与跨来源 DeepSeek 隔离主体

Revision ID: 0022
Revises: 0021
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("user_account", sa.Column("identity_source", sa.String(length=16), nullable=True))
    op.add_column("user_account", sa.Column("canonical_employee_no", sa.String(length=64), nullable=True))
    op.execute(
        "UPDATE user_account SET identity_source = 'yonyou', canonical_employee_no = employee_no "
        "WHERE external_user_id IS NOT NULL"
    )
    op.drop_constraint("uq_user_account_external_user_id", "user_account", type_="unique")
    op.create_unique_constraint(
        "uq_user_account_identity_source_external_user_id",
        "user_account",
        ["identity_source", "external_user_id"],
    )


def downgrade() -> None:
    bind = op.get_bind()
    duplicate = bind.execute(
        sa.text(
            "SELECT external_user_id FROM user_account WHERE external_user_id IS NOT NULL "
            "GROUP BY external_user_id HAVING COUNT(*) > 1 LIMIT 1"
        )
    ).first()
    if duplicate is not None:
        raise RuntimeError("存在跨来源同值 external_user_id，不能安全恢复旧唯一约束")
    op.drop_constraint("uq_user_account_identity_source_external_user_id", "user_account", type_="unique")
    op.create_unique_constraint("uq_user_account_external_user_id", "user_account", ["external_user_id"])
    op.drop_column("user_account", "canonical_employee_no")
    op.drop_column("user_account", "identity_source")
