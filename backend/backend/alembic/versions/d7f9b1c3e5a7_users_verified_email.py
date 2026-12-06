"""Local sign-ups confirm their email: users.verified_email, users.email_verification_sent_at

The new status `unverified` needs no change: users.status is a string. Existing accounts keep their status, and no
confirmed email: their emails stay untrusted, as before (backend/sign_in/email_verification.py).

Revision ID: d7f9b1c3e5a7
Revises: c5e7a9b1d3f4
Create Date: 2026-12-06 12:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd7f9b1c3e5a7'
down_revision = 'c5e7a9b1d3f4'
branch_labels = None
depends_on = None


def has_column(table, column):
  inspector = sa.inspect(op.get_bind())
  return inspector.has_table(table) and any(c['name'] == column for c in inspector.get_columns(table))


def upgrade():
  # databases created from the models already have them
  if not has_column('users', 'verified_email'):
    op.add_column('users', sa.Column('verified_email', sa.String(), nullable=True))
  if not has_column('users', 'email_verification_sent_at'):
    op.add_column('users', sa.Column('email_verification_sent_at', sa.DateTime(), nullable=True))


def downgrade():
  # older versions don't know `unverified`: they would let those accounts sign in
  op.execute("UPDATE users SET status = 'disabled' WHERE status = 'unverified'")
  if has_column('users', 'email_verification_sent_at'):
    op.drop_column('users', 'email_verification_sent_at')
  if has_column('users', 'verified_email'):
    op.drop_column('users', 'verified_email')
