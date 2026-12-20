"""Storage quotas: limits, requests for more, what running runs sent, and usage in projects' own buckets

Revision ID: 7c2e9a4b6d10
Revises: 5d0d16d08c54
Create Date: 2026-12-01 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '7c2e9a4b6d10'
down_revision = '5d0d16d08c54'
branch_labels = None
depends_on = None


def has_table(table):
  return sa.inspect(op.get_bind()).has_table(table)


def has_column(table, column):
  return any(c['name'] == column for c in sa.inspect(op.get_bind()).get_columns(table))


def upgrade():
  if not has_table('storage_quotas'):
    op.create_table(
      'storage_quotas',
      sa.Column('id', sa.Integer(), primary_key=True),
      sa.Column('subject', sa.String(), nullable=False),
      sa.Column('scope', sa.String(), nullable=False, server_default=''),
      sa.Column('user_name', sa.String(), nullable=False, server_default=''),
      sa.Column('place', sa.String(), nullable=False, server_default='server'),
      sa.Column('limit_bytes', sa.BigInteger(), nullable=True),
      sa.Column('note', sa.Text(), nullable=False, server_default=''),
      sa.Column('updated_by', sa.String(), nullable=True),
      sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.text('now()')),
      sa.UniqueConstraint('subject', 'scope', 'user_name', 'place', name='uq_storage_quotas_subject'),
    )
  if not has_table('storage_admissions'):
    op.create_table(
      'storage_admissions',
      sa.Column('output_id', sa.Integer(), sa.ForeignKey('outputs.id', ondelete='CASCADE'), primary_key=True),
      sa.Column('project_id', sa.String(), nullable=False),
      sa.Column('user_name', sa.String(), nullable=False, server_default=''),
      sa.Column('server_bytes', sa.BigInteger(), nullable=False, server_default='0'),
      sa.Column('bucket_bytes', sa.BigInteger(), nullable=False, server_default='0'),
      sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.text('now()')),
    )
    op.create_index('ix_storage_admissions_project', 'storage_admissions', ['project_id'])
    op.create_index('ix_storage_admissions_user', 'storage_admissions', ['user_name'])
  if not has_table('quota_requests'):
    op.create_table(
      'quota_requests',
      sa.Column('id', sa.Integer(), primary_key=True),
      sa.Column('user_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='CASCADE'), nullable=False),
      sa.Column('subject', sa.String(), nullable=False),
      sa.Column('scope', sa.String(), nullable=False, server_default=''),
      sa.Column('user_name', sa.String(), nullable=False, server_default=''),
      sa.Column('place', sa.String(), nullable=False, server_default='server'),
      sa.Column('requested_bytes', sa.BigInteger(), nullable=False),
      sa.Column('message', sa.Text(), nullable=False, server_default=''),
      sa.Column('status', sa.String(), nullable=False, server_default='pending'),
      sa.Column('granted_bytes', sa.BigInteger(), nullable=True),
      sa.Column('answer', sa.Text(), nullable=False, server_default=''),
      sa.Column('decided_by_id', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
      sa.Column('decided_at', sa.DateTime(), nullable=True),
      sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.text('now()')),
    )
    op.create_index('ix_quota_requests_user_id', 'quota_requests', ['user_id'])
    op.create_index('ix_quota_requests_status', 'quota_requests', ['status'])
  # storage_usage is small next to outputs (a row per batch and user): a default rewrites it quickly. The next
  # refresh (minutes) or rebuild (nightly) fills the columns.
  op.execute("SET LOCAL lock_timeout = '10s'")
  for column in ('bucket_bytes', 'deleted_bucket_bytes'):
    if not has_column('storage_usage', column):
      op.add_column('storage_usage', sa.Column(column, sa.BigInteger(), nullable=False, server_default='0'))


def downgrade():
  op.drop_column('storage_usage', 'deleted_bucket_bytes')
  op.drop_column('storage_usage', 'bucket_bytes')
  op.drop_table('quota_requests')
  op.drop_table('storage_admissions')
  op.drop_table('storage_quotas')
