"""What each user stores in each project (backend/storage_totals.py)

Quotas, that are checked when people upload files, and the storage pages summed 10 000s of rows of storage_usage. Creates the
table, triggers on storage_usage that keep it up to date, then adds what is stored already: a second or so for a million
rows. If it stops, run it again: it adds only what's missing.

Revision ID: d5f7b9c1e3a6
Revises: c4e6a8b0d2f5
Create Date: 2026-12-31 22:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd5f7b9c1e3a6'
down_revision = 'c4e6a8b0d2f5'
branch_labels = None
depends_on = None

# a copy of storage_totals.sync_sql(): migrations never change
SYNC_SQL = """
CREATE OR REPLACE FUNCTION storage_totals_sync() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    INSERT INTO storage_totals (project_id, user_name, runs, bytes, deleted_runs, deleted_bytes, deleted_unmeasured, server, bucket)
    SELECT c.* FROM (SELECT project_id, user_name, sum(runs) AS runs, sum(bytes) AS bytes, sum(deleted_runs) AS deleted_runs, sum(deleted_bytes) AS deleted_bytes, sum(deleted_unmeasured) AS deleted_unmeasured, sum(server) AS server, sum(bucket) AS bucket FROM (
      SELECT project_id, user_name, (u.nb_runs) AS runs, (u.bytes) AS bytes, (u.deleted_runs) AS deleted_runs, (u.deleted_bytes) AS deleted_bytes, (u.deleted_unmeasured) AS deleted_unmeasured, (greatest(u.bytes - u.bucket_bytes, 0) + u.deleted_bytes) AS server, (u.bucket_bytes + u.deleted_bucket_bytes) AS bucket FROM new_usage u
    ) r GROUP BY project_id, user_name) c WHERE c.runs <> 0 OR c.bytes <> 0 OR c.deleted_runs <> 0 OR c.deleted_bytes <> 0 OR c.deleted_unmeasured <> 0 OR c.server <> 0 OR c.bucket <> 0;
  ELSIF TG_OP = 'DELETE' THEN
    INSERT INTO storage_totals (project_id, user_name, runs, bytes, deleted_runs, deleted_bytes, deleted_unmeasured, server, bucket)
    SELECT c.* FROM (SELECT project_id, user_name, sum(runs) AS runs, sum(bytes) AS bytes, sum(deleted_runs) AS deleted_runs, sum(deleted_bytes) AS deleted_bytes, sum(deleted_unmeasured) AS deleted_unmeasured, sum(server) AS server, sum(bucket) AS bucket FROM (
      SELECT project_id, user_name, -(u.nb_runs) AS runs, -(u.bytes) AS bytes, -(u.deleted_runs) AS deleted_runs, -(u.deleted_bytes) AS deleted_bytes, -(u.deleted_unmeasured) AS deleted_unmeasured, -(greatest(u.bytes - u.bucket_bytes, 0) + u.deleted_bytes) AS server, -(u.bucket_bytes + u.deleted_bucket_bytes) AS bucket FROM old_usage u
    ) r GROUP BY project_id, user_name) c WHERE c.runs <> 0 OR c.bytes <> 0 OR c.deleted_runs <> 0 OR c.deleted_bytes <> 0 OR c.deleted_unmeasured <> 0 OR c.server <> 0 OR c.bucket <> 0;
  ELSE
    INSERT INTO storage_totals (project_id, user_name, runs, bytes, deleted_runs, deleted_bytes, deleted_unmeasured, server, bucket)
    SELECT c.* FROM (SELECT project_id, user_name, sum(runs) AS runs, sum(bytes) AS bytes, sum(deleted_runs) AS deleted_runs, sum(deleted_bytes) AS deleted_bytes, sum(deleted_unmeasured) AS deleted_unmeasured, sum(server) AS server, sum(bucket) AS bucket FROM (
      SELECT project_id, user_name, (u.nb_runs) AS runs, (u.bytes) AS bytes, (u.deleted_runs) AS deleted_runs, (u.deleted_bytes) AS deleted_bytes, (u.deleted_unmeasured) AS deleted_unmeasured, (greatest(u.bytes - u.bucket_bytes, 0) + u.deleted_bytes) AS server, (u.bucket_bytes + u.deleted_bucket_bytes) AS bucket FROM new_usage u
      UNION ALL SELECT project_id, user_name, -(u.nb_runs) AS runs, -(u.bytes) AS bytes, -(u.deleted_runs) AS deleted_runs, -(u.deleted_bytes) AS deleted_bytes, -(u.deleted_unmeasured) AS deleted_unmeasured, -(greatest(u.bytes - u.bucket_bytes, 0) + u.deleted_bytes) AS server, -(u.bucket_bytes + u.deleted_bucket_bytes) AS bucket FROM old_usage u
    ) r GROUP BY project_id, user_name) c WHERE c.runs <> 0 OR c.bytes <> 0 OR c.deleted_runs <> 0 OR c.deleted_bytes <> 0 OR c.deleted_unmeasured <> 0 OR c.server <> 0 OR c.bucket <> 0;
  END IF;
  RETURN NULL;
END $$;

CREATE OR REPLACE FUNCTION storage_totals_fill() RETURNS bigint LANGUAGE plpgsql AS $$
DECLARE
  added bigint;
BEGIN
  PERFORM pg_advisory_xact_lock(802519);
    INSERT INTO storage_totals (project_id, user_name, runs, bytes, deleted_runs, deleted_bytes, deleted_unmeasured, server, bucket)
    SELECT c.* FROM (SELECT project_id, user_name, sum(runs) AS runs, sum(bytes) AS bytes, sum(deleted_runs) AS deleted_runs, sum(deleted_bytes) AS deleted_bytes, sum(deleted_unmeasured) AS deleted_unmeasured, sum(server) AS server, sum(bucket) AS bucket FROM (
      SELECT project_id, user_name, (u.nb_runs) AS runs, (u.bytes) AS bytes, (u.deleted_runs) AS deleted_runs, (u.deleted_bytes) AS deleted_bytes, (u.deleted_unmeasured) AS deleted_unmeasured, (greatest(u.bytes - u.bucket_bytes, 0) + u.deleted_bytes) AS server, (u.bucket_bytes + u.deleted_bucket_bytes) AS bucket FROM storage_usage u
      UNION ALL SELECT project_id, user_name, -runs, -bytes, -deleted_runs, -deleted_bytes, -deleted_unmeasured, -server, -bucket FROM storage_totals
    ) r GROUP BY project_id, user_name) c WHERE c.runs <> 0 OR c.bytes <> 0 OR c.deleted_runs <> 0 OR c.deleted_bytes <> 0 OR c.deleted_unmeasured <> 0 OR c.server <> 0 OR c.bucket <> 0;
  GET DIAGNOSTICS added = ROW_COUNT;
  RETURN added;
END $$;

DROP TRIGGER IF EXISTS storage_totals_inserted ON storage_usage;
CREATE TRIGGER storage_totals_inserted AFTER INSERT ON storage_usage
  REFERENCING NEW TABLE AS new_usage FOR EACH STATEMENT EXECUTE FUNCTION storage_totals_sync();
DROP TRIGGER IF EXISTS storage_totals_updated ON storage_usage;
CREATE TRIGGER storage_totals_updated AFTER UPDATE ON storage_usage
  REFERENCING OLD TABLE AS old_usage NEW TABLE AS new_usage FOR EACH STATEMENT EXECUTE FUNCTION storage_totals_sync();
DROP TRIGGER IF EXISTS storage_totals_deleted ON storage_usage;
CREATE TRIGGER storage_totals_deleted AFTER DELETE ON storage_usage
  REFERENCING OLD TABLE AS old_usage FOR EACH STATEMENT EXECUTE FUNCTION storage_totals_sync();
"""


def upgrade():
  bind = op.get_bind()
  # The app creates missing tables when it starts (Base.metadata.create_all): it may be there already, not filled
  if not sa.inspect(bind).has_table('storage_totals'):
    op.create_table(
      'storage_totals',
      sa.Column('id', sa.BigInteger(), primary_key=True),
      sa.Column('project_id', sa.String(), nullable=False),
      sa.Column('user_name', sa.String(), nullable=False),
      *[sa.Column(name, sa.BigInteger(), nullable=False) for name in ('runs', 'bytes', 'deleted_runs', 'deleted_bytes', 'deleted_unmeasured', 'server', 'bucket')],
    )
    op.create_index('ix_storage_totals_project_users', 'storage_totals', ['project_id', 'user_name'])
    op.create_index('ix_storage_totals_user_name', 'storage_totals', ['user_name'])
  # CREATE TRIGGER waits for the transactions that write the usage: from its commit on, every change is counted
  bind.exec_driver_sql(SYNC_SQL)

  # Then what is stored already, in its own transaction: it compares the usage and the totals in the same snapshot
  with op.get_context().autocommit_block():
    bind = op.get_bind()
    bind.execute(sa.text("SELECT storage_totals_fill()"))
    bind.execute(sa.text("ANALYZE storage_totals"))


def downgrade():
  for name in ('inserted', 'updated', 'deleted'):
    op.execute(f"DROP TRIGGER IF EXISTS storage_totals_{name} ON storage_usage")
  op.execute("DROP FUNCTION IF EXISTS storage_totals_sync()")
  op.execute("DROP FUNCTION IF EXISTS storage_totals_fill()")
  op.execute("DROP TABLE IF EXISTS storage_totals")
