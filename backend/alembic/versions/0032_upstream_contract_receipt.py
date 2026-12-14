"""Persist provider-neutral submission receipts alongside imported contracts."""

import sqlalchemy as sa
from alembic import op

from app.models.base import JSONType

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("contract", sa.Column("upstream_key", sa.String(64), nullable=True))
    op.add_column("contract", sa.Column("upstream_submission", JSONType, nullable=True))
    op.create_index("ix_contract_upstream_key", "contract", ["upstream_key"], unique=True)


def downgrade():
    op.drop_index("ix_contract_upstream_key", table_name="contract")
    op.drop_column("contract", "upstream_submission")
    op.drop_column("contract", "upstream_key")
