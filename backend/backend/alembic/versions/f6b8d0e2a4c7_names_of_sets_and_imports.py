"""Names of sets of annotations are unique whoever sees them, and annotations remember what they were imported from

- annotation_sets.scope: whose names they are, like inputs' (backend/inputs/scopes.py). Names are unique in it: before, only among the sets
  that the same people saw, and changing who sees a set could be refused because of its name. Sets that had the same name: the one most people
  see keeps it, the others get "-2", "-3"...
- annotations.external_id, imported_version: see backend/inputs/annotation_imports.py.

Revision ID: f6b8d0e2a4c7
Revises: e4a6c8d0f2b5
Create Date: 2026-12-31 15:00:00.000000

"""
# online: annotation_sets has a row per set that people made, at most thousands: its index and its rows take milliseconds
from alembic import op
import sqlalchemy as sa


revision = 'f6b8d0e2a4c7'
down_revision = 'e4a6c8d0f2b5'
branch_labels = None
depends_on = None

OLD_INDEXES = {
  'uq_annotation_sets_everyone_name': "(name) WHERE shared AND project_id IS NULL",
  'uq_annotation_sets_project_name': "(project_id, name) WHERE shared AND project_id IS NOT NULL",
  'uq_annotation_sets_personal_name': "(created_by, coalesce(project_id, ''), name) WHERE NOT shared",
}


def upgrade():
  bind = op.get_bind()
  op.execute("ALTER TABLE annotation_sets ADD COLUMN IF NOT EXISTS scope varchar NOT NULL DEFAULT ''")
  # Servers whose namespaces don't share their inputs: a set is the namespace's whose inputs it's about. Those about several
  # namespaces' inputs, or none, stay seen from everywhere they were
  op.execute("""
    UPDATE annotation_sets aset SET scope = 'ns/' || split_part(project_id, '/', 1)
    WHERE scope = '' AND project_id IS NOT NULL AND EXISTS (SELECT 1 FROM test_inputs WHERE scope LIKE 'ns/%')
  """)
  op.execute("""
    UPDATE annotation_sets aset SET scope = found.scope
    FROM (SELECT a.set_id, min(ti.scope) AS scope FROM annotations a JOIN test_inputs ti ON ti.id = a.input_id WHERE ti.scope LIKE 'ns/%'
          GROUP BY a.set_id HAVING count(DISTINCT ti.scope) = 1) found
    WHERE aset.scope = '' AND found.set_id = aset.id
  """)
  taken = {tuple(row) for row in bind.execute(sa.text("SELECT scope, name FROM annotation_sets")).fetchall()}
  same_name = bind.execute(sa.text("""
    SELECT id, scope, name FROM (
      SELECT id, scope, name, row_number() OVER (PARTITION BY scope, name ORDER BY archived_at IS NOT NULL, NOT shared, project_id IS NOT NULL, id) AS rank FROM annotation_sets
    ) ranked WHERE rank > 1 ORDER BY id
  """)).fetchall()
  for set_id, scope, name in same_name:
    new_name = next(candidate for n in range(2, len(taken) + 3) if (scope, candidate := f"{name}-{n}") not in taken)
    taken.add((scope, new_name))
    bind.execute(sa.text("UPDATE annotation_sets SET name = :name WHERE id = :id"), {"name": new_name, "id": set_id})
  for name in OLD_INDEXES:
    op.execute(f"DROP INDEX IF EXISTS {name}")
  op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_annotation_sets_scope_name ON annotation_sets (scope, name)")

  op.execute("ALTER TABLE annotations ADD COLUMN IF NOT EXISTS external_id varchar, ADD COLUMN IF NOT EXISTS imported_version integer")
  with op.get_context().autocommit_block():
    # one that was interrupted is there, and invalid
    op.execute("DROP INDEX CONCURRENTLY IF EXISTS uq_annotations_external_id")
    op.execute("CREATE UNIQUE INDEX CONCURRENTLY uq_annotations_external_id ON annotations (set_id, input_id, external_id) WHERE external_id IS NOT NULL")


def downgrade():
  op.execute("DROP INDEX IF EXISTS uq_annotations_external_id")
  op.execute("ALTER TABLE annotations DROP COLUMN external_id, DROP COLUMN imported_version")
  op.execute("DROP INDEX uq_annotation_sets_scope_name")
  # sets of two namespaces can have the same name
  op.execute("UPDATE annotation_sets SET name = name || '-' || id WHERE scope <> ''")
  op.execute("ALTER TABLE annotation_sets DROP COLUMN scope")
  for name, columns in OLD_INDEXES.items():
    op.execute(f"CREATE UNIQUE INDEX {name} ON annotation_sets {columns}")
