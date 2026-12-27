"""Apps that identify themselves by a URL (Client ID Metadata Documents, backend/oauth_client_metadata.py): Claude,
ChatGPT, VS Code... connect without an admin registering them. They are rows of oauth_clients too, of kind
"metadata_document", without a secret (public clients, with PKCE), with when their document was last fetched.
Also declared in the models, for databases created by the app. Older versions of QA-Board refuse those apps at the
token endpoint (no secret): users connect them again after an upgrade.

Revision ID: e9b1d3f5a7c9
Revises: d7f9b1c3e5a8
Create Date: 2026-12-21 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'e9b1d3f5a7c9'
down_revision = 'd7f9b1c3e5a8'
branch_labels = None
depends_on = None


def has_column(table, column):
  return any(c['name'] == column for c in sa.inspect(op.get_bind()).get_columns(table))


def upgrade():
  # a small table: we give up rather than wait behind long queries
  op.execute("SET LOCAL lock_timeout = '5s'")
  if not has_column('oauth_clients', 'kind'):
    op.add_column('oauth_clients', sa.Column('kind', sa.String(), nullable=False, server_default='registered'))
  if not has_column('oauth_clients', 'metadata_fetched_at'):
    op.add_column('oauth_clients', sa.Column('metadata_fetched_at', sa.DateTime(), nullable=True))
  op.alter_column('oauth_clients', 'secret_hash', existing_type=sa.String(64), nullable=True)


def downgrade():
  # the apps without a secret can't be kept: older versions require one
  op.execute("DELETE FROM oauth_clients WHERE secret_hash IS NULL")
  op.alter_column('oauth_clients', 'secret_hash', existing_type=sa.String(64), nullable=False)
  op.drop_column('oauth_clients', 'metadata_fetched_at')
  op.drop_column('oauth_clients', 'kind')
