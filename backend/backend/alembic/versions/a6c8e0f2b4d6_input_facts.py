"""Facts about inputs, in sets, with their history (boxes first); the size of inputs' images

New tables, empty: no backfill, their indexes built with them. test_inputs gets two nullable columns without a default
(no rewrite): the size of the input's image as shown (EXIF orientation applied), recorded when the server decodes it
for a thumbnail or reads its header (backend/thumbnails.py image_size), so that boxes drawn on a preview are saved in
the input's own pixels. See docs/rfcs/input-facts.md, docs/design/annotations.md and backend/models/Fact.py.

Revision ID: a6c8e0f2b4d6
Revises: e7b3d9f1a5c2
Create Date: 2026-12-10 09:00:00.000000

"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic.
revision = 'a6c8e0f2b4d6'
down_revision = 'e7b3d9f1a5c2'
branch_labels = None
depends_on = None

NOW = sa.text("(now() at time zone 'utc')")
# backend/models/Fact.py FACT_SET_KIND_CHECK
KIND_CHECK = "kind IN ('base', 'project', 'personal') AND (kind = 'personal') = (NOT shared)"


def has_table(table):
  return sa.inspect(op.get_bind()).has_table(table)


def columns_of(table):
  return {c['name'] for c in sa.inspect(op.get_bind()).get_columns(table)}


def upgrade():
  # The app creates missing tables when it starts (Base.metadata.create_all): they may be there already, empty
  if not has_table('fact_sets'):
    op.create_table(
      'fact_sets',
      sa.Column('id', sa.Integer(), primary_key=True),
      # what URLs and answers use instead of `id` (backend/public_ids.py): new rows always have one
      sa.Column('public_id', sa.String(32), nullable=True),
      sa.Column('project_id', sa.String(), sa.ForeignKey('projects.id', ondelete='CASCADE'), nullable=False),
      sa.Column('name', sa.String(), nullable=False),
      # personal until shared, then project (base: step 2)
      sa.Column('kind', sa.String(), nullable=False, server_default='personal'),
      sa.Column('shared', sa.Boolean(), nullable=False, server_default=sa.false()),
      sa.Column('description', sa.Text(), nullable=False, server_default=''),
      sa.Column('created_by', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
      sa.Column('created_at', sa.DateTime(), nullable=False, server_default=NOW),
      sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=NOW),
      sa.Column('archived_at', sa.DateTime(), nullable=True),
      sa.UniqueConstraint('project_id', 'name', name='uq_fact_sets_project_id_name'),
      sa.CheckConstraint(KIND_CHECK, name='ck_fact_sets_kind'),
    )

  if not has_table('facts'):
    op.create_table(
      'facts',
      sa.Column('id', sa.BigInteger(), primary_key=True),
      sa.Column('public_id', sa.String(32), nullable=True),
      sa.Column('set_id', sa.Integer(), sa.ForeignKey('fact_sets.id', ondelete='CASCADE'), nullable=False),
      sa.Column('input_id', sa.Integer(), sa.ForeignKey('test_inputs.id', ondelete='CASCADE'), nullable=False),
      # null: the whole input; else {x, y, w, h, image_width, image_height} in the input's pixels
      sa.Column('region', postgresql.JSONB(), nullable=True),
      sa.Column('key', sa.Text(), nullable=False, server_default=''),
      sa.Column('value', postgresql.JSONB(), nullable=True),
      sa.Column('method', sa.String(), nullable=False, server_default='manual'),
      sa.Column('output_id', sa.Integer(), sa.ForeignKey('outputs.id', ondelete='SET NULL'), nullable=True),
      sa.Column('created_by', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
      sa.Column('created_at', sa.DateTime(), nullable=False, server_default=NOW),
      sa.Column('updated_by', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
      sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=NOW),
      sa.Column('deleted_at', sa.DateTime(), nullable=True),
      sa.Column('version', sa.Integer(), nullable=False, server_default='1'),
    )
  # online: indexes of the tables created above, empty and not used yet
  for table in ('fact_sets', 'facts'):
    op.create_index(f'ix_{table}_public_id', table, ['public_id'], unique=True, if_not_exists=True)
  # an input's facts: the viewer, and the Inputs page's filters and counts (EXISTS per input)
  op.create_index('ix_facts_live_input_id', 'facts', ['input_id'], postgresql_where=sa.text('deleted_at IS NULL'), if_not_exists=True)
  op.create_index('ix_facts_set_id_input_id', 'facts', ['set_id', 'input_id'], if_not_exists=True)
  # a set's labels (autocomplete)
  op.create_index('ix_facts_set_id_key', 'facts', ['set_id', 'key'], if_not_exists=True)
  # deleting runs checks the foreign key: few facts have a run
  op.create_index('ix_facts_output_id', 'facts', ['output_id'], postgresql_where=sa.text('output_id IS NOT NULL'), if_not_exists=True)

  if not has_table('fact_changes'):
    op.create_table(
      'fact_changes',
      sa.Column('id', sa.BigInteger(), primary_key=True),
      sa.Column('fact_id', sa.BigInteger(), sa.ForeignKey('facts.id', ondelete='CASCADE'), nullable=False),
      sa.Column('version', sa.Integer(), nullable=False),
      sa.Column('action', sa.String(), nullable=False),
      sa.Column('changed_by', sa.Integer(), sa.ForeignKey('users.id', ondelete='SET NULL'), nullable=True),
      sa.Column('changed_at', sa.DateTime(), nullable=False, server_default=NOW),
      sa.Column('before', postgresql.JSONB(), nullable=True),
      sa.Column('after', postgresql.JSONB(), nullable=False),
    )
  op.create_index('ix_fact_changes_fact_id_version', 'fact_changes', ['fact_id', 'version'], if_not_exists=True)

  # the input's image size as shown (EXIF applied), when known: no default, nothing to rewrite
  for column in ('image_width', 'image_height'):
    if column not in columns_of('test_inputs'):
      op.add_column('test_inputs', sa.Column(column, sa.Integer(), nullable=True))


def downgrade():
  op.drop_column('test_inputs', 'image_height')
  op.drop_column('test_inputs', 'image_width')
  op.drop_table('fact_changes')
  op.drop_table('facts')
  op.drop_table('fact_sets')
