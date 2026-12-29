"""Colors of sets of annotations, and descriptions of annotations

fact_sets gets a nullable `color`. What annotations say in `value` is called `description`, it was `note`: renamed in
facts and in their history. See docs/design/annotations.md and backend/models/Fact.py.

Revision ID: d2f4b6c8e0a3
Revises: b8d0f2a4c6e8
Create Date: 2026-12-30 09:00:00.000000

"""
from alembic import op


# revision identifiers, used by Alembic.
revision = 'd2f4b6c8e0a3'
down_revision = 'b8d0f2a4c6e8'
branch_labels = None
depends_on = None

# online: fact_sets, facts and fact_changes only have what people annotated since the feature came, and only the rows
# with a note change


def rename(old, new):
  op.execute(f"UPDATE facts SET value = value - '{old}' || jsonb_build_object('{new}', value -> '{old}') WHERE value ? '{old}'")
  for side in ('before', 'after'):
    op.execute(f"""
      UPDATE fact_changes SET {side} = jsonb_set({side}, '{{value}}', ({side} -> 'value') - '{old}' || jsonb_build_object('{new}', {side} -> 'value' -> '{old}'))
      WHERE {side} -> 'value' ? '{old}'
    """)


def upgrade():
  op.execute("ALTER TABLE fact_sets ADD COLUMN IF NOT EXISTS color varchar")
  rename('note', 'description')


def downgrade():
  rename('description', 'note')
  # a key the API of before refuses to save
  op.execute("UPDATE facts SET value = nullif(value - 'color', '{}'::jsonb) WHERE value ? 'color'")
  op.execute("ALTER TABLE fact_sets DROP COLUMN color")
