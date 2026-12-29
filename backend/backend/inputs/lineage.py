"""
Lineage of inputs (`input_edges`): an input made from another input, by a run. Design:
docs/design/export-to-collection.md; the plan: docs/data-plan.md ("Lineage").

QA-Board records the edge and nothing more: no graph view, no invalidation, no recomputation (the pipeline's job).
Written when exported files of runs are saved as a collection (api/export_files.py `save_as_collection`).
Nothing here commits: the API does. Callers check who reads what; `made_from` hides runs of projects the user can't read.
"""
import json
from typing import Callable, List, Optional, Sequence

# through the module: tests replace its execute()
from . import catalog
from .collections import iso, full_path


# On test_inputs `{alias}`: made from a run (GET /inputs?origin=runs, InputFilters' `origin`). Edges from exports
# count even once their run is deleted (output_id then null): Made from still shows the run, from what `producer` kept
def from_runs_sql(alias: str = 'ti') -> str:
  return (f"EXISTS (SELECT 1 FROM input_edges e WHERE e.child_input_id = {alias}.id "
          f"AND (e.output_id IS NOT NULL OR e.producer ? 'export'))")


ORIGINS = ('runs',)
# inputs listed with "used to make"
USED_TO_MAKE_LISTED = 5
MADE_FROM_LISTED = 20


def record_edges(edges: Sequence[dict], user_id: Optional[int], replace_exports: bool = False) -> int:
  """
  Writes edges [{child_input_id, parent_input_id, output_id, producer}], those not already there: the same child,
  parent, run, and file and region in the run (`producer`'s), whatever else `producer` says (e.g. which export).
  How many were written.
  `replace_exports`: the children are new files, written by an export: the edges an earlier export wrote for them
  (another run's file at the same path) are deleted.
  """
  if not edges:
    return 0
  now = catalog.utcnow()
  params = {
    "children": [e['child_input_id'] for e in edges],
    "parents": [e.get('parent_input_id') for e in edges],
    "outputs": [e.get('output_id') for e in edges],
    "producers": [json.dumps(e.get('producer') or {}, default=str) for e in edges],
    "user_id": user_id, "now": now,
  }
  if replace_exports:
    catalog.execute("""
      DELETE FROM input_edges e
      USING unnest(CAST(:children AS integer[]), CAST(:parents AS integer[]), CAST(:outputs AS integer[]), CAST(:producers AS text[]))
        AS t(child, parent, output, producer)
      WHERE e.child_input_id = t.child AND e.producer ? 'export'
        AND NOT (e.parent_input_id IS NOT DISTINCT FROM t.parent AND e.output_id IS NOT DISTINCT FROM t.output
                 AND e.producer->'file' IS NOT DISTINCT FROM CAST(t.producer AS jsonb)->'file'
                 AND e.producer->'region' IS NOT DISTINCT FROM CAST(t.producer AS jsonb)->'region')
    """, params)
  result = catalog.execute("""
    INSERT INTO input_edges (child_input_id, parent_input_id, output_id, producer, created_by, created_at)
    SELECT DISTINCT t.child, t.parent, t.output, CAST(t.producer AS jsonb), CAST(:user_id AS integer), CAST(:now AS timestamp)
    FROM unnest(CAST(:children AS integer[]), CAST(:parents AS integer[]), CAST(:outputs AS integer[]), CAST(:producers AS text[]))
      AS t(child, parent, output, producer)
    WHERE NOT EXISTS (
      SELECT 1 FROM input_edges e
      WHERE e.child_input_id = t.child AND e.parent_input_id IS NOT DISTINCT FROM t.parent
        AND e.output_id IS NOT DISTINCT FROM t.output
        AND e.producer->'file' IS NOT DISTINCT FROM CAST(t.producer AS jsonb)->'file'
        AND e.producer->'region' IS NOT DISTINCT FROM CAST(t.producer AS jsonb)->'region'
    )
  """, params)
  return result.rowcount or 0


def input_ref(row: dict, prefix: str) -> Optional[dict]:
  if row.get(f'{prefix}id') is None:
    return None
  database, path = row[f'{prefix}database'], row[f'{prefix}path']
  return {"id": row[f'{prefix}id'], "public_id": row.get(f'{prefix}public_id'), "database": database, "path": path,
          "full_path": full_path(database, path), "name": path.split('/')[-1]}


def made_from(input_id: int, can_read: Callable[[str], bool], parent_visible: Callable[[int], bool]) -> List[dict]:
  """
  What the input was made from, the latest first: [{input, run, producer, created_at}]. `can_read(project)`: whether
  the user reads a project; a run of a project they don't read is `{hidden: true}`, with neither its input nor what
  made it. `parent_visible(input id)`: for edges without a run, whether the user sees the source.
  """
  rows = catalog.rows_of(f"""
    SELECT e.id AS edge_id, e.producer, e.created_at, e.output_id,
           p.id AS p_id, p.public_id AS p_public_id, p.database AS p_database, p.path AS p_path,
           o.public_id AS o_public_id, b.label AS o_batch, c.hexsha AS o_commit, c.project_id AS o_project,
           coalesce(o.deleted, false) AS o_deleted
    FROM input_edges e
    LEFT JOIN test_inputs p ON p.id = e.parent_input_id
    LEFT JOIN outputs o ON o.id = e.output_id
    LEFT JOIN batches b ON b.id = o.batch_id
    LEFT JOIN ci_commits c ON c.id = b.ci_commit_id
    WHERE e.child_input_id = :id
    ORDER BY e.created_at DESC, e.id DESC
    LIMIT {MADE_FROM_LISTED}
  """, {"id": input_id})
  found = []
  for row in rows:
    producer = row['producer'] or {}
    # where the run was: its project now if it's still there, else what the edge recorded
    project = row['o_project'] or producer.get('project')
    if project and not can_read(project):
      found.append({"hidden": True, "created_at": iso(row['created_at'])})
      continue
    parent = input_ref(row, 'p_')
    if parent is not None and not project and not parent_visible(parent['id']):
      parent = None
    run = None
    if row['output_id'] is not None:
      run = {"id": row['output_id'], "public_id": row['o_public_id'], "project": row['o_project'], "commit": row['o_commit'],
             "batch": row['o_batch'], "deleted": bool(row['o_deleted'])}
    found.append({"input": parent, "run": run, "producer": producer, "created_at": iso(row['created_at'])})
  return found


def used_to_make(input_id: int, projects: Sequence[str], limit: int = USED_TO_MAKE_LISTED) -> dict:
  """{count, inputs}: the inputs made from it that the projects have (their Inputs page), the latest first"""
  params = {**catalog.projects_params(projects), "id": input_id, "limit": limit}
  rows = catalog.rows_of(f"""
    WITH s AS ({catalog.scope_sql(projects)}),
    children AS (
      SELECT DISTINCT ON (e.child_input_id) e.child_input_id, e.created_at FROM input_edges e
      WHERE e.parent_input_id = :id AND e.child_input_id IN (SELECT test_input_id FROM s)
      ORDER BY e.child_input_id, e.created_at DESC
    )
    SELECT ti.id AS c_id, ti.public_id AS c_public_id, ti.database AS c_database, ti.path AS c_path, count(*) OVER () AS total
    FROM children JOIN test_inputs ti ON ti.id = children.child_input_id
    ORDER BY children.created_at DESC, ti.id DESC
    LIMIT :limit
  """, params)
  count = int(rows[0]['total']) if rows else 0
  return {"count": count, "inputs": [input_ref(row, 'c_') for row in rows]}

