"""Storage quotas count what the server let runs store

storage_received keeps, per ended run, the bytes it was allowed to send (or what the server measured after deleting
some of its files). Runs count for at least that much, whatever size they say (backend/quotas.py settle,
backend/storage_usage.py AGGREGATE).

A new table, nothing to fill: runs that ended before keep counting with the size they said. The next storage usage
refresh moves what ended runs were allowed to send from storage_admissions.

Revision ID: f1b3d5e7a9c2
Revises: e8a0c2d4f6b8
Create Date: 2026-12-07 12:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'f1b3d5e7a9c2'
down_revision = 'e8a0c2d4f6b8'
branch_labels = None
depends_on = None


def upgrade():
  # the server creates its tables when it starts (Base.metadata.create_all): it may be there already
  if sa.inspect(op.get_bind()).has_table('storage_received'):
    return
  op.create_table(
    'storage_received',
    sa.Column('output_id', sa.Integer(), sa.ForeignKey('outputs.id', ondelete='CASCADE'), primary_key=True),
    sa.Column('server_bytes', sa.BigInteger(), nullable=False, server_default='0'),
    sa.Column('bucket_bytes', sa.BigInteger(), nullable=False, server_default='0'),
    sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.text('now()')),
  )


def downgrade():
  op.drop_table('storage_received')
