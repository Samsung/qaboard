"""users.unlinked_sign_in: the sign-in methods a user unlinked (backend/sign_in/identities.py)

They were kept in users.data, that LDAP and SAML sign-ins replace with the directory's attributes: for LDAP accounts
it is a list ([[dn, {attribute: [values]}]]), that can't hold them, and the next sign-in forgot them.
Moves those already there. Also declared in the models, for databases created by the app.

Revision ID: a7c9e1b3d5f8
Revises: f1a3c5e7b9d2
Create Date: 2026-11-30 10:00:00.000000
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = 'a7c9e1b3d5f8'
down_revision = 'f1a3c5e7b9d2'
branch_labels = None
depends_on = None


def has_column(table, column):
  return any(c['name'] == column for c in sa.inspect(op.get_bind()).get_columns(table))


def upgrade():
  if not has_column('users', 'unlinked_sign_in'):
    op.add_column('users', sa.Column('unlinked_sign_in', postgresql.JSONB(), nullable=False, server_default='[]'))
  op.execute("""
    UPDATE users SET unlinked_sign_in = data->'unlinked_sign_in', data = data - 'unlinked_sign_in'
    WHERE jsonb_typeof(data) = 'object' AND jsonb_typeof(data->'unlinked_sign_in') = 'array'
  """)


def downgrade():
  op.execute("""
    UPDATE users SET data = data || jsonb_build_object('unlinked_sign_in', unlinked_sign_in)
    WHERE jsonb_typeof(data) = 'object' AND unlinked_sign_in <> '[]'::jsonb
  """)
  op.drop_column('users', 'unlinked_sign_in')
