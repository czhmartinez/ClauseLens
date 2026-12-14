"""Create the optional approval form field mapping table. No deployment-specific data is seeded."""
import sqlalchemy as sa
from alembic import op

revision = '0030'
down_revision = '0029'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('form_field_map',
        sa.Column('column_code', sa.String(64), primary_key=True),
        sa.Column('role', sa.String(32), nullable=False),
        sa.Column('field_name', sa.String(64), nullable=False),
        sa.Column('updated_by', sa.String(64)),
        sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False))



def downgrade():
    op.drop_table('form_field_map')
