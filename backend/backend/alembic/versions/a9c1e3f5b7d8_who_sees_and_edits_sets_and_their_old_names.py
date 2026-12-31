"""Sets of annotations say who sees them (`visibility`) and who edits them (`editors`), and keep the names they had

- annotation_sets.kind is now `visibility`, and others_can_edit is `editors`: `creator` or `everyone`, so that there can be others later.
- annotation_set_names: the names a set has and had. Batches name sets: the name of before still leads to it, and nobody else takes it.
- The migration before this one, on servers whose namespaces don't share their inputs, only knew whose a set is from the files of shared
  folders (ns/<namespace>): not from the files of repositories (repo/<namespace>/...). And a name it changed could be too long to be edited.

Revision ID: a9c1e3f5b7d8
Revises: f6b8d0e2a4c7
Create Date: 2027-01-02 10:00:00.000000

"""
# online: annotation_sets has a row per set that people made, at most thousands: its rows and its columns take milliseconds. Until
# they're replaced, the servers of the previous version can't read sets: annotations aren't in a release yet
from alembic import op
import sqlalchemy as sa


revision = 'a9c1e3f5b7d8'
down_revision = 'f6b8d0e2a4c7'
branch_labels = None
depends_on = None

MAX_NAME = 200
# as in models/Annotation.py
VISIBILITY = """visibility IN ('project', 'everyone', 'personal') AND (visibility = 'personal') = (NOT shared) AND (visibility = 'everyone') = (shared AND project_id IS NULL)"""
KIND = VISIBILITY.replace('visibility', 'kind')


def columns() -> set:
  return {row[0] for row in op.get_bind().execute(sa.text(
    "SELECT attname::text FROM pg_attribute WHERE attrelid = 'annotation_sets'::regclass AND attnum > 0 AND NOT attisdropped"))}


def upgrade():
  bind = op.get_bind()
  # new databases get the tables from the models: they can have all this already
  if 'kind' in columns():
    op.execute("ALTER TABLE annotation_sets DROP CONSTRAINT IF EXISTS ck_annotation_sets_kind")
    op.execute("ALTER TABLE annotation_sets RENAME COLUMN kind TO visibility")
    op.execute(f"ALTER TABLE annotation_sets ADD CONSTRAINT ck_annotation_sets_visibility CHECK ({VISIBILITY})")
  op.execute("ALTER TABLE annotation_sets ADD COLUMN IF NOT EXISTS editors varchar NOT NULL DEFAULT 'creator'")
  if 'others_can_edit' in columns():
    op.execute("UPDATE annotation_sets SET editors = 'everyone' WHERE others_can_edit AND shared")
    op.execute("ALTER TABLE annotation_sets DROP COLUMN others_can_edit")
    op.execute("ALTER TABLE annotation_sets ADD CONSTRAINT ck_annotation_sets_editors CHECK (editors IN ('creator', 'everyone') AND (shared OR editors = 'creator'))")

  sets = {row.id: (row.scope, row.name) for row in bind.execute(sa.text("SELECT id, scope, name FROM annotation_sets")).fetchall()}
  taken = set(sets.values())
  of_namespace = dict(tuple(row) for row in bind.execute(sa.text("""
    SELECT a.set_id, min('ns/' || split_part(ti.scope, '/', 2)) FROM annotations a JOIN test_inputs ti ON ti.id = a.input_id JOIN annotation_sets aset ON aset.id = a.set_id
    WHERE aset.scope = '' AND (ti.scope LIKE 'ns/%' OR ti.scope LIKE 'repo/%')
    GROUP BY a.set_id HAVING count(DISTINCT split_part(ti.scope, '/', 2)) = 1
  """)).fetchall())
  for set_id, (scope, name) in sets.items():
    new_scope = of_namespace.get(set_id, scope)
    if new_scope == scope and len(name) <= MAX_NAME:
      continue
    taken.discard((scope, name))
    new_name = next(candidate for n in range(1, len(sets) + 2)
                    if (new_scope, candidate := name[:MAX_NAME] if n == 1 else f"{name[:MAX_NAME - 1 - len(str(n))]}-{n}") not in taken)
    taken.add((new_scope, new_name))
    bind.execute(sa.text("UPDATE annotation_sets SET scope = :scope, name = :name WHERE id = :id"), {"scope": new_scope, "name": new_name, "id": set_id})

  # the app may have made it, empty, before the tables it points to were replaced (e4a6c8d0f2b5): without its constraint then
  if sa.inspect(bind).has_table('annotation_set_names') and not bind.execute(sa.text("SELECT EXISTS (SELECT 1 FROM annotation_set_names)")).scalar():
    op.execute("DROP TABLE annotation_set_names")
  op.execute("""
    CREATE TABLE IF NOT EXISTS annotation_set_names (
      id serial PRIMARY KEY,
      set_id integer NOT NULL REFERENCES annotation_sets (id) ON DELETE CASCADE,
      scope varchar NOT NULL DEFAULT '',
      name varchar NOT NULL,
      since timestamp NOT NULL,
      until timestamp
    )
  """)
  # the table is new: nobody reads it
  op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_annotation_set_names_scope_name ON annotation_set_names (scope, name) WHERE until IS NULL")
  op.execute("CREATE INDEX IF NOT EXISTS ix_annotation_set_names_set_id ON annotation_set_names (set_id)")
  op.execute("""
    INSERT INTO annotation_set_names (set_id, scope, name, since)
    SELECT id, scope, name, created_at FROM annotation_sets aset WHERE NOT EXISTS (SELECT 1 FROM annotation_set_names n WHERE n.set_id = aset.id)
  """)


def downgrade():
  op.execute("DROP TABLE annotation_set_names")
  op.execute("ALTER TABLE annotation_sets DROP CONSTRAINT ck_annotation_sets_editors, DROP CONSTRAINT ck_annotation_sets_visibility")
  op.execute("ALTER TABLE annotation_sets ADD COLUMN others_can_edit boolean NOT NULL DEFAULT false")
  op.execute("UPDATE annotation_sets SET others_can_edit = true WHERE editors = 'everyone'")
  op.execute("ALTER TABLE annotation_sets DROP COLUMN editors")
  op.execute("ALTER TABLE annotation_sets RENAME COLUMN visibility TO kind")
  op.execute(f"ALTER TABLE annotation_sets ADD CONSTRAINT ck_annotation_sets_kind CHECK ({KIND})")
