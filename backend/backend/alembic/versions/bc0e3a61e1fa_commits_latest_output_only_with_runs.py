"""Commits have a latest_output_datetime only if they got runs

New commits took their authored date as latest_output_datetime, so every commit looked like it had runs. The lists of
commits show the commits that have batches or had runs (backend/api/api.py commit_is_listed): a commit whose
batches were deleted stays listed, not those created for each push by older servers or by `qa save-artifacts`.

Runs move latest_output_datetime to when they're sent (api/outputs.py, at least 5 seconds after the last time) and
starting batches from the web app to then (api/tuning.py): a commit whose value is still its authored date never
got one. The jobs that clean old commits judge those by their authored date (coalesce): nothing changes for them.

Revision ID: bc0e3a61e1fa
Revises: f3c5e7a9b1d4
Create Date: 2026-12-09 10:00:00.000000
"""
from alembic import op


# revision identifiers, used by Alembic.
revision = 'bc0e3a61e1fa'
down_revision = 'f3c5e7a9b1d4'
branch_labels = None
depends_on = None


def upgrade():
  op.execute("UPDATE ci_commits SET latest_output_datetime = NULL WHERE latest_output_datetime = authored_datetime")


def downgrade():
  op.execute("UPDATE ci_commits SET latest_output_datetime = authored_datetime WHERE latest_output_datetime IS NULL")
