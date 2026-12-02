"""Folders of inputs the server doesn't see (not mounted in its container), to hide their inputs from the Inputs page.

A folder, not a mark per input: one thumbnail or "Check files" that finds /home/alice unmounted hides every input
under it, and once it is mounted again one check shows them all (backend/input_files.py). Small: a row per folder.

Revision ID: a7c3e5f9b1d4
Revises: 7c2e9a4b6d10
Create Date: 2026-12-02 10:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'a7c3e5f9b1d4'
down_revision = '7c2e9a4b6d10'
branch_labels = None
depends_on = None


def upgrade():
  op.create_table(
    'unreachable_folders',
    sa.Column('folder', sa.Text(), primary_key=True),
    sa.Column('since', sa.DateTime(), nullable=False),
    sa.Column('checked_at', sa.DateTime(), nullable=False),
  )


def downgrade():
  op.drop_table('unreachable_folders')
