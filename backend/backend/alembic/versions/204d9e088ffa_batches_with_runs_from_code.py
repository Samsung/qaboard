"""Batches with runs started from code (qaboard.start_run()) say so, in data.sdk, and their projects in
data.has_runs_from_code: those get the Runs page in the sidebar. The server marks them when it gets such runs
(backend/runs_list.py mark_runs_from_code). Here, those that already have some: start_run() shipped in November 2026,
we only read the runs created since October (outputs.created_date is indexed), not the whole table.

Repairs first the databases where bdacefe1d00c_moving_to_jsonb was stamped instead of applied (see b8e1d5c3f9a2):
batches.data and ci_commits.data are still json there, the UPDATEs below failed, and so does the code that reads them
with jsonb operators (runs_list.py, api/tuning.py). We convert them to jsonb: it rewrites the tables, which are locked
meanwhile (batches and ci_commits are small next to outputs). d2f4a6b8c0e1 could not create ix_batches_submissions on
json either: we create it.

Revision ID: 204d9e088ffa
Revises: bc0e3a61e1fa
Create Date: 2026-11-17 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


# revision identifiers, used by Alembic.
revision = '204d9e088ffa'
down_revision = 'bc0e3a61e1fa'
branch_labels = None
depends_on = None


def upgrade():
  bind = op.get_bind()
  for table in ('batches', 'ci_commits'):
    data_type = bind.execute(sa.text(
      "SELECT data_type FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = :table AND column_name = 'data'"
    ), {"table": table}).scalar()
    if data_type == 'json':
      print(f"{table}.data is json: converting it to jsonb")
      # wait a little for the lock, not behind long queries (which would block every query queued behind us): if it
      # times out, run the migration again
      op.execute("SET LOCAL lock_timeout = '10s'")
      op.alter_column(table, 'data', existing_type=sa.JSON, type_=JSONB, postgresql_using="data::jsonb")
  op.execute("CREATE INDEX IF NOT EXISTS ix_batches_submissions ON batches (id) WHERE data ? 'submissions'")

  op.execute(sa.text("""
    UPDATE batches SET data = coalesce(data, '{}'::jsonb) || '{"sdk": true}'::jsonb
    WHERE id IN (
      SELECT DISTINCT batch_id FROM outputs
      WHERE created_date >= '2026-10-01' AND (data->>'sdk') IS NOT NULL
    )
    AND NOT (coalesce(data, '{}'::jsonb) ? 'sdk')
  """))
  op.execute(sa.text("""
    UPDATE projects SET data = coalesce(data, '{}'::jsonb) || '{"has_runs_from_code": true}'::jsonb
    WHERE id IN (
      SELECT DISTINCT ci_commits.project_id FROM batches JOIN ci_commits ON ci_commits.id = batches.ci_commit_id
      WHERE batches.data ? 'sdk' AND batches.latest_output_datetime >= '2026-10-01'
    )
    AND NOT (coalesce(data, '{}'::jsonb) ? 'has_runs_from_code')
  """))


def downgrade():
  # the marks are harmless: older versions ignore them
  pass
