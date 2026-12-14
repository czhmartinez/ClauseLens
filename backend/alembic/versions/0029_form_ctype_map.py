"""Create the optional approval form type mapping table. No deployment-specific data is seeded."""
import sqlalchemy as sa
from alembic import op

revision = '0029'
down_revision = '0028'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('form_ctype_map',
        sa.Column('pk_bo', sa.String(64), primary_key=True),
        sa.Column('form_name', sa.String(128), nullable=False),
        sa.Column('ctype', sa.String(128), nullable=False),
        sa.Column('updated_by', sa.String(64)),
        sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False))



def downgrade():
    op.drop_table('form_ctype_map')
