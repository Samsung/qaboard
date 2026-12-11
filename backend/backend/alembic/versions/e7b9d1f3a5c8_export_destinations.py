"""Exports people get later (backend/export_jobs.py): a destination (folder for the rows there, archive, bucket,
agent), a state while they're made, the request the job plans again, why they failed, when they expire, their job.
Also declared in the models, for databases created by the app.

Revision ID: e7b9d1f3a5c8
Revises: 204d9e088ffa
Create Date: 2026-12-10 12:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = 'e7b9d1f3a5c8'
down_revision = '204d9e088ffa'
branch_labels = None
depends_on = None


COLUMNS = (
  ('destination', sa.String(), dict(nullable=False, server_default='folder')),
  ('state', sa.String(), dict(nullable=True)),
  ('request', postgresql.JSONB(), dict(nullable=True)),
  ('message', sa.Text(), dict(nullable=True)),
  ('expires_at', sa.DateTime(), dict(nullable=True)),
  ('job_id', sa.BigInteger(), dict(nullable=True)),
)


def upgrade():
  inspector = sa.inspect(op.get_bind())
  columns = {c['name'] for c in inspector.get_columns('exports')}
  for name, type_, options in COLUMNS:
    if name not in columns:
      op.add_column('exports', sa.Column(name, type_, **options))
  if 'ix_exports_expires_at' not in {i['name'] for i in inspector.get_indexes('exports')}:
    op.create_index('ix_exports_expires_at', 'exports', ['expires_at'], postgresql_where=sa.text('expires_at IS NOT NULL AND deleted_at IS NULL'))


def downgrade():
  op.drop_index('ix_exports_expires_at', table_name='exports')
  for name, _, _ in reversed(COLUMNS):
    op.drop_column('exports', name)
