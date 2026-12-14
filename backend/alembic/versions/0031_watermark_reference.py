"""Create the reference watermark table and support configurable Boolean field values. No deployment-specific data is seeded."""
import sqlalchemy as sa
from alembic import op

revision = '0031'
down_revision = '0030'
branch_labels = None
depends_on = None

def upgrade():
    op.create_table('watermark_reference',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('name', sa.String(64), nullable=False),
        sa.Column('image', sa.LargeBinary(), nullable=False),
        sa.Column('created_by', sa.String(64)),
        sa.Column('created_at', sa.DateTime(), server_default=sa.func.now(), nullable=False))
    op.add_column('form_field_map', sa.Column('match_value', sa.String(64)))



def downgrade():
    op.drop_column('form_field_map', 'match_value')
    op.drop_table('watermark_reference')
