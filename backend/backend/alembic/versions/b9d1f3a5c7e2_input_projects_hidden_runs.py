"""Inputs: the live filter's state in input_projects.hidden_runs, instead of a list sent with every query.

The inputs whose runs in a project were all deleted were a list cached in Redis and sent as two arrays with each query
of the Inputs page: megabytes of SQL with 100k hidden inputs, and past what fits in work_mem PostgreSQL stopped hashing
it and compared every row with the whole list (minutes). Now a column, refreshed per project when runs are deleted
or restored (input_catalog.refresh_hidden). A nullable column without a default: no rewrite. NULL is "not hidden": the
first request of each project fills it.

Revision ID: b9d1f3a5c7e2
Revises: a7c3e5f9b1d4
Create Date: 2026-12-02 16:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'b9d1f3a5c7e2'
down_revision = 'a7c3e5f9b1d4'
branch_labels = None
depends_on = None


def upgrade():
  bind = op.get_bind()
  bind.execute(sa.text("SET LOCAL lock_timeout = '10s'"))
  bind.execute(sa.text("ALTER TABLE input_projects ADD COLUMN IF NOT EXISTS hidden_runs integer"))


def downgrade():
  op.execute("ALTER TABLE input_projects DROP COLUMN IF EXISTS hidden_runs")
