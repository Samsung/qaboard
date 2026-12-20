"""An automated tuning's search, kept with the request an agent ran (batch_requests.journal).

So that the same tuning started again continues its search on any agent (backend/agents.py).

Revision ID: b4d6f8a0c2e5
Revises: a2c4e6f8b0d3
Create Date: 2026-12-03 23:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b4d6f8a0c2e5'
down_revision = 'a2c4e6f8b0d3'
branch_labels = None
depends_on = None


def has_column(table, column):
  inspector = sa.inspect(op.get_bind())
  return inspector.has_table(table) and any(c['name'] == column for c in inspector.get_columns(table))


def upgrade():
  # the app creates the tables its models have (Base.metadata.create_all), maybe before this ran: then with the column
  if not has_column('batch_requests', 'journal'):
    op.add_column('batch_requests', sa.Column('journal', sa.Text(), nullable=True))


def downgrade():
  if has_column('batch_requests', 'journal'):
    op.drop_column('batch_requests', 'journal')
