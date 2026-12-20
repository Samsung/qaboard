"""Storage quotas: which ones are nearly full or full and were emailed about (quota_alerts), to email once per level.

A row per quota at a level (backend/quota_alerts.py): small.

Revision ID: e8a0c2d4f6b9
Revises: d6f8b0c2e4a7
Create Date: 2026-12-03 16:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e8a0c2d4f6b9'
down_revision = 'd6f8b0c2e4a7'
branch_labels = None
depends_on = None


def has_table(table):
  return sa.inspect(op.get_bind()).has_table(table)


def upgrade():
  # the app creates the tables its models have (Base.metadata.create_all), maybe before this ran
  if has_table('quota_alerts'):
    return
  op.create_table(
    'quota_alerts',
    sa.Column('subject', sa.String(), primary_key=True),
    sa.Column('subject_id', sa.String(), primary_key=True),
    sa.Column('place', sa.String(), primary_key=True),
    sa.Column('level', sa.String(), nullable=False),
    sa.Column('sent_at', sa.DateTime(), nullable=False),
  )


def downgrade():
  op.execute("DROP TABLE IF EXISTS quota_alerts")
