"""Whether runs miss their targets

Revision ID: c8e0a2b4d6f9
Revises: b7d9f1a3c5e8
Create Date: 2026-12-23 08:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = 'c8e0a2b4d6f9'
down_revision = 'b7d9f1a3c5e8'
branch_labels = None
depends_on = None


def has_column(table, column):
  return any(c['name'] == column for c in sa.inspect(op.get_bind()).get_columns(table))


def upgrade():
  # nullable and without a default: PostgreSQL doesn't rewrite the table, however large. It only needs a short lock:
  # we give up rather than wait behind long queries, since all the queries on the table then wait behind us
  # (migrate.sh tries again)
  if not has_column('outputs', 'missed'):
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.add_column('outputs', sa.Column('missed', postgresql.JSONB(), nullable=True))


def downgrade():
  op.drop_column('outputs', 'missed')
