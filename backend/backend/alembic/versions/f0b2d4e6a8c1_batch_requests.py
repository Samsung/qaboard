"""Batches that people ask for and that an agent of their project runs (batch_requests): `qa agent`.

A row per request, for agents to claim (backend/agents.py, docs/design/batch-agents.md). Small: rows are requests
of people.

Revision ID: f0b2d4e6a8c1
Revises: e8a0c2d4f6b9
Create Date: 2026-12-03 18:00:00.000000
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = 'f0b2d4e6a8c1'
down_revision = 'e8a0c2d4f6b9'
branch_labels = None
depends_on = None


def has_table(table):
  return sa.inspect(op.get_bind()).has_table(table)


def upgrade():
  # the app creates the tables its models have (Base.metadata.create_all), maybe before this ran
  if has_table('batch_requests'):
    return
  op.create_table(
    'batch_requests',
    sa.Column('id', sa.String(), primary_key=True),
    sa.Column('project_id', sa.String(), nullable=False),
    sa.Column('batch_id', sa.Integer(), sa.ForeignKey('batches.id', ondelete='CASCADE'), nullable=False),
    sa.Column('hexsha', sa.String(), nullable=False),
    sa.Column('status', sa.String(), nullable=False),
    sa.Column('request', postgresql.JSONB(), nullable=False),
    sa.Column('requested_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
    sa.Column('agent_token_id', sa.Integer(), sa.ForeignKey('tokens.id', ondelete='SET NULL'), nullable=True),
    sa.Column('agent', sa.String(), nullable=True),
    sa.Column('claim_id', sa.String(), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
    sa.Column('claimed_at', sa.DateTime(), nullable=True),
    sa.Column('reported_at', sa.DateTime(), nullable=True),
    sa.Column('exit_code', sa.Integer(), nullable=True),
    sa.Column('message', sa.Text(), nullable=True),
    sa.Column('log', sa.Text(), nullable=True),
  )
  op.create_index('ix_batch_requests_project_id', 'batch_requests', ['project_id'])
  op.create_index('ix_batch_requests_status_created_at', 'batch_requests', ['status', 'created_at'])


def downgrade():
  op.execute("DROP TABLE IF EXISTS batch_requests")
