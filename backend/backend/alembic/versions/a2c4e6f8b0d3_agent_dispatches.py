"""CI workflows that run a project's batches when none of its agents is online (agent_dispatches).

A row per project or folder, set by its owners (backend/agent_dispatch.py, docs/design/batch-agents.md).

Revision ID: a2c4e6f8b0d3
Revises: f0b2d4e6a8c1
Create Date: 2026-12-03 21:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a2c4e6f8b0d3'
down_revision = 'f0b2d4e6a8c1'
branch_labels = None
depends_on = None


def has_table(table):
  return sa.inspect(op.get_bind()).has_table(table)


def upgrade():
  # the app creates the tables its models have (Base.metadata.create_all), maybe before this ran
  if has_table('agent_dispatches'):
    return
  op.create_table(
    'agent_dispatches',
    sa.Column('id', sa.Integer(), primary_key=True),
    sa.Column('project', sa.String(), nullable=False, unique=True),
    sa.Column('provider', sa.String(), nullable=False),
    sa.Column('host', sa.String(), nullable=False),
    sa.Column('repo', sa.String(), nullable=False),
    sa.Column('workflow', sa.String(), nullable=False),
    sa.Column('ref', sa.String(), nullable=False),
    sa.Column('secret_encrypted', sa.Text(), nullable=True),
    sa.Column('created_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('updated_at', sa.DateTime(), nullable=False),
    sa.Column('dispatched_at', sa.DateTime(), nullable=True),
    sa.Column('last_status', sa.Text(), nullable=True),
  )


def downgrade():
  if has_table('agent_dispatches'):
    op.drop_table('agent_dispatches')
