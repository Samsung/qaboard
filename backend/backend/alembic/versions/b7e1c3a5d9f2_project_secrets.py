"""Secrets of projects and folders, for their integrations (project_secrets).

Owners set them in the project's Admin → Secrets; integrations use them as ${secrets.NAME} (backend/project_secrets.py,
docs/rfcs/project-integrations-and-secrets.md).

Revision ID: b7e1c3a5d9f2
Revises: 9d1e4c7a2b35
Create Date: 2026-12-13 20:00:00.000000
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = 'b7e1c3a5d9f2'
down_revision = '9d1e4c7a2b35'
branch_labels = None
depends_on = None


def has_table(table):
  return sa.inspect(op.get_bind()).has_table(table)


def upgrade():
  # the app creates the tables its models have (Base.metadata.create_all), maybe before this ran
  if has_table('project_secrets'):
    return
  op.create_table(
    'project_secrets',
    sa.Column('id', sa.Integer(), primary_key=True),
    sa.Column('scope', sa.String(), nullable=False),
    sa.Column('name', sa.String(), nullable=False),
    sa.Column('value_encrypted', sa.Text(), nullable=False),
    sa.Column('hosts', postgresql.JSONB(), nullable=False),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.Column('last_used_at', sa.DateTime(), nullable=True),
    sa.Column('last_used_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
    sa.UniqueConstraint('scope', 'name', name='project_secrets_scope_name'),
  )
  op.create_index('ix_project_secrets_scope', 'project_secrets', ['scope'])


def downgrade():
  if has_table('project_secrets'):
    op.drop_table('project_secrets')
