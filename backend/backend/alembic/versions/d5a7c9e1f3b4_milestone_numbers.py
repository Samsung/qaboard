"""Milestones get a number in their project: links and `#12` references name them /<project>/milestone/12, like
issues, rather than by a random public id or a global integer id (docs/design/public-ids.md, "Milestone numbers").

Existing milestones take their integer id as number: their links (/<project>/milestone/<id>-<slug>) and `#<id>`
references keep pointing to them. Ids are unique, so are these numbers in a project. Each project counts the numbers
it gave, `projects.last_milestone_number`, filled here with its highest: the new server numbers the next ones from it
(backend/milestone_numbers.py next_number), so that a deleted milestone's number is never given again, and the unique
index refuses duplicates. Nullable columns without a default: no table rewrite. Milestones an older server saves
during a rolling deploy, or after a rollback, have no number until the next milestone saved in their project.

Revision ID: d5a7c9e1f3b4
Revises: c8e2a4f6b1d3
Create Date: 2026-12-05 12:00:00.000000
"""
from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = 'd5a7c9e1f3b4'
down_revision = 'c8e2a4f6b1d3'
branch_labels = None
depends_on = None

INDEX = 'ix_milestones_project_number'
BATCH = 5000


def has_column(table, column):
  return any(c['name'] == column for c in sa.inspect(op.get_bind()).get_columns(table))


def is_invalid(index):
  return op.get_bind().execute(sa.text(
    "SELECT 1 FROM pg_index JOIN pg_class ON pg_class.oid = pg_index.indexrelid WHERE pg_class.relname = :name AND NOT pg_index.indisvalid"
  ), {"name": index}).first() is not None


def upgrade():
  # the app may have created it already (Base.metadata.create_all, on new databases)
  if not has_column('milestones', 'number'):
    op.add_column('milestones', sa.Column('number', sa.Integer(), nullable=True))
  if not has_column('projects', 'last_milestone_number'):
    op.add_column('projects', sa.Column('last_milestone_number', sa.Integer(), nullable=True))
  with op.get_context().autocommit_block():
    # their id, in small transactions. Never a number a milestone of the project already has: if the new server
    # numbered some while this runs, the rest get theirs when the next milestone is saved in their project.
    last = op.get_bind().execute(sa.text("SELECT coalesce(max(id), 0) FROM milestones")).scalar()
    for start in range(0, last, BATCH):
      op.get_bind().execute(sa.text("""
        UPDATE milestones SET number = id
        WHERE id > :start AND id <= :end AND number IS NULL
          AND NOT EXISTS (SELECT 1 FROM milestones other WHERE other.project_id = milestones.project_id AND other.number = milestones.id)
      """), {"start": start, "end": start + BATCH})
    # each project's counter: its highest number. Never lower: the new server may have numbered milestones already
    op.get_bind().execute(sa.text("""
      UPDATE projects SET last_milestone_number = greatest(coalesce(projects.last_milestone_number, 0), numbered.top)
      FROM (SELECT project_id, max(number) AS top FROM milestones WHERE number IS NOT NULL GROUP BY project_id) numbered
      WHERE projects.id = numbered.project_id
    """))
    # a failed CONCURRENTLY build leaves an INVALID index that IF NOT EXISTS would keep: drop it and build it again
    if is_invalid(INDEX):
      op.drop_index(INDEX, table_name='milestones', postgresql_concurrently=True, if_exists=True)
    op.create_index(INDEX, 'milestones', ['project_id', 'number'], unique=True, postgresql_concurrently=True, if_not_exists=True)


def downgrade():
  with op.get_context().autocommit_block():
    op.drop_index(INDEX, table_name='milestones', postgresql_concurrently=True, if_exists=True)
  op.drop_column('projects', 'last_milestone_number')
  op.drop_column('milestones', 'number')
