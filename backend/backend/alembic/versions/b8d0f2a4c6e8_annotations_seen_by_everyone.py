"""Sets of annotations seen from every project, and edited by others when who made them says so

fact_sets.project_id becomes nullable (null: seen from every project), `others_can_edit` says whether others change the
set, and names are unique among the sets the same people see. Existing sets keep who sees them: those shared with a
project stay restricted to it, personal ones stay seen from their project. Who edits them: their creator, never more
people than before (the project's developers did: their creator can let everyone who sees a set edit it again).
See docs/design/annotations.md and backend/models/Fact.py.

Revision ID: b8d0f2a4c6e8
Revises: a6c8e0f2b4d6
Create Date: 2026-12-29 09:00:00.000000

"""
from alembic import op


# revision identifiers, used by Alembic.
revision = 'b8d0f2a4c6e8'
down_revision = 'a6c8e0f2b4d6'
branch_labels = None
depends_on = None

# online: fact_sets is always small, people make its rows by hand: its indexes and constraint take milliseconds

# backend/models/Fact.py FACT_SET_KIND_CHECK, and before
KIND_CHECK = """
  kind IN ('base', 'project', 'everyone', 'personal') AND (kind = 'personal') = (NOT shared)
  AND (kind = 'everyone') = (shared AND project_id IS NULL)
"""
OLD_KIND_CHECK = "kind IN ('base', 'project', 'personal') AND (kind = 'personal') = (NOT shared)"


def upgrade():
  # The app creates missing tables when it starts (Base.metadata.create_all): they may be there already, like this
  op.execute("ALTER TABLE fact_sets ALTER COLUMN project_id DROP NOT NULL")
  op.execute("ALTER TABLE fact_sets ADD COLUMN IF NOT EXISTS others_can_edit boolean NOT NULL DEFAULT false")
  op.execute("ALTER TABLE fact_sets DROP CONSTRAINT IF EXISTS ck_fact_sets_kind")
  op.execute(f"ALTER TABLE fact_sets ADD CONSTRAINT ck_fact_sets_kind CHECK ({KIND_CHECK})")
  op.execute("ALTER TABLE fact_sets DROP CONSTRAINT IF EXISTS uq_fact_sets_project_id_name")
  op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_fact_sets_everyone_name ON fact_sets (name) WHERE shared AND project_id IS NULL")
  op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_fact_sets_project_name ON fact_sets (project_id, name) WHERE shared AND project_id IS NOT NULL")
  # their project too: the ones made before could have the same name in several
  op.execute("CREATE UNIQUE INDEX IF NOT EXISTS uq_fact_sets_personal_name ON fact_sets (created_by, (coalesce(project_id, '')), name) WHERE NOT shared")


def downgrade():
  # Every set needs a project again: one whose inputs it's about, else any. Never seen by more people than now
  for index in ('everyone', 'project', 'personal'):
    op.execute(f"DROP INDEX IF EXISTS uq_fact_sets_{index}_name")
  op.execute("ALTER TABLE fact_sets DROP CONSTRAINT IF EXISTS ck_fact_sets_kind")
  op.execute("""
    UPDATE fact_sets fs SET kind = CASE WHEN shared THEN 'project' ELSE 'personal' END, project_id = coalesce(
      (SELECT ip.project_id FROM facts f JOIN input_projects ip ON ip.test_input_id = f.input_id
       WHERE f.set_id = fs.id GROUP BY ip.project_id ORDER BY count(*) DESC, ip.project_id LIMIT 1),
      (SELECT min(id) FROM projects))
    WHERE project_id IS NULL
  """)
  op.execute("DELETE FROM fact_sets WHERE project_id IS NULL")
  # names were unique in a project, whoever sees the set: the later ones get their id
  op.execute("""
    UPDATE fact_sets fs SET name = left(fs.name, 180) || '-' || fs.id
    WHERE EXISTS (SELECT 1 FROM fact_sets o WHERE o.project_id = fs.project_id AND o.name = fs.name AND o.id < fs.id)
  """)
  op.execute("ALTER TABLE fact_sets ADD CONSTRAINT uq_fact_sets_project_id_name UNIQUE (project_id, name)")
  op.execute(f"ALTER TABLE fact_sets ADD CONSTRAINT ck_fact_sets_kind CHECK ({OLD_KIND_CHECK})")
  op.execute("ALTER TABLE fact_sets DROP COLUMN others_can_edit")
  op.execute("ALTER TABLE fact_sets ALTER COLUMN project_id SET NOT NULL")
