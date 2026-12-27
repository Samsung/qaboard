"""Inputs: who owns their file, for the Inputs page's sort by owner

`file_owner`: the account's name, '' when the server couldn't tell, null until the `input_dates` job looked
(jobs/input_dates.py): it fills it for existing inputs. A nullable column without a default: PostgreSQL adds it without
rewriting the table.

Revision ID: a9c1e3f5b7d2
Revises: 928ba1f0b313
Create Date: 2026-12-27 10:00:00.000000
"""
from alembic import op


# revision identifiers, used by Alembic.
revision = 'a9c1e3f5b7d2'
down_revision = '928ba1f0b313'
branch_labels = None
depends_on = None


def upgrade():
  op.execute("ALTER TABLE test_inputs ADD COLUMN IF NOT EXISTS file_owner text")


def downgrade():
  op.execute("ALTER TABLE test_inputs DROP COLUMN IF EXISTS file_owner")
