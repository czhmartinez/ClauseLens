"""审批意见模板及业务子类；仅新增表，既有意见及配置保持原样。"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = '0028'
down_revision = '0027'
branch_labels = None
depends_on = None
json_type = sa.JSON().with_variant(postgresql.JSONB(), 'postgresql')


def upgrade():
    op.create_table('opinion_subtype',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('category_id', sa.String(64), sa.ForeignKey('rule_category.id'), nullable=False),
        sa.Column('name', sa.String(128), nullable=False), sa.Column('condition', sa.Text(), nullable=False),
        sa.Column('enabled', sa.Boolean(), nullable=False), sa.Column('version', sa.Integer(), nullable=False),
        sa.UniqueConstraint('category_id', 'name'))
    op.create_index('ix_opinion_subtype_category_id', 'opinion_subtype', ['category_id'])
    op.create_table('opinion_template',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('subtype_id', sa.Integer(), sa.ForeignKey('opinion_subtype.id'), nullable=False),
        sa.Column('name', sa.String(255), nullable=False), sa.Column('body', sa.Text(), nullable=False),
        sa.Column('fields', json_type, nullable=False), sa.Column('requirements', sa.Text(), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False), sa.Column('published_version', sa.Integer()),
        sa.Column('enabled', sa.Boolean(), nullable=False), sa.Column('is_default', sa.Boolean(), nullable=False),
        sa.Column('created_by', sa.String(64), nullable=False),
        sa.Column('updated_at', sa.DateTime(), server_default=sa.func.now(), nullable=False))
    op.create_index('ix_opinion_template_subtype_id', 'opinion_template', ['subtype_id'])
    op.create_index('uq_opinion_default', 'opinion_template', ['subtype_id'], unique=True,
                    postgresql_where=sa.text('is_default'), sqlite_where=sa.text('is_default = 1'))
    op.create_table('opinion_template_revision',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('template_id', sa.Integer(), sa.ForeignKey('opinion_template.id'), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False), sa.Column('content', json_type, nullable=False),
        sa.Column('published_by', sa.String(64), nullable=False),
        sa.Column('published_at', sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint('template_id', 'version'))
    op.create_index('ix_opinion_template_revision_template_id', 'opinion_template_revision', ['template_id'])


def downgrade():
    op.drop_table('opinion_template_revision')
    op.drop_table('opinion_template')
    op.drop_table('opinion_subtype')
