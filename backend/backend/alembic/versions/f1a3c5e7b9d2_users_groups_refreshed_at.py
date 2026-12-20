"""users: + groups_refreshed_at, groups_refresh_attempted_at
When the directory (LDAP) or the IdPs were last read for a user's groups, and when we last tried: users refused
access, or who ask, get theirs read again, at most every few minutes (backend/access/refresh.py).
Nullable, no backfill: unknown until the next sign-in or daily sync. Older versions ignore the columns.

Revision ID: f1a3c5e7b9d2
Revises: e2f4a6c8b0d1
Create Date: 2026-11-30 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'f1a3c5e7b9d2'
down_revision = 'e2f4a6c8b0d1'
branch_labels = None
depends_on = None


COLUMNS = ('groups_refreshed_at', 'groups_refresh_attempted_at')


def has_column(table, column):
  return any(c['name'] == column for c in sa.inspect(op.get_bind()).get_columns(table))


def upgrade():
  for name in COLUMNS:
    if not has_column('users', name):
      op.add_column('users', sa.Column(name, sa.DateTime(), nullable=True))


def downgrade():
  for name in COLUMNS:
    if has_column('users', name):
      op.drop_column('users', name)
