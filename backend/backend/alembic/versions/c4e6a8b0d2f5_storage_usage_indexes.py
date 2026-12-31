"""Indexes of storage_usage that have what pages and quotas sum

Storage usage, its leaderboard, the quotas' meters and the admission of uploads add up 10 000s of rows for a big project
or a user of many projects. They were read all over the table: now from an index alone. Each replaces the index that
started with the same column. And one for when the numbers were updated, that every page shows.
Also declared in the models, for databases created by the app.

Revision ID: c4e6a8b0d2f5
Revises: a9c1e3f5b7d8
Create Date: 2026-12-31 18:30:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'c4e6a8b0d2f5'
down_revision = 'a9c1e3f5b7d8'
branch_labels = None
depends_on = None


table = 'storage_usage'
quota_bytes = ['bytes', 'bucket_bytes', 'deleted_bytes', 'deleted_bucket_bytes']
# name: (columns, options)
added = {
  'ix_storage_usage_user_projects': (['user_name', 'project_id', 'ci_commit_id'], {"postgresql_include": ['nb_runs', *quota_bytes]}),
  'ix_storage_usage_project_users': (['project_id', 'user_name'], {"postgresql_include": quota_bytes}),
  'ix_storage_usage_commit_batches': (['ci_commit_id', 'batch_id'], {"postgresql_include": ['project_id', 'nb_runs']}),
  'ix_storage_usage_updated_at': (['updated_at'], {}),
}
replaced = {
  'ix_storage_usage_user_bytes': ['user_name', sa.text('bytes DESC')],
  'ix_storage_usage_project_bytes': ['project_id', sa.text('bytes DESC')],
  'ix_storage_usage_ci_commit_id': ['ci_commit_id'],
}


def create(name, columns, **options):
  # If it fails, CONCURRENTLY leaves an INVALID index that IF NOT EXISTS would keep: we drop it and build it again
  is_invalid = op.get_bind().execute(sa.text(
    "SELECT 1 FROM pg_index JOIN pg_class ON pg_class.oid = pg_index.indexrelid WHERE pg_class.relname = :name AND NOT pg_index.indisvalid"
  ), {"name": name}).first()
  if is_invalid:
    op.drop_index(name, table_name=table, postgresql_concurrently=True, if_exists=True)
  op.create_index(name, table, columns, postgresql_concurrently=True, if_not_exists=True, **options)


def upgrade():
  with op.get_context().autocommit_block():
    for name, (columns, options) in added.items():
      create(name, columns, **options)
    for name in replaced:
      op.drop_index(name, table_name=table, postgresql_concurrently=True, if_exists=True)


def downgrade():
  with op.get_context().autocommit_block():
    for name, columns in replaced.items():
      create(name, columns)
    for name in added:
      op.drop_index(name, table_name=table, postgresql_concurrently=True, if_exists=True)
