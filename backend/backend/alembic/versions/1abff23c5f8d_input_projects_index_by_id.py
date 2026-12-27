"""The Inputs page's first page reads 200 rows of input_projects, not every input of the latest batch

ix_input_projects_project_id_last_run_at ordered a project's inputs by their latest run only. The page sorts by it,
then by the input's id: inputs that share their latest run's time (added together by `qa inputs add`, run by the same
batch) were all looked up in test_inputs, then sorted (7,000 lookups for 200 rows: 0.4-0.8 s). With the id in the
index, PostgreSQL reads the rows in the page's order and stops after the page. `runs` and `hidden_runs` are included:
the facets' version (input_catalog.FACETS_VERSION_SQL) is read from the index alone where the table is vacuumed.

input_projects grows with every project's inputs: the new index is built CONCURRENTLY, without blocking runs that
record their input, then the old one is dropped. Older versions of QA-Board use the new one for the same queries.

Revision ID: 1abff23c5f8d
Revises: c5e7a9b1d3f6
Create Date: 2026-12-17 10:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '1abff23c5f8d'
down_revision = 'c5e7a9b1d3f6'
branch_labels = None
depends_on = None


name = 'ix_input_projects_project_id_last_run_at_id'
old = 'ix_input_projects_project_id_last_run_at'


def is_valid(index_name):
  return op.get_bind().execute(sa.text(
    "SELECT pg_index.indisvalid FROM pg_index JOIN pg_class ON pg_class.oid = pg_index.indexrelid WHERE pg_class.relname = :name"
  ), {"name": index_name}).scalar()


def upgrade():
  with op.get_context().autocommit_block():
    # a CONCURRENTLY build that failed leaves an INVALID index, that IF NOT EXISTS would keep
    if is_valid(name) is False:
      op.drop_index(name, table_name='input_projects', postgresql_concurrently=True, if_exists=True)
    op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON input_projects "
               "(project_id, last_run_at DESC, test_input_id DESC) INCLUDE (runs, hidden_runs)")
    if is_valid(name):
      op.drop_index(old, table_name='input_projects', postgresql_concurrently=True, if_exists=True)


def downgrade():
  with op.get_context().autocommit_block():
    if is_valid(old) is False:
      op.drop_index(old, table_name='input_projects', postgresql_concurrently=True, if_exists=True)
    op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {old} ON input_projects (project_id, last_run_at DESC)")
    op.drop_index(name, table_name='input_projects', postgresql_concurrently=True, if_exists=True)
