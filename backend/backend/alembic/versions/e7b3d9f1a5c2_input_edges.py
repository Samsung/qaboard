"""Lineage of inputs: input_edges, an input made from another input by a run (docs/design/export-to-collection.md).
Written when exported files of runs are saved as a collection. A new, empty table: no lock on existing ones but the
foreign keys' (brief).

Revision ID: e7b3d9f1a5c2
Revises: a9c1e3f5b7d2
Create Date: 2026-12-10 10:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


# revision identifiers, used by Alembic.
revision = 'e7b3d9f1a5c2'
down_revision = 'a9c1e3f5b7d2'
branch_labels = None
depends_on = None


def upgrade():
  # databases created by this version's app have the table already (Base.metadata.create_all), then are stamped
  if sa.inspect(op.get_bind()).has_table('input_edges'):
    return
  op.create_table(
    'input_edges',
    sa.Column('id', sa.Integer(), primary_key=True),
    sa.Column('child_input_id', sa.Integer(), sa.ForeignKey('test_inputs.id', ondelete='CASCADE'), nullable=False),
    sa.Column('parent_input_id', sa.Integer(), sa.ForeignKey('test_inputs.id', ondelete='SET NULL'), nullable=True),
    sa.Column('output_id', sa.Integer(), sa.ForeignKey('outputs.id', ondelete='SET NULL'), nullable=True),
    sa.Column('producer', JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")),
    sa.Column('created_by', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
    sa.Column('created_at', sa.DateTime(), nullable=False),
  )
  op.create_index('ix_input_edges_child_input_id', 'input_edges', ['child_input_id'])
  op.create_index('ix_input_edges_parent_input_id', 'input_edges', ['parent_input_id'])
  op.create_index('ix_input_edges_output_id', 'input_edges', ['output_id'], postgresql_where=sa.text('output_id IS NOT NULL'))


def downgrade():
  op.drop_table('input_edges')
