"""What's left of deleted batches (deleted_batches)

Deleting a batch removes its row: the project's lists forgot that people ran on its commit. "Yours" and "Hide the CI"
dropped the commit, and lists of batches didn't say it was deleted. The server now keeps a small row per deleted
batch that had runs (backend/models/DeletedBatch.py). Batches deleted before this migration aren't known.
Also declared in the models, for databases created by the app.

Revision ID: d7f9b1c3e5a8
Revises: 1abff23c5f8d
Create Date: 2026-12-20 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd7f9b1c3e5a8'
down_revision = '1abff23c5f8d'
branch_labels = None
depends_on = None


def upgrade():
  # The app creates missing tables when it starts (Base.metadata.create_all)
  if sa.inspect(op.get_bind()).has_table('deleted_batches'):
    return
  # its foreign keys briefly lock ci_commits and users: we give up rather than wait behind long queries (and block
  # every write queued behind us). Run the migration again if it times out.
  op.execute("SET LOCAL lock_timeout = '5s'")
  op.create_table(
    'deleted_batches',
    sa.Column('id', sa.Integer(), primary_key=True),
    sa.Column('ci_commit_id', sa.Integer(), sa.ForeignKey('ci_commits.id', ondelete='CASCADE'), nullable=False),
    sa.Column('label', sa.String(), nullable=False),
    sa.Column('origin', sa.String()),
    sa.Column('user_name', sa.String()),
    sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL')),
    sa.Column('runs', sa.Integer(), nullable=False, server_default='0'),
    sa.Column('latest_output_datetime', sa.DateTime()),
    sa.Column('deleted_at', sa.DateTime(), nullable=False),
    sa.Column('deleted_by', sa.String()),
  )
  op.create_index('ix_deleted_batches_ci_commit_id', 'deleted_batches', ['ci_commit_id'])
  op.create_index('ix_deleted_batches_user_id', 'deleted_batches', ['user_id'])
  op.create_index('ix_deleted_batches_user_name', 'deleted_batches', ['user_name'])
  op.create_index('ix_deleted_batches_latest_output_datetime', 'deleted_batches', ['latest_output_datetime'])


def downgrade():
  op.drop_table('deleted_batches')
