"""What a bucket is for (buckets.purposes: runs' files, commits' artifacts), and where a commit's artifacts are (ci_commits.storage_url)

Revision ID: 3b861e145164
Revises: b8d0f2a4c6e9
Create Date: 2026-12-01 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = '3b861e145164'
down_revision = 'b8d0f2a4c6e9'
branch_labels = None
depends_on = None


def has_column(table, column):
  return any(c['name'] == column for c in sa.inspect(op.get_bind()).get_columns(table))


def upgrade():
  # the buckets connected so far take runs' files: their artifacts stay where they are, on the server
  if not has_column('buckets', 'purposes'):
    op.add_column('buckets', sa.Column('purposes', postgresql.JSONB(), nullable=False, server_default=sa.text("'[\"runs\"]'::jsonb")))
  # no index: commits are found by project and hexsha, then say where their artifacts are
  if not has_column('ci_commits', 'storage_url'):
    # nullable without a default: only the catalog changes, but with a short exclusive lock on a big table: we give
    # up after a few seconds rather than wait behind long queries. If it times out, run the migration again.
    op.execute("SET LOCAL lock_timeout = '10s'")
    op.add_column('ci_commits', sa.Column('storage_url', sa.String(), nullable=True))


def downgrade():
  op.drop_column('ci_commits', 'storage_url')
  op.drop_column('buckets', 'purposes')
