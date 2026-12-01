"""Buckets projects bring, and where a run's big files are (outputs.storage_url)

Revision ID: b8d0f2a4c6e9
Revises: e2f4a6c8b0d1
Create Date: 2026-11-30 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = 'b8d0f2a4c6e9'
down_revision = 'e2f4a6c8b0d1'
branch_labels = None
depends_on = None


def has_table(table):
  return sa.inspect(op.get_bind()).has_table(table)


def has_column(table, column):
  return any(c['name'] == column for c in sa.inspect(op.get_bind()).get_columns(table))


def upgrade():
  if not has_table('buckets'):
    op.create_table(
      'buckets',
      sa.Column('id', sa.Integer(), primary_key=True),
      sa.Column('scope', sa.String(), nullable=False),
      sa.Column('url', sa.String(), nullable=False),
      sa.Column('options', postgresql.JSONB(), nullable=False, server_default='{}'),
      sa.Column('secret_encrypted', sa.String(), nullable=True),
      sa.Column('enabled', sa.Boolean(), nullable=False, server_default='true'),
      sa.Column('status', postgresql.JSONB(), nullable=False, server_default='{}'),
      sa.Column('created_by', sa.String(), nullable=True),
      sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text('now()')),
      sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.text('now()')),
      sa.UniqueConstraint('scope', 'url', name='uq_buckets_scope_url'),
    )
    op.create_index('ix_buckets_scope', 'buckets', ['scope'])
  # no index: runs are found by their folder (output_dir_override), then say where their big files are
  if not has_column('outputs', 'storage_url'):
    # nullable without a default: PostgreSQL only changes its catalog. It still needs a short exclusive lock on a
    # big table: we give up after a few seconds rather than wait behind long queries (and block every query queued
    # behind us). If it times out, run the migration again.
    op.execute("SET LOCAL lock_timeout = '10s'")
    op.add_column('outputs', sa.Column('storage_url', sa.String(), nullable=True))


def downgrade():
  op.drop_column('outputs', 'storage_url')
  op.drop_index('ix_buckets_scope', table_name='buckets')
  op.drop_table('buckets')
