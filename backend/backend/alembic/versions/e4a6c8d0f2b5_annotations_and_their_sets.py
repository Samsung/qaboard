"""Annotations and their sets have their own names, and a column for each thing they say

fact_sets, facts and fact_changes are now annotation_sets, annotations and annotation_changes. An annotation's `key` (its main label) and
`value` ({labels, description, color, attributes}) become the columns labels, description, color and attributes, in the history too.
Collections keep the annotation a region came from in its `annotation` ({id, labels...}), not in `fact`.
See docs/design/annotations.md and backend/models/Annotation.py.

It renames tables: the previous version of the server gets errors on annotations, and on the Inputs page, until it's replaced.

Revision ID: e4a6c8d0f2b5
Revises: d2f4b6c8e0a3
Create Date: 2026-12-31 09:00:00.000000

"""
from alembic import op
import sqlalchemy as sa


revision = 'e4a6c8d0f2b5'
down_revision = 'd2f4b6c8e0a3'
branch_labels = None
depends_on = None

TABLES = {'fact_sets': 'annotation_sets', 'facts': 'annotations', 'fact_changes': 'annotation_changes'}

KIND = """
  kind IN ({kinds}'project', 'everyone', 'personal') AND (kind = 'personal') = (NOT shared)
  AND (kind = 'everyone') = (shared AND project_id IS NULL)
"""


def has_table(table):
  return sa.inspect(op.get_bind()).has_table(table)


def has_rows(table):
  return op.get_bind().execute(sa.text(f"SELECT EXISTS (SELECT 1 FROM {table})")).scalar()


def rename_tables(names):
  """With their indexes, constraints and sequences, named after them: databases are the same however they were made"""
  for old, new in names.items():
    op.execute(f"ALTER TABLE {old} RENAME TO {new}")
  renamed = lambda name: name.replace('fact_set', 'annotation_set').replace('fact', 'annotation') if 'facts' in names else name.replace('annotation', 'fact')  # noqa: E731
  tables = ', '.join(f"'{new}'::regclass" for new in names.values())
  bind = op.get_bind()
  for table, name in bind.execute(sa.text(f"SELECT conrelid::regclass::text, conname FROM pg_constraint WHERE conrelid IN ({tables})")).fetchall():
    if renamed(name) != name:
      op.execute(f"ALTER TABLE {table} RENAME CONSTRAINT {name} TO {renamed(name)}")
  # the constraints' own indexes were renamed with them
  for (name,) in bind.execute(sa.text(f"SELECT indexrelid::regclass::text FROM pg_index WHERE indrelid IN ({tables})")).fetchall():
    if renamed(name) != name:
      op.execute(f"ALTER INDEX {name} RENAME TO {renamed(name)}")
  for (name,) in bind.execute(sa.text(f"SELECT DISTINCT objid::regclass::text FROM pg_depend d JOIN pg_class c ON c.oid = d.objid AND c.relkind = 'S' WHERE d.refobjid IN ({tables})")).fetchall():
    if renamed(name) != name:
      op.execute(f"ALTER SEQUENCE {name} RENAME TO {renamed(name)}")


def upgrade():
  if all(has_table(new) for new in TABLES.values()):
    # The app creates missing tables when it starts (Base.metadata.create_all): they may be there already
    if not has_table('fact_sets'):
      return
    empty = 'fact' if not has_rows('fact_sets') else 'annotation' if not has_rows('annotation_sets') else None
    if empty is None:
      raise RuntimeError("Both fact_sets and annotation_sets have rows: which are people's annotations? Empty the tables that aren't, and upgrade again.")
    # in this order: each points to the one before
    for old, new in reversed(TABLES.items()):
      # CASCADE: the app also made annotation_set_names (a9c1e3f5b7d8), that points to annotation_sets: only its constraint goes
      op.execute(f"DROP TABLE {old if empty == 'fact' else new} CASCADE")
    if empty == 'fact':
      return
  rename_tables(TABLES)
  op.execute("ALTER TABLE annotation_changes RENAME COLUMN fact_id TO annotation_id")

  op.execute("""ALTER TABLE annotations ADD COLUMN labels text[] NOT NULL DEFAULT '{}', ADD COLUMN description text NOT NULL DEFAULT '',
                ADD COLUMN color varchar, ADD COLUMN attributes jsonb""")
  op.execute("""
    UPDATE annotations SET description = coalesce(value ->> 'description', ''), color = value ->> 'color', attributes = nullif(value -> 'attributes', 'null'),
      labels = array_remove(array_prepend(key, ARRAY(SELECT jsonb_array_elements_text(CASE WHEN jsonb_typeof(value -> 'labels') = 'array' THEN value -> 'labels' ELSE '[]' END))), '')
    WHERE key <> '' OR value IS NOT NULL
  """)
  # its index on (set_id, key) too: labels are counted over a whole set
  op.execute("ALTER TABLE annotations DROP COLUMN key, DROP COLUMN value")
  for side in ('before', 'after'):
    op.execute(f"""
      UPDATE annotation_changes SET {side} = {side} - 'key' - 'value' || jsonb_build_object(
        'labels', (CASE WHEN coalesce({side} ->> 'key', '') = '' THEN '[]' ELSE jsonb_build_array({side} -> 'key') END)
                  || (CASE WHEN jsonb_typeof({side} -> 'value' -> 'labels') = 'array' THEN {side} -> 'value' -> 'labels' ELSE '[]' END),
        'description', coalesce({side} -> 'value' ->> 'description', ''), 'color', {side} -> 'value' -> 'color', 'attributes', {side} -> 'value' -> 'attributes')
      WHERE {side} IS NOT NULL
    """)

  # there's no `base` set: the metadata of inputs stays theirs
  op.execute("ALTER TABLE annotation_sets DROP CONSTRAINT IF EXISTS ck_annotation_sets_kind")
  op.execute(f"ALTER TABLE annotation_sets ADD CONSTRAINT ck_annotation_sets_kind CHECK ({KIND.format(kinds='')}) NOT VALID")
  op.execute("ALTER TABLE annotation_sets VALIDATE CONSTRAINT ck_annotation_sets_kind")

  op.execute("""
    UPDATE collection_members SET region = region - 'fact' || jsonb_build_object('annotation', jsonb_build_object('id', region -> 'fact') || coalesce(region -> 'annotation', '{}'))
    WHERE region ? 'fact'
  """)


def downgrade():
  op.execute("""
    UPDATE collection_members SET region = (CASE WHEN region -> 'annotation' ? 'labels' THEN region #- '{annotation,id}' ELSE region - 'annotation' END)
      || jsonb_build_object('fact', region -> 'annotation' -> 'id')
    WHERE region -> 'annotation' ? 'id'
  """)
  op.execute("ALTER TABLE annotation_sets DROP CONSTRAINT ck_annotation_sets_kind")
  op.execute(f"""ALTER TABLE annotation_sets ADD CONSTRAINT ck_annotation_sets_kind CHECK ({KIND.format(kinds="'base', ")})""")
  said = lambda labels, description, color, attributes: f"""nullif(jsonb_strip_nulls(jsonb_build_object(
    'labels', nullif({labels}, '[]'), 'description', nullif({description}, ''), 'color', {color}, 'attributes', {attributes})), '{{}}')"""  # noqa: E731
  for side in ('before', 'after'):
    value = said(f"({side} -> 'labels') - 0", f"{side} ->> 'description'", f"{side} ->> 'color'", f"nullif({side} -> 'attributes', 'null')")
    op.execute(f"""
      UPDATE annotation_changes SET {side} = {side} - 'labels' - 'description' - 'color' - 'attributes'
        || jsonb_build_object('key', coalesce({side} -> 'labels' ->> 0, ''), 'value', {value})
      WHERE {side} IS NOT NULL
    """)
  op.execute("ALTER TABLE annotations ADD COLUMN key text NOT NULL DEFAULT '', ADD COLUMN value jsonb")
  op.execute(f"UPDATE annotations SET key = coalesce(labels[1], ''), value = {said('to_jsonb(labels[2:])', 'description', 'color', 'attributes')}")
  op.execute("ALTER TABLE annotations DROP COLUMN labels, DROP COLUMN description, DROP COLUMN color, DROP COLUMN attributes")
  op.execute("CREATE INDEX ix_annotations_set_id_key ON annotations (set_id, key)")
  op.execute("ALTER TABLE annotation_changes RENAME COLUMN annotation_id TO fact_id")
  rename_tables({new: old for old, new in TABLES.items()})
