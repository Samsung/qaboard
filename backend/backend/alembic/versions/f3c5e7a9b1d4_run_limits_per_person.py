"""Limits on new runs per person and month (backend/limits.py): their counters, and the limits admins set per person.

- run_counters: new runs per account (`user:<id>`) and month (`2026-12`, UTC). In the database: a monthly count
  can't depend on Redis keeping a key, nor be counted apart by each process. A row per counted person and month.
- users.limits: what admins set for one person instead of the server's limits ({"runs_per_person_month": 5000,
  "requests_per_minute": null}: null is no limit). Adding a column with a constant default writes no row.
Also declared in the models, for databases created by the app.

Revision ID: f3c5e7a9b1d4
Revises: e8a0c2d4f6b8
Create Date: 2026-12-07 10:00:00.000000
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = 'f3c5e7a9b1d4'
down_revision = 'e8a0c2d4f6b8'
branch_labels = None
depends_on = None


def has_table(table):
  return sa.inspect(op.get_bind()).has_table(table)


def has_column(table, column):
  return any(c['name'] == column for c in sa.inspect(op.get_bind()).get_columns(table))


def upgrade():
  # the app creates the tables its models have (Base.metadata.create_all), maybe before this ran
  if not has_table('run_counters'):
    op.create_table(
      'run_counters',
      sa.Column('subject', sa.String(), primary_key=True),
      sa.Column('period', sa.String(), primary_key=True),
      sa.Column('count', sa.BigInteger(), nullable=False, server_default='0'),
    )
  if not has_column('users', 'limits'):
    op.add_column('users', sa.Column('limits', postgresql.JSONB(), nullable=False, server_default='{}'))


def downgrade():
  op.drop_column('users', 'limits')
  op.execute("DROP TABLE IF EXISTS run_counters")
