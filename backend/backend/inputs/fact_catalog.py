"""
The SQL of facts about inputs, in sets (docs/rfcs/input-facts.md). The rules are in backend/inputs/facts.py, the API
in api/input_facts.py, the tables in models/Fact.py. The Inputs page's filters by facts are in backend/inputs/catalog.py
(InputFilters), with the other filters.

Functions take the projects in scope (a project and its ancestors, for sets) and the user: the callers check who can
read what. Every change of a fact writes its row of fact_changes in the same transaction. Nothing here commits: the
API does.
"""
import json
import datetime
from typing import Any, Dict, List, Optional, Sequence

from . import catalog
from .facts import SNAPSHOT, kind_of
from ..public_ids import new_public_id
from ..search import escape_like


def utcnow() -> datetime.datetime:
  return catalog.utcnow()


# Sets

# Personal sets are seen by their creator only
VISIBLE = "(fs.shared OR fs.created_by = :user_id)"

SET_COLUMNS = """
  fs.id, fs.public_id, fs.project_id, fs.name, fs.kind, fs.shared, fs.description, fs.created_at, fs.updated_at,
  fs.archived_at, u.id AS created_by_id, u.public_id AS created_by_public_id, u.user_name AS created_by_user_name,
  u.full_name AS created_by_full_name
"""
SET_FROM = """
  FROM fact_sets fs
  LEFT JOIN users u ON u.id = fs.created_by
"""


def sets_of(projects: Sequence[str], user_id: Optional[int] = None, archived: bool = False) -> List[dict]:
  """
  The sets of the projects (a project and its ancestors) the user sees, by name. Without their counts: counting every
  fact of every set for each list scanned the table (an input's counts are counts_on_input's).
  """
  return catalog.rows_of(f"""
    SELECT {SET_COLUMNS} {SET_FROM}
    WHERE fs.project_id = ANY(:projects) AND {VISIBLE} {'' if archived else 'AND fs.archived_at IS NULL'}
    ORDER BY fs.name, fs.project_id
  """, {"projects": list(projects), "user_id": user_id})


def set_by_id(set_id: int, for_update: bool = False) -> Optional[dict]:
  if for_update:
    catalog.execute("SELECT id FROM fact_sets WHERE id = :id FOR UPDATE", {"id": set_id})
  return catalog.one_of(f"SELECT {SET_COLUMNS} {SET_FROM} WHERE fs.id = :id", {"id": set_id})


def set_name_taken(project_id: str, name: str, except_id: Optional[int] = None) -> Optional[int]:
  row = catalog.one_of("SELECT id FROM fact_sets WHERE project_id = :project AND name = :name AND id IS DISTINCT FROM :except_id",
                       {"project": project_id, "name": name, "except_id": except_id})
  return row['id'] if row else None


def create_set(project_id: str, name: str, description: str, shared: bool, user_id: Optional[int],
               now: Optional[datetime.datetime] = None) -> int:
  now = now or utcnow()
  row = catalog.inserted("""
    INSERT INTO fact_sets (public_id, project_id, name, kind, shared, description, created_by, created_at, updated_at)
    VALUES (:public_id, :project, :name, :kind, :shared, :description, CAST(:user_id AS integer), :now, :now) RETURNING id
  """, {"public_id": new_public_id(), "project": project_id, "name": name, "kind": kind_of(bool(shared)), "shared": bool(shared),
        "description": description, "user_id": user_id, "now": now})
  return row['id']


def update_set(set_id: int, fields: dict, now: Optional[datetime.datetime] = None):
  """`fields`: name, description, shared (its kind follows), archived (True/False)"""
  sets: List[str] = []
  params: Dict[str, Any] = {"id": set_id, "now": now or utcnow()}
  for column in ('name', 'description', 'shared'):
    if column in fields:
      sets.append(f"{column} = :{column}")
      params[column] = fields[column]
  if 'shared' in fields:
    sets.append("kind = :kind")
    params['kind'] = kind_of(bool(fields['shared']))
  if 'archived' in fields:
    sets.append("archived_at = CASE WHEN :archived THEN coalesce(archived_at, :now) ELSE NULL END")
    params['archived'] = bool(fields['archived'])
  if not sets:
    return
  catalog.execute(f"UPDATE fact_sets SET {', '.join(sets)}, updated_at = :now WHERE id = :id", params)


def visible_sets_exist(projects: Sequence[str], user_id: Optional[int] = None) -> bool:
  """Whether the user sees any set from the project (archived ones too): the viewers ask for nothing without one"""
  row = catalog.one_of(f"SELECT EXISTS (SELECT 1 FROM fact_sets fs WHERE fs.project_id = ANY(:projects) AND {VISIBLE}) AS found",
                       {"projects": list(projects), "user_id": user_id})
  return bool((row or {}).get('found'))


# Facts

FACT_COLUMNS = """
  f.id, f.public_id, f.set_id, fs.public_id AS set_public_id, f.input_id, ti.public_id AS input_public_id,
  f.region, f.key, f.value, f.method, f.output_id, o.public_id AS output_public_id, f.created_at, f.updated_at,
  f.deleted_at, f.version,
  cu.id AS created_by_id, cu.public_id AS created_by_public_id, cu.user_name AS created_by_user_name, cu.full_name AS created_by_full_name,
  uu.id AS updated_by_id, uu.public_id AS updated_by_public_id, uu.user_name AS updated_by_user_name, uu.full_name AS updated_by_full_name
"""
FACT_FROM = """
  FROM facts f
  JOIN fact_sets fs ON fs.id = f.set_id
  JOIN test_inputs ti ON ti.id = f.input_id
  LEFT JOIN outputs o ON o.id = f.output_id
  LEFT JOIN users cu ON cu.id = f.created_by
  LEFT JOIN users uu ON uu.id = f.updated_by
"""


def facts_of_input(input_id: int, set_ids: Sequence[int]) -> List[dict]:
  """The facts of the input in the sets, not deleted, by set then as they were made"""
  if not set_ids:
    return []
  return catalog.rows_of(f"""
    SELECT {FACT_COLUMNS} {FACT_FROM}
    WHERE f.input_id = :input_id AND f.deleted_at IS NULL AND f.set_id = ANY(CAST(:set_ids AS integer[]))
    ORDER BY f.set_id, f.id
  """, {"input_id": input_id, "set_ids": list(set_ids)})


def counts_on_input(input_id: int, set_ids: Sequence[int]) -> Dict[int, int]:
  """{set id: how many facts of the input it has}"""
  if not set_ids:
    return {}
  rows = catalog.rows_of("""
    SELECT f.set_id, count(*) AS count FROM facts f
    WHERE f.input_id = :input_id AND f.deleted_at IS NULL AND f.set_id = ANY(CAST(:set_ids AS integer[]))
    GROUP BY f.set_id
  """, {"input_id": input_id, "set_ids": list(set_ids)})
  return {row['set_id']: int(row['count']) for row in rows}


def fact_counts(input_ids: Sequence[int], set_ids: Sequence[int]) -> Dict[int, int]:
  """{input id: how many facts it has in the sets}: for a page of inputs, in one query"""
  if not input_ids or not set_ids:
    return {}
  rows = catalog.rows_of("""
    SELECT f.input_id, count(*) AS count FROM facts f
    WHERE f.input_id = ANY(CAST(:input_ids AS integer[])) AND f.deleted_at IS NULL AND f.set_id = ANY(CAST(:set_ids AS integer[]))
    GROUP BY f.input_id
  """, {"input_ids": list(input_ids), "set_ids": list(set_ids)})
  return {row['input_id']: int(row['count']) for row in rows}


def count_live(set_id: int, input_id: int) -> int:
  row = catalog.one_of("""
    SELECT count(*) AS count FROM facts WHERE set_id = :set_id AND input_id = :input_id AND deleted_at IS NULL
  """, {"set_id": set_id, "input_id": input_id})
  return int((row or {}).get('count') or 0)


def fact_by_id(fact_id: int, for_update: bool = False) -> Optional[dict]:
  if for_update:
    # locks the fact: one change at a time (not in the query below: its users are on the nullable side of joins)
    catalog.execute("SELECT id FROM facts WHERE id = :id FOR UPDATE", {"id": fact_id})
  return catalog.one_of(f"SELECT {FACT_COLUMNS} {FACT_FROM} WHERE f.id = :id", {"id": fact_id})


def jsonb(value) -> Optional[str]:
  return None if value is None else json.dumps(value, ensure_ascii=False, default=str)


def record_change(fact_id: int, version: int, action: str, before: Optional[dict], after: dict, user_id: Optional[int],
                  now: datetime.datetime):
  catalog.execute("""
    INSERT INTO fact_changes (fact_id, version, action, changed_by, changed_at, before, after)
    VALUES (:fact_id, :version, :action, CAST(:user_id AS integer), :now, CAST(:before AS jsonb), CAST(:after AS jsonb))
  """, {"fact_id": fact_id, "version": version, "action": action, "user_id": user_id, "now": now,
        "before": jsonb(before), "after": jsonb(after)})


def create_fact(set_id: int, input_id: int, values: dict, user_id: Optional[int], now: Optional[datetime.datetime] = None) -> int:
  """
  `values`: region, key, value, method, output_id (cleaned). Its id, with its version 1 in the history.
  """
  now = now or utcnow()
  row = catalog.inserted("""
    INSERT INTO facts (public_id, set_id, input_id, region, key, value, method, output_id,
                       created_by, created_at, updated_by, updated_at, version)
    VALUES (:public_id, :set_id, :input_id, CAST(:region AS jsonb), :key, CAST(:value AS jsonb), :method, CAST(:output_id AS integer),
            CAST(:user_id AS integer), :now, CAST(:user_id AS integer), :now, 1)
    RETURNING id
  """, {
    "public_id": new_public_id(), "set_id": set_id, "input_id": input_id, "region": jsonb(values.get('region')),
    "key": values.get('key') or '', "value": jsonb(values.get('value')), "method": values.get('method') or 'manual',
    "output_id": values.get('output_id'), "user_id": user_id, "now": now,
  })
  after = {key: values.get(key) for key in SNAPSHOT}
  after.update(key=values.get('key') or '', method=values.get('method') or 'manual')
  record_change(row['id'], 1, 'create', None, after, user_id, now)
  return row['id']


# what an edit can change
EDITABLE = ('region', 'key', 'value')


def change_fact(current: dict, action: str, values: dict, user_id: Optional[int], now: Optional[datetime.datetime] = None) -> int:
  """
  Applies a change to the fact `current` (as read, locked by the caller), and records it in the history: `action`
  update (`values`: some of EDITABLE), delete or restore. Its new version.
  """
  now = now or utcnow()
  sets, params = [], {"id": current['id'], "user_id": user_id, "now": now, "version": current['version']}
  for column in EDITABLE:
    if column in values:
      if column == 'key':
        sets.append("key = :key")
        params['key'] = values['key'] or ''
      else:
        sets.append(f"{column} = CAST(:{column} AS jsonb)")
        params[column] = jsonb(values[column])
  if action == 'delete':
    sets.append("deleted_at = :now")
  elif action == 'restore':
    sets.append("deleted_at = NULL")
  # the version it was read at: a change made meanwhile (without the caller's lock) would update nothing
  row = catalog.one_of(f"""
    UPDATE facts SET {''.join(s + ', ' for s in sets)}updated_by = CAST(:user_id AS integer), updated_at = :now, version = version + 1
    WHERE id = :id AND version = :version RETURNING version
  """, params)
  if row is None:
    raise LookupError(current['id'])
  before = {key: current.get(key) for key in SNAPSHOT}
  after = {**before, **{key: values[key] for key in EDITABLE if key in values}}
  record_change(current['id'], row['version'], action, before, after, user_id, now)
  return row['version']


def history(fact_id: int) -> List[dict]:
  """Its changes, the latest first"""
  return catalog.rows_of("""
    SELECT c.version, c.action, c.changed_at, c.before, c.after,
           u.id AS changed_by_id, u.public_id AS changed_by_public_id, u.user_name AS changed_by_user_name, u.full_name AS changed_by_full_name
    FROM fact_changes c LEFT JOIN users u ON u.id = c.changed_by
    WHERE c.fact_id = :id ORDER BY c.version DESC, c.id DESC
  """, {"id": fact_id})


# A fact's labels, as rows l(label): its key, then its value's labels (input_facts.labels_of)
LABELS_OF = """CROSS JOIN LATERAL (
    SELECT f.key AS label WHERE f.key <> ''
    UNION ALL
    SELECT x FROM jsonb_array_elements_text(CASE WHEN jsonb_typeof(f.value -> 'labels') = 'array' THEN f.value -> 'labels' ELSE '[]' END) AS x
  ) l"""


def has_label_sql(param: str, alias: str = 'f') -> str:
  """A condition: the fact `alias` has the label :param, as its key or among its value's labels"""
  return (f"({alias}.key = CAST(:{param} AS text) OR ({alias}.value -> 'labels') @> jsonb_build_array(CAST(:{param} AS text)))")


def labels_of_set(set_id: int, q: str = '', limit: int = 20) -> List[dict]:
  """[{label, count}] of the set's facts, for autocomplete: those that contain `q`, those that start with it first, then the most used"""
  params = {"set_id": set_id, "limit": limit, "contains": f"%{escape_like(q)}%", "prefix": f"{escape_like(q)}%"}
  search = "AND l.label ILIKE :contains ESCAPE '\\'" if q else ""
  prefix_first = "(l.label ILIKE :prefix ESCAPE '\\') DESC, " if q else ""
  rows = catalog.rows_of(f"""
    SELECT l.label, count(*) AS count
    FROM facts f {LABELS_OF}
    WHERE f.set_id = :set_id AND f.deleted_at IS NULL {search}
    GROUP BY l.label
    ORDER BY {prefix_first}count(*) DESC, l.label
    LIMIT :limit
  """, params)
  return [{"label": row['label'], "count": int(row['count'])} for row in rows]


def facts_by_ref(refs: Sequence) -> List[dict]:
  """
  [{id, public_id, set_id, input_id, key, value, version, deleted_at}] of the facts named by these integer or public ids: crops in
  collections say which box they came from (api/collections.py check_regions)
  """
  ids = [ref for ref in refs if isinstance(ref, int)]
  public_ids = [ref for ref in refs if isinstance(ref, str)]
  if not ids and not public_ids:
    return []
  return catalog.rows_of("""
    SELECT f.id, f.public_id, f.set_id, f.input_id, f.key, f.value, f.version, f.deleted_at FROM facts f
    WHERE f.id = ANY(CAST(:ids AS bigint[])) OR f.public_id = ANY(CAST(:public_ids AS text[]))
  """, {"ids": list(set(ids)), "public_ids": list(set(public_ids))})
