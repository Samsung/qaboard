"""
The server's projects in numbers, for admins (Admin > Projects, api/admin_projects.py): runs, the share of them people
or schedules deleted, what they take on disk, inputs, commits. To find what to clean, and which projects are alive.

Everything comes from tables kept up to date elsewhere, never from the runs themselves (millions of rows): the runs
from `storage_usage` (a few minutes late, backend/storage_usage.py), the inputs from `input_projects`
(backend/inputs/catalog.py). Deleted runs are those still in the database: hard deletes remove them, from the count too.
"""
from typing import Any, Dict, List

from sqlalchemy import text

from .database import db_session
from .inputs.catalog import HIDDEN
from backend.clock import iso


PROJECTS_SQL = f"""
  WITH runs AS (
    -- by batch then by project, and people apart: count(DISTINCT ...) would sort each project's rows, twice
    SELECT project_id, sum(runs)::bigint AS runs, sum(bytes)::bigint AS bytes, sum(deleted_runs)::bigint AS deleted_runs,
           sum(deleted_bytes)::bigint AS deleted_bytes, sum(deleted_unmeasured)::bigint AS deleted_unmeasured,
           count(*) AS batches, max(last_run_at) AS last_run_at, max(updated_at) AS updated_at
    FROM (
      SELECT project_id, batch_id, sum(nb_runs) AS runs, sum(bytes) AS bytes, sum(deleted_runs) AS deleted_runs,
             sum(deleted_bytes) AS deleted_bytes, sum(deleted_unmeasured) AS deleted_unmeasured,
             max(last_run_at) AS last_run_at, max(updated_at) AS updated_at
      FROM storage_usage GROUP BY project_id, batch_id
    ) of_batches GROUP BY project_id
  ), people AS (
    SELECT project_id, count(*) AS people FROM (
      SELECT project_id, user_name FROM storage_usage WHERE user_name <> '' GROUP BY project_id, user_name
    ) of_people GROUP BY project_id
  ), inputs AS (
    SELECT project_id, count(*) AS inputs, count(*) FILTER (WHERE {HIDDEN}) AS inputs_all_deleted
    FROM input_projects GROUP BY project_id
  ), commits AS (
    SELECT project_id, count(*) AS commits FROM ci_commits GROUP BY project_id
  )
  SELECT p.id AS project_id, p.created_at, p.archived_at,
         coalesce(r.runs, 0) AS runs, coalesce(r.deleted_runs, 0) AS deleted_runs,
         coalesce(r.bytes, 0) AS bytes, coalesce(r.deleted_bytes, 0) AS deleted_bytes,
         coalesce(r.deleted_unmeasured, 0) AS deleted_unmeasured, coalesce(r.batches, 0) AS batches,
         coalesce(u.people, 0) AS people, coalesce(i.inputs, 0) AS inputs,
         coalesce(i.inputs_all_deleted, 0) AS inputs_all_deleted, coalesce(c.commits, 0) AS commits, r.last_run_at,
         (SELECT max(updated_at) FROM runs) AS updated_at
  FROM projects p
  LEFT JOIN runs r ON r.project_id = p.id
  LEFT JOIN people u ON u.project_id = p.id
  LEFT JOIN inputs i ON i.project_id = p.id
  LEFT JOIN commits c ON c.project_id = p.id
  ORDER BY coalesce(r.runs, 0) + coalesce(r.deleted_runs, 0) DESC, p.id
"""
DATES = ('created_at', 'archived_at', 'last_run_at')
COLUMNS = ('project_id', 'runs', 'deleted_runs', 'deleted_percent', 'bytes', 'deleted_bytes', 'deleted_unmeasured', 'batches',
           'commits', 'inputs', 'inputs_all_deleted', 'people', 'last_run_at', 'created_at', 'archived_at')


def percent(part: int, total: int):
  """None when there's nothing to compare: 0% would say that nothing was deleted"""
  return round(100 * part / total, 1) if total else None


def overview() -> dict:
  projects: List[Dict[str, Any]] = []
  # the same on each row; runs are always in a project
  updated_at = None
  for row in db_session.execute(text(PROJECTS_SQL)).mappings():
    updated_at = row['updated_at']
    projects.append({
      **{key: iso(value) if key in DATES else value for key, value in row.items() if key != 'updated_at'},
      "deleted_percent": percent(row['deleted_runs'], row['runs'] + row['deleted_runs']),
    })
  totals = {key: sum(project[key] for project in projects) for key in ('runs', 'deleted_runs', 'bytes', 'deleted_bytes', 'deleted_unmeasured', 'batches', 'commits')}
  totals["deleted_percent"] = percent(totals['deleted_runs'], totals['runs'] + totals['deleted_runs'])
  # projects share inputs: not the sum of theirs
  totals["inputs"] = db_session.execute(text("SELECT count(DISTINCT test_input_id) FROM input_projects")).scalar()
  return {"projects": projects, "totals": totals, "updated_at": iso(updated_at)}
