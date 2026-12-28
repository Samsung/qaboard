"""How long results are kept moves from qaboard.yaml (storage.garbage) to the projects' settings

Copies what each project's qaboard.yaml says to its `retention` settings (backend/retention.py), so that no project falls
back to the server's default, 1 month. Subprojects' configurations include the repository's: when they say the same as
their parent, they inherit from it. Those that said nothing under a parent that did keep what applied to them, the
server's default, unless inheriting keeps their results at least as long.
The cleanups skipped the projects whose value they couldn't read: they keep their results forever.

The default was a parameter of each cleanup schedule: the longest becomes the `retention.default` setting. The schedules
keep theirs: the server that runs during the upgrade reads it, and the new one uses the longest of the two.

Revision ID: 928ba1f0b313
Revises: d1f3b5c7e9a0
Create Date: 2026-12-24 09:00:00.000000

"""
import json
import logging

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision = '928ba1f0b313'
down_revision = 'd1f3b5c7e9a0'
branch_labels = None
depends_on = None

logger = logging.getLogger('alembic.runtime.migration')


def parent_of(project_id, known):
  """The section of the closest parent that has one"""
  parts = project_id.split('/')
  for n in range(len(parts) - 1, 0, -1):
    if section := known.get('/'.join(parts[:n])):
      return section
  return None


def upgrade():
  from backend.retention import FOREVER, UNSET, RetentionError, clean_duration, from_yaml, longest
  connection = op.get_bind()

  # the default for the projects that say nothing
  schedules = connection.execute(sa.text("SELECT params::jsonb->>'default_older_than' FROM job_schedules WHERE kind = 'garbage_collect' AND enabled")).scalars()
  defaults = []
  for value in schedules:
    try:
      defaults.append(clean_duration(value or '1month', 'default_older_than'))
    except RetentionError as e:
      logger.warning("%s", e)
  default = longest(*defaults) if defaults else '1month'
  if default != '1month':
    connection.execute(sa.text("INSERT INTO settings (key, value, updated_at) VALUES ('retention.default', CAST(:value AS jsonb), now()) ON CONFLICT (key) DO NOTHING"),
                       {"value": json.dumps({"value": default})})

  projects = connection.execute(sa.text("SELECT id, data::jsonb#>'{qatools_config,storage}' FROM projects ORDER BY id")).all()
  known = {}
  for project_id, storage in sorted(projects, key=lambda row: row[0].count('/')):
    try:
      section = from_yaml({"storage": storage})
    except RetentionError as e:
      logger.warning("%s: %s. Its results are kept forever, as until now, unless its owners choose otherwise in its Admin pages.", project_id, e)
      section = {**UNSET, "results": FOREVER}
    parent = parent_of(project_id, known)
    if section is None:
      # it said nothing: the default applied
      if parent is None:
        continue
      as_long = longest(parent['results'] or default, default) == (parent['results'] or default)
      if as_long and parent['artifacts'] == FOREVER and not parent['reference_branch']:
        continue
      section = dict(UNSET)
    known[project_id] = section
    inherits = section == parent
    connection.execute(sa.text("""
      INSERT INTO project_settings (project_id, data, updated, updated_at) VALUES (:project_id, CAST(:data AS jsonb), CAST(:updated AS jsonb), now())
      ON CONFLICT (project_id) DO UPDATE SET data = project_settings.data || EXCLUDED.data, updated = project_settings.updated || EXCLUDED.updated
      WHERE NOT project_settings.updated ? 'retention'
    """), {
      "project_id": project_id,
      "data": json.dumps({} if inherits else {"retention": section}),
      # who chose: nobody here, the settings come from the file
      "updated": json.dumps({"retention": {"at": None, "by": None, "from": "qaboard.yaml"}}),
    })


def downgrade():
  op.execute("UPDATE project_settings SET data = data - 'retention' - 'retention_override', updated = updated - 'retention' - 'retention_override'")
  op.execute("DELETE FROM settings WHERE key IN ('retention.default', 'retention.max')")
