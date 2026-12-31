"""
The SQL of annotations of inputs, in sets (docs/rfcs/input-annotations.md). The rules are in backend/inputs/annotations.py, the API
in api/input_annotations.py, the tables in models/Annotation.py. The Inputs page's filters by annotations are in backend/inputs/catalog.py
(InputFilters), with the other filters.

Functions take the projects in scope (a project and its ancestors, for sets) and the user: the callers check who can
read what. Every change of an annotation writes its row of annotation_changes in the same transaction. Nothing here commits: the
API does.
"""
import json
import datetime
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from . import catalog
from .annotations import SNAPSHOT, scope_of
from ..public_ids import new_public_id
from ..search import escape_like


def utcnow() -> datetime.datetime:
  return catalog.utcnow()


# Sets

# The sets the user sees from :projects (a project and its ancestors): the same rule as annotations.sees
VISIBLE = """aset.scope IN ('', :set_scope) AND (aset.project_id IS NULL OR aset.project_id = ANY(:projects)) AND (aset.shared OR aset.created_by = :user_id)"""


def looking_from(projects: Sequence[str], user_id: Optional[int]) -> dict:
  """VISIBLE's parameters. `projects`: a project and its ancestors"""
  return {"projects": list(projects), "user_id": user_id, "set_scope": scope_of(max(projects, key=len, default=''))}


SET_COLUMNS = """
  aset.id, aset.public_id, aset.project_id, aset.scope, aset.name, aset.visibility, aset.shared, aset.editors, aset.description, aset.color, aset.created_at, aset.updated_at,
  aset.archived_at, u.id AS created_by_id, u.public_id AS created_by_public_id, u.user_name AS created_by_user_name,
  u.full_name AS created_by_full_name
"""
SET_FROM = """
  FROM annotation_sets aset
  LEFT JOIN users u ON u.id = aset.created_by
"""


def sets_of(projects: Sequence[str], scope: Sequence[str], user_id: Optional[int] = None, archived: bool = False, emptied: bool = False) -> List[dict]:
  """
  The sets to list in a project (`projects`: it and its ancestors), by name: the user's own, those restricted to the
  project, and of those seen from everywhere, only the ones with annotations about its inputs (`scope`: it and its
  subprojects). Not the rest of the server's. Without their counts (an input's are sets_on_input's).
  `emptied`: also those whose annotations there were all deleted
  """
  rows = catalog.rows_of(f"""
    SELECT {SET_COLUMNS} {SET_FROM}
    WHERE {VISIBLE} {'' if archived else 'AND aset.archived_at IS NULL'}
    ORDER BY aset.name, aset.id
  """, looking_from(projects, user_id))
  listed = {row['id'] for row in rows if row['project_id'] is not None or (user_id is not None and row['created_by_id'] == user_id)}
  listed |= used_sets([row['id'] for row in rows if row['id'] not in listed], scope, emptied)
  return [row for row in rows if row['id'] in listed]


# annotations looked at from each end of a set, before all of them
SET_SAMPLE = 10


def used_sets(set_ids: Sequence[int], scope: Sequence[str], emptied: bool = False) -> Set[int]:
  """
  Which of the sets have annotations about the inputs of `scope` (a project and its subprojects). `emptied`: deleted ones count.
  A few of each set's say it for most: a set is often about one project's inputs, or small. Reading every annotation of the
  project's inputs to know which sets they're in took ~0.3 s for 200k; it's only done for the sets the few don't decide
  """
  if not set_ids:
    return set()
  live = "" if emptied else "AND a.deleted_at IS NULL"
  params = {"set_ids": list(set_ids), "scope": list(scope), "sample": SET_SAMPLE}
  catalog.no_jit()
  used, undecided = set(), []
  for row in catalog.rows_of(f"""
    SELECT s.id, count(*) FILTER (WHERE few.lowest) AS lowest,
           coalesce(bool_or(EXISTS (SELECT 1 FROM input_projects ip WHERE ip.test_input_id = few.input_id AND ip.project_id = ANY(:scope))), false) AS used
    FROM unnest(CAST(:set_ids AS integer[])) AS s(id) CROSS JOIN LATERAL (
      -- both ends: inputs added later have higher ids, and a project's are often added together
      (SELECT a.input_id, true AS lowest FROM annotations a WHERE a.set_id = s.id {live} ORDER BY a.input_id LIMIT :sample)
      UNION ALL
      (SELECT a.input_id, false FROM annotations a WHERE a.set_id = s.id {live} ORDER BY a.input_id DESC LIMIT :sample)
    ) few
    GROUP BY s.id
  """, params):
    if row['used']:
      used.add(row['id'])
    elif row['lowest'] == SET_SAMPLE:
      undecided.append(row['id'])
  if undecided:
    # from the index alone, then whether they're deleted for those of the project only
    not_deleted = "" if emptied else "WHERE EXISTS (SELECT 1 FROM annotations a WHERE a.set_id = here.set_id AND a.input_id = here.input_id AND a.deleted_at IS NULL)"
    used.update(row['set_id'] for row in catalog.rows_of(f"""
      SELECT DISTINCT here.set_id FROM (
        SELECT DISTINCT a.set_id, a.input_id FROM annotations a JOIN input_projects ip ON ip.test_input_id = a.input_id AND ip.project_id = ANY(:scope)
        WHERE a.set_id = ANY(CAST(:set_ids AS integer[])) OFFSET 0
      ) here {not_deleted}
    """, {**params, "set_ids": undecided}))
  return used


def sets_on_input(input_id: int, projects: Sequence[str], user_id: Optional[int] = None) -> List[dict]:
  """The sets with annotations of the input that the user sees from `projects`, archived ones too, each with its `count`"""
  return catalog.rows_of(f"""
    SELECT {SET_COLUMNS}, n.count {SET_FROM}
    JOIN (SELECT set_id, count(*) AS count FROM annotations WHERE input_id = :input_id AND deleted_at IS NULL GROUP BY set_id) n ON n.set_id = aset.id
    WHERE {VISIBLE} ORDER BY aset.name, aset.id
  """, {**looking_from(projects, user_id), "input_id": input_id})


def annotated_inputs(projects: Sequence[str], scope: Sequence[str], user_id: Optional[int], limit: int) -> List[str]:
  """The public ids of the inputs of `scope` with annotations the user sees from `projects`, at most `limit`"""
  # their ids first: PostgreSQL then knows how many annotations they have, and starts from them or from the inputs
  set_ids = [row['id'] for row in catalog.rows_of(f"SELECT aset.id FROM annotation_sets aset WHERE {VISIBLE}", looking_from(projects, user_id))]
  if not set_ids:
    return []
  catalog.no_jit()
  # one lookup per input until there are `limit`, not every annotation of every input
  return [row['public_id'] for row in catalog.rows_of(f"""
    SELECT ti.public_id FROM ({catalog.scope_ids_sql(scope)}) s JOIN test_inputs ti ON ti.id = s.test_input_id
    WHERE ti.public_id IS NOT NULL AND EXISTS (
      SELECT 1 FROM annotations a WHERE a.input_id = s.test_input_id AND a.deleted_at IS NULL AND a.set_id = ANY(CAST(:set_ids AS integer[]))
    ) LIMIT :limit
  """, {**catalog.projects_params(scope), "set_ids": set_ids, "limit": limit})]


def is_used_by(set_id: int, scope: Sequence[str]) -> bool:
  """Whether the set has annotations about the inputs of `scope` (a project and its subprojects)"""
  return bool(used_sets([set_id], scope))


# on the inputs of :scope only
IN_SCOPE = "AND EXISTS (SELECT 1 FROM input_projects ip WHERE ip.test_input_id = a.input_id AND ip.project_id = ANY(:scope))"


def annotators(set_id: int, scope: Optional[Sequence[str]] = None) -> List[dict]:
  """Who made the set's annotations, and how many each, the most first. `scope`: only on the inputs of these projects"""
  return catalog.rows_of(f"""
    SELECT count(*) AS count, u.id AS created_by_id, u.public_id AS created_by_public_id, u.user_name AS created_by_user_name,
           u.full_name AS created_by_full_name
    FROM annotations a LEFT JOIN users u ON u.id = a.created_by
    WHERE a.set_id = :id AND a.deleted_at IS NULL {'' if scope is None else IN_SCOPE} GROUP BY u.id ORDER BY count(*) DESC, u.id
  """, {"id": set_id, "scope": list(scope or [])})


def counts_of_sets(set_ids: Sequence[int], scope: Sequence[str]) -> Dict[int, dict]:
  """
  {set id: {count, inputs, elsewhere, changed_at}}: its annotations on the inputs of `scope` and how many of these inputs, how many it has
  on other inputs, and the last change of any. For the page that manages sets: it reads all their annotations
  """
  if not set_ids:
    return {}
  rows = catalog.rows_of("""
    SELECT s.set_id, coalesce(sum(s.live) FILTER (WHERE s.here), 0) AS count, count(*) FILTER (WHERE s.here AND s.live > 0) AS inputs,
           coalesce(sum(s.live) FILTER (WHERE NOT s.here), 0) AS elsewhere, max(s.changed_at) AS changed_at
    FROM (
      SELECT a.set_id, count(*) FILTER (WHERE a.deleted_at IS NULL) AS live, max(a.updated_at) AS changed_at,
             EXISTS (SELECT 1 FROM input_projects ip WHERE ip.test_input_id = a.input_id AND ip.project_id = ANY(:scope)) AS here
      FROM annotations a WHERE a.set_id = ANY(CAST(:set_ids AS integer[])) GROUP BY a.set_id, a.input_id
    ) s GROUP BY s.set_id
  """, {"set_ids": list(set_ids), "scope": list(scope)})
  return {row['set_id']: {"count": int(row['count']), "inputs": int(row['inputs']), "elsewhere": int(row['elsewhere']), "changed_at": row['changed_at']} for row in rows}


def set_by_id(set_id: int, for_update: bool = False) -> Optional[dict]:
  if for_update:
    catalog.execute("SELECT id FROM annotation_sets WHERE id = :id FOR UPDATE", {"id": set_id})
  return catalog.one_of(f"SELECT {SET_COLUMNS} {SET_FROM} WHERE aset.id = :id", {"id": set_id})


def sets_by_ids(set_ids: Sequence[int]) -> Dict[int, dict]:
  """{id: set}: set_by_id() of several, in one query"""
  if not set_ids:
    return {}
  return {row['id']: row for row in catalog.rows_of(f"SELECT {SET_COLUMNS} {SET_FROM} WHERE aset.id = ANY(CAST(:ids AS integer[]))", {"ids": list(set_ids)})}


def set_named(name: str, scope: str, except_id: Optional[int] = None) -> Optional[dict]:
  """
  The set that this name leads to, whoever sees it, archived or not: the one that has it, or had it before it was renamed. In a namespace
  with its own names (`scope`), theirs come before those of the whole server
  """
  return catalog.one_of(f"""SELECT {SET_COLUMNS} {SET_FROM} JOIN annotation_set_names n ON n.set_id = aset.id AND n.until IS NULL
    WHERE n.scope IN ('', :scope) AND n.name = :name AND aset.id IS DISTINCT FROM CAST(:except_id AS integer) ORDER BY n.scope DESC LIMIT 1""",
                        {"scope": scope, "name": name, "except_id": except_id})


def set_with_case(name: str, scope: str, except_id: Optional[int] = None) -> Optional[dict]:
  """A set whose name is this one in other letters: Labels/Cars for labels/cars, that people would take for the same"""
  return catalog.one_of(f"""SELECT {SET_COLUMNS} {SET_FROM}
    WHERE aset.scope IN ('', :scope) AND lower(aset.name) = lower(:name) AND aset.name <> :name AND aset.id IS DISTINCT FROM CAST(:except_id AS integer) ORDER BY aset.scope DESC, aset.id LIMIT 1""",
                        {"scope": scope, "name": name, "except_id": except_id})


def names_of_before(names: Sequence[str], scope: str) -> Dict[str, int]:
  """{name: set id} of the names that sets had before they were renamed"""
  if not names:
    return {}
  return {row['name']: row['set_id'] for row in catalog.rows_of("""
    SELECT n.name, n.set_id FROM annotation_set_names n JOIN annotation_sets aset ON aset.id = n.set_id
    WHERE n.until IS NULL AND n.scope IN ('', :scope) AND n.name = ANY(CAST(:names AS text[])) AND aset.name <> n.name ORDER BY n.scope
  """, {"names": list(names), "scope": scope})}


def names_ever(set_ids: Sequence[int], names: Sequence[str], scope: str) -> List[dict]:
  """The names that these sets have and had, and who has and had these `names`, whoever sees them: [{id, set_id, scope, name, since, until}]"""
  return catalog.rows_of("""
    SELECT n.id, n.set_id, n.scope, n.name, n.since, n.until FROM annotation_set_names n
    WHERE n.set_id = ANY(CAST(:set_ids AS integer[])) OR (n.scope IN ('', :scope) AND n.name = ANY(CAST(:names AS text[]))) ORDER BY n.id
  """, {"set_ids": list(set_ids), "names": list(names), "scope": scope})


def give_name(set_id: int, scope: str, name: str, now: datetime.datetime):
  """
  The name is this set's from now on: one it had before, a new one, or one that another set doesn't have anymore. Each name it takes is a row, with `since`:
  names_ever() says what it was called at a time
  """
  params = {"id": set_id, "scope": scope, "name": name, "now": now}
  catalog.execute("""
    UPDATE annotation_set_names n SET until = :now FROM annotation_sets aset
    WHERE aset.id = n.set_id AND n.scope = :scope AND n.name = :name AND n.until IS NULL AND aset.name <> n.name
  """, params)
  # a name that another set has is refused by the index
  catalog.execute("""
    INSERT INTO annotation_set_names (set_id, scope, name, since)
    SELECT :id, :scope, :name, :now WHERE NOT EXISTS (SELECT 1 FROM annotation_set_names WHERE set_id = :id AND scope = :scope AND name = :name AND until IS NULL)
  """, params)


def create_set(name: str, description: str, visibility: str, project_id: Optional[str], editors: str, user_id: Optional[int],
               now: Optional[datetime.datetime] = None, color: Optional[str] = None, scope: str = '') -> int:
  """`project_id`: for the visibility `project` only, what the set is restricted to"""
  now = now or utcnow()
  row = catalog.inserted("""
    INSERT INTO annotation_sets (public_id, project_id, scope, name, visibility, shared, editors, description, color, created_by, created_at, updated_at)
    VALUES (:public_id, :project, :scope, :name, :visibility, :shared, :editors, :description, :color, CAST(:user_id AS integer), :now, :now) RETURNING id
  """, {"public_id": new_public_id(), "project": project_id if visibility == 'project' else None, "scope": scope, "name": name, "visibility": visibility,
        "shared": visibility != 'personal', "editors": editors, "description": description, "color": color, "user_id": user_id, "now": now})
  give_name(row['id'], scope, name, now)
  return row['id']


def update_set(set_id: int, fields: dict, now: Optional[datetime.datetime] = None, scope: str = ''):
  """`fields`: name (in `scope`), description, color (None: automatic), editors, archived (True/False), visibility with project_id (None unless it's `project`)"""
  sets: List[str] = []
  params: Dict[str, Any] = {"id": set_id, "now": now or utcnow()}
  if 'visibility' in fields:
    fields = {**fields, 'shared': fields['visibility'] != 'personal'}
  for column in ('name', 'description', 'color', 'editors', 'visibility', 'project_id', 'shared'):
    if column in fields:
      sets.append(f"{column} = :{column}")
      params[column] = fields[column]
  if 'archived' in fields:
    sets.append("archived_at = CASE WHEN :archived THEN coalesce(archived_at, :now) ELSE NULL END")
    params['archived'] = bool(fields['archived'])
  if not sets:
    return
  if 'name' in fields:
    # the name of before still leads to it
    give_name(set_id, scope, fields['name'], params['now'])
  catalog.execute(f"UPDATE annotation_sets SET {', '.join(sets)}, updated_at = :now WHERE id = :id", params)


# Annotations

ANNOTATION_COLUMNS = """
  a.id, a.public_id, a.set_id, aset.public_id AS set_public_id, a.input_id, ti.public_id AS input_public_id,
  a.region, a.labels, a.description, a.color, a.attributes, a.method, a.output_id, o.public_id AS output_public_id, a.created_at, a.updated_at,
  a.deleted_at, a.version, a.external_id,
  cu.id AS created_by_id, cu.public_id AS created_by_public_id, cu.user_name AS created_by_user_name, cu.full_name AS created_by_full_name,
  uu.id AS updated_by_id, uu.public_id AS updated_by_public_id, uu.user_name AS updated_by_user_name, uu.full_name AS updated_by_full_name
"""
ANNOTATION_FROM = """
  FROM annotations a
  JOIN annotation_sets aset ON aset.id = a.set_id
  JOIN test_inputs ti ON ti.id = a.input_id
  LEFT JOIN outputs o ON o.id = a.output_id
  LEFT JOIN users cu ON cu.id = a.created_by
  LEFT JOIN users uu ON uu.id = a.updated_by
"""


def annotations_of_input(input_id: int, set_ids: Sequence[int]) -> List[dict]:
  """The annotations of the input in the sets, not deleted, by set then as they were made"""
  if not set_ids:
    return []
  return catalog.rows_of(f"""
    SELECT {ANNOTATION_COLUMNS} {ANNOTATION_FROM}
    WHERE a.input_id = :input_id AND a.deleted_at IS NULL AND a.set_id = ANY(CAST(:set_ids AS integer[]))
    ORDER BY a.set_id, a.id
  """, {"input_id": input_id, "set_ids": list(set_ids)})


def inputs_named(names: Sequence[Tuple[str, str]], scopes: Sequence[str]) -> List[int]:
  """The ids of the inputs with these (database, path), found with the unique index on (scope, database, path)"""
  if not names:
    return []
  return [row['id'] for row in catalog.rows_of("""
    SELECT DISTINCT ti.id
    FROM unnest(CAST(:databases AS text[]), CAST(:paths AS text[])) AS asked(database, path)
    JOIN test_inputs ti ON ti.scope = ANY(CAST(:scopes AS text[])) AND ti.database = asked.database AND ti.path = asked.path
    ORDER BY ti.id
  """, {"databases": [database for database, _ in names], "paths": [path for _, path in names], "scopes": list(scopes)})]


def seen_sql(input_id: str) -> str:
  """
  Whether the input is seen from a project, as api/inputs.py input_seen_from says for one: runs of its `scope` used it, or a
  collection of `projects` (it and its ancestors) that the user sees has it
  """
  return f"""(
    EXISTS (SELECT 1 FROM input_projects ip WHERE ip.test_input_id = {input_id} AND ip.project_id = ANY(:scope))
    OR EXISTS (
      SELECT 1 FROM collection_members m JOIN collection_versions v ON v.id = m.version_id JOIN collections c ON c.id = v.collection_id
      WHERE m.test_input_id = {input_id} AND c.project_id = ANY(:projects) AND {catalog.VISIBLE}
    )
  )"""


def inputs_seen(input_ids: Sequence[int], scope: Sequence[str], projects: Sequence[str], user_id: Optional[int] = None) -> List[int]:
  """Those of these inputs that the project sees"""
  if not input_ids:
    return []
  return [row['id'] for row in catalog.rows_of(f"""
    SELECT asked.id FROM unnest(CAST(:ids AS integer[])) AS asked(id) WHERE {seen_sql('asked.id')} ORDER BY asked.id
  """, {"ids": list(input_ids), "scope": list(scope), "projects": list(projects), "user_id": user_id})]


def sets_on_inputs(input_ids: Sequence[int], projects: Sequence[str], user_id: Optional[int] = None, emptied: bool = False) -> List[dict]:
  """The sets with annotations of these inputs that the user sees from `projects`, archived ones too, by name. `emptied`: also those that had some"""
  if not input_ids:
    return []
  return catalog.rows_of(f"""
    SELECT {SET_COLUMNS} {SET_FROM}
    WHERE {VISIBLE} AND aset.id IN (SELECT a.set_id FROM annotations a WHERE a.input_id = ANY(CAST(:input_ids AS integer[])) {'' if emptied else 'AND a.deleted_at IS NULL'})
    ORDER BY aset.name, aset.id
  """, {**looking_from(projects, user_id), "input_ids": list(input_ids)})


def find_annotations(set_ids: Sequence[int], scope: Sequence[str], projects: Sequence[str], user_id: Optional[int] = None, input_ids: Optional[Sequence[int]] = None,
               labels: Optional[Sequence[str]] = None, after: Optional[int] = None, limit: int = 5000,
               at: Optional[Mapping[int, datetime.datetime]] = None) -> Optional[List[dict]]:
  """
  The annotations of the sets, not deleted, with one of the `labels` if there are some: on these inputs, or without `input_ids` on all
  those the project sees (seen_sql). By input (its full path), then as they were made: the same order on every server. Each comes
  with its input's `input_database`, `input_path` and `input_metadata`. `after`: the id of the last annotation of the page before, else
  None is returned: where another annotation is would say where inputs the user doesn't see are.
  `at`: {set id: time}, the sets whose annotations are wanted as they were then, from their history
  """
  if not set_ids or (input_ids is not None and not input_ids):
    return []
  seen = lambda input_id: f"{input_id} = ANY(CAST(:input_ids AS integer[]))" if input_ids is not None else seen_sql(input_id)  # noqa: E731
  asked = f"a.set_id = ANY(CAST(:set_ids AS integer[])) AND {seen('a.input_id')}"
  params = {"set_ids": list(set_ids), "scope": list(scope), "projects": list(projects), "user_id": user_id, "input_ids": list(input_ids or []),
            "labels": list(labels or []), "limit": limit}
  catalog.no_jit()
  next_page = ""
  if after is not None:
    # deleted since: it still says where the page ended
    last = catalog.one_of(f"SELECT ti.full_path, ti.id AS input_id FROM annotations a JOIN test_inputs ti ON ti.id = a.input_id WHERE a.id = :after AND {asked}", {**params, "after": after})
    if last is None:
      return None
    params.update(after=after, after_path=last['full_path'], after_input=last['input_id'])
    next_page = 'AND (ti.full_path COLLATE "C", a.input_id, a.id) > (:after_path, :after_input, :after)'
  if at:
    return annotations_then(asked, params, next_page, at)
  with_label = "AND a.labels && CAST(:labels AS text[])" if labels else ""
  from_page = 'AND (ti.full_path COLLATE "C", ti.id) >= (:after_path, :after_input)' if after is not None else ""
  after_last = "AND (i.path, i.id, f.id) > (:after_path, :after_input, :after)" if after is not None else ""
  # asked for some inputs: only those are sorted
  among = f"AND {seen('ti.id')}" if input_ids is not None else ""
  return catalog.rows_of(f"""
    SELECT {ANNOTATION_COLUMNS}, ti.database AS input_database, ti.path AS input_path, ti.meta AS input_metadata {ANNOTATION_FROM}
    WHERE a.id = ANY(ARRAY(
      -- the page first: with the joins below, PostgreSQL can choose to read all of the sets for each page. Inputs in their
      -- order, then their annotations, until the page is full: sorting every annotation read them all for each page
      SELECT f.id
      FROM (
        SELECT ti.id, ti.full_path COLLATE "C" AS path FROM test_inputs ti
        WHERE ti.id IN (SELECT a.input_id FROM annotations a WHERE a.set_id = ANY(CAST(:set_ids AS integer[]))) {among} {from_page}
        -- OFFSET 0: whether the project sees an input is only read for those of the page, not for all of them before they're sorted
        ORDER BY ti.full_path COLLATE "C", ti.id OFFSET 0
      ) i
      CROSS JOIN LATERAL (
        SELECT a.id FROM annotations a WHERE a.input_id = i.id AND a.set_id = ANY(CAST(:set_ids AS integer[])) AND a.deleted_at IS NULL {with_label}
      ) f
      WHERE {seen('i.id')} {after_last}
      ORDER BY i.path, i.id, f.id LIMIT :limit
    ))
    ORDER BY ti.full_path COLLATE "C", a.input_id, a.id
  """, params)


def annotations_then(asked: str, params: dict, next_page: str, at: Mapping[int, datetime.datetime]) -> List[dict]:
  """
  find_annotations() when sets are wanted as they were (`at`), maybe with others as they are. An annotation that didn't change since is read as it is; the others
  say what their last change of then says: `annotation_changes` has all that an annotation said after each
  """
  labelled = lambda labels: f"AND {labels} && CAST(:labels AS text[])" if params['labels'] else ""  # noqa: E731
  rows = catalog.rows_of(f"""
    WITH page AS (
      SELECT a.id, was.version, was.changed_at, was.changed_by, was.after, ti.full_path, a.input_id
      FROM annotations a
      JOIN test_inputs ti ON ti.id = a.input_id
      LEFT JOIN unnest(CAST(:dated AS integer[]), CAST(:ats AS timestamp[])) AS d(set_id, at) ON d.set_id = a.set_id
      LEFT JOIN LATERAL (
        SELECT c.version, c.action, c.changed_at, c.changed_by, c.after FROM annotation_changes c
        WHERE a.updated_at > d.at AND c.annotation_id = a.id AND c.changed_at <= d.at ORDER BY c.version DESC LIMIT 1
      ) was ON true
      WHERE {asked} {next_page} AND CASE WHEN d.at IS NULL OR a.updated_at <= d.at
        THEN a.deleted_at IS NULL {labelled('a.labels')}
        ELSE was.action <> 'delete' {labelled("ARRAY(SELECT jsonb_array_elements_text(was.after -> 'labels'))")} END
      ORDER BY ti.full_path COLLATE "C", a.input_id, a.id LIMIT :limit
    )
    SELECT {ANNOTATION_COLUMNS}, ti.database AS input_database, ti.path AS input_path, ti.meta AS input_metadata,
      page.version AS then_version, page.changed_at AS then_updated_at, page.after AS then_says,
      tu.id AS then_updated_by_id, tu.public_id AS then_updated_by_public_id, tu.user_name AS then_updated_by_user_name, tu.full_name AS then_updated_by_full_name
    {ANNOTATION_FROM} JOIN page ON page.id = a.id LEFT JOIN users tu ON tu.id = page.changed_by
    ORDER BY page.full_path COLLATE "C", page.input_id, page.id
  """, {**params, "dated": list(at), "ats": list(at.values())})
  for row in rows:
    then = {key[len('then_'):]: row.pop(key) for key in [key for key in row if key.startswith('then_')]}
    says = then.pop('says')
    if then['version'] is not None:
      row.update(then, deleted_at=None, **{key: says.get(key) for key in SNAPSHOT})
  return rows


def annotation_counts(input_ids: Sequence[int], set_ids: Sequence[int]) -> Dict[int, int]:
  """{input id: how many annotations it has in the sets}: for a page of inputs, in one query"""
  if not input_ids or not set_ids:
    return {}
  rows = catalog.rows_of("""
    SELECT a.input_id, count(*) AS count FROM annotations a
    WHERE a.input_id = ANY(CAST(:input_ids AS integer[])) AND a.deleted_at IS NULL AND a.set_id = ANY(CAST(:set_ids AS integer[]))
    GROUP BY a.input_id
  """, {"input_ids": list(input_ids), "set_ids": list(set_ids)})
  return {row['input_id']: int(row['count']) for row in rows}


def count_live(set_id: int, input_id: int) -> int:
  row = catalog.one_of("""
    SELECT count(*) AS count FROM annotations WHERE set_id = :set_id AND input_id = :input_id AND deleted_at IS NULL
  """, {"set_id": set_id, "input_id": input_id})
  return int((row or {}).get('count') or 0)


def annotation_by_id(annotation_id: int, for_update: bool = False) -> Optional[dict]:
  if for_update:
    # locks the annotation: one change at a time (not in the query below: its users are on the nullable side of joins)
    catalog.execute("SELECT id FROM annotations WHERE id = :id FOR UPDATE", {"id": annotation_id})
  return catalog.one_of(f"SELECT {ANNOTATION_COLUMNS} {ANNOTATION_FROM} WHERE a.id = :id", {"id": annotation_id})


def jsonb(value) -> Optional[str]:
  return None if value is None else json.dumps(value, ensure_ascii=False, default=str)


def record_change(annotation_id: int, version: int, action: str, before: Optional[dict], after: dict, user_id: Optional[int],
                  now: datetime.datetime):
  catalog.execute("""
    INSERT INTO annotation_changes (annotation_id, version, action, changed_by, changed_at, before, after)
    VALUES (:annotation_id, :version, :action, CAST(:user_id AS integer), :now, CAST(:before AS jsonb), CAST(:after AS jsonb))
  """, {"annotation_id": annotation_id, "version": version, "action": action, "user_id": user_id, "now": now,
        "before": jsonb(before), "after": jsonb(after)})


def create_annotation(set_id: int, input_id: int, values: dict, user_id: Optional[int], now: Optional[datetime.datetime] = None) -> int:
  """
  `values`: region, labels, description, color, attributes, method, output_id (cleaned). Its id, with its version 1 in the history.
  """
  now = now or utcnow()
  row = catalog.inserted("""
    INSERT INTO annotations (public_id, set_id, input_id, region, labels, description, color, attributes, method, output_id,
                       created_by, created_at, updated_by, updated_at, version)
    VALUES (:public_id, :set_id, :input_id, CAST(:region AS jsonb), CAST(:labels AS text[]), :description, :color, CAST(:attributes AS jsonb), :method, CAST(:output_id AS integer),
            CAST(:user_id AS integer), :now, CAST(:user_id AS integer), :now, 1)
    RETURNING id
  """, {
    "public_id": new_public_id(), "set_id": set_id, "input_id": input_id, "region": jsonb(values.get('region')),
    "labels": values.get('labels') or [], "description": values.get('description') or '', "color": values.get('color'),
    "attributes": jsonb(values.get('attributes')), "method": values.get('method') or 'manual',
    "output_id": values.get('output_id'), "user_id": user_id, "now": now,
  })
  after = {key: values.get(key) for key in SNAPSHOT}
  after.update(labels=values.get('labels') or [], description=values.get('description') or '', method=values.get('method') or 'manual')
  record_change(row['id'], 1, 'create', None, after, user_id, now)
  return row['id']


# what an edit can change, and its type
EDITABLE = {'region': 'jsonb', 'labels': 'text[]', 'description': 'text', 'color': 'text', 'attributes': 'jsonb'}


def change_annotation(current: dict, action: str, values: dict, user_id: Optional[int], now: Optional[datetime.datetime] = None) -> int:
  """
  Applies a change to the annotation `current` (as read, locked by the caller), and records it in the history: `action`
  update (`values`: some of EDITABLE), delete or restore. Its new version.
  """
  now = now or utcnow()
  sets, params = [], {"id": current['id'], "user_id": user_id, "now": now, "version": current['version']}
  for column, kind in EDITABLE.items():
    if column in values:
      sets.append(f"{column} = CAST(:{column} AS {kind})")
      params[column] = jsonb(values[column]) if kind == 'jsonb' else values[column]
  if action == 'delete':
    sets.append("deleted_at = :now")
  elif action == 'restore':
    sets.append("deleted_at = NULL")
  # the version it was read at: a change made meanwhile (without the caller's lock) would update nothing
  row = catalog.one_of(f"""
    UPDATE annotations SET {''.join(s + ', ' for s in sets)}updated_by = CAST(:user_id AS integer), updated_at = :now, version = version + 1
    WHERE id = :id AND version = :version RETURNING version
  """, params)
  if row is None:
    raise LookupError(current['id'])
  before = {key: current.get(key) for key in SNAPSHOT}
  after = {**before, **{key: values[key] for key in EDITABLE if key in values}}
  record_change(current['id'], row['version'], action, before, after, user_id, now)
  return row['version']


# Imports (backend/inputs/annotation_imports.py)

def lock_set(set_id: int):
  """One import at a time in a set. People still annotate in it: their annotations' foreign key only conflicts with FOR UPDATE"""
  catalog.execute("SELECT id FROM annotation_sets WHERE id = :id FOR NO KEY UPDATE", {"id": set_id})


def imported_annotations(set_id: int, input_ids: Sequence[int]) -> List[dict]:
  """
  What imports made on these inputs, deleted ones too, locked: a change someone makes meanwhile comes before or after. `as_imported`: what the
  last import said of those that changed since ({region, labels, description, color, attributes, method})
  """
  return catalog.rows_of("""
    SELECT a.id, a.public_id, a.input_id, a.external_id, a.imported_version, a.version, a.deleted_at, a.region, a.labels, a.description, a.color, a.attributes, a.method,
           c.after AS as_imported
    FROM annotations a LEFT JOIN annotation_changes c ON c.annotation_id = a.id AND c.version = a.imported_version AND a.version <> a.imported_version
    WHERE a.set_id = :set_id AND a.input_id = ANY(CAST(:input_ids AS integer[])) AND a.external_id IS NOT NULL
    ORDER BY a.id FOR UPDATE OF a
  """, {"set_id": set_id, "input_ids": list(input_ids)})


def renumber_imported(new_ids: List[Tuple[int, str]]):
  """[(annotation id, what the source calls it now)]. Not a change of the annotation"""
  if not new_ids:
    return
  params = {"ids": [annotation_id for annotation_id, _ in new_ids], "external_ids": [external_id for _, external_id in new_ids]}
  # in two steps: they can take each other's
  catalog.execute("UPDATE annotations SET external_id = NULL WHERE id = ANY(CAST(:ids AS bigint[]))", params)
  catalog.execute("""
    UPDATE annotations a SET external_id = new.external_id
    FROM unnest(CAST(:ids AS bigint[]), CAST(:external_ids AS text[])) AS new(id, external_id) WHERE a.id = new.id
  """, params)


def live_counts(set_id: int, input_ids: Sequence[int]) -> Dict[int, int]:
  """{input id: its annotations in the set}"""
  return annotation_counts(input_ids, [set_id])


def add_imported(set_id: int, new: List[dict], method: str, user_id: Optional[int], now: Optional[datetime.datetime] = None):
  """`new`: Plan.add. In one request, with their history"""
  if not new:
    return
  rows = [{"public_id": new_public_id(), **{key: item[key] for key in ('input_id', 'external_id', *EDITABLE)},
           "after": {**{key: item.get(key) for key in SNAPSHOT}, 'method': method}} for item in new]
  catalog.execute("""
    WITH new AS (
      SELECT * FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS r(
        public_id text, input_id integer, external_id text, region jsonb, labels text[], description text, color text, attributes jsonb, after jsonb)
    ), made AS (
      INSERT INTO annotations (public_id, set_id, input_id, external_id, region, labels, description, color, attributes, method,
                               created_by, created_at, updated_by, updated_at, version, imported_version)
      SELECT public_id, :set_id, input_id, external_id, region, labels, description, color, attributes, :method,
             CAST(:user_id AS integer), :now, CAST(:user_id AS integer), :now, 1, 1
      FROM new RETURNING id, public_id
    )
    INSERT INTO annotation_changes (annotation_id, version, action, changed_by, changed_at, before, after)
    SELECT made.id, 1, 'create', CAST(:user_id AS integer), :now, NULL, new.after FROM made JOIN new ON new.public_id = made.public_id
  """, {"rows": jsonb(rows), "set_id": set_id, "method": method, "user_id": user_id, "now": now or utcnow()})


# rows per request: they have each description and attributes three times, and PostgreSQL's JSON has at most 256 MB
MAX_CHANGED = 1000


def change_imported(action: str, changes: List[Tuple[dict, dict]], method: str, user_id: Optional[int], now: Optional[datetime.datetime] = None):
  """Update, delete or restore: [(the annotation as it is, locked, its new values)], with their history. They stay as the import left them"""
  for start in range(0, len(changes), MAX_CHANGED):
    change_some_imported(action, changes[start:start + MAX_CHANGED], method, user_id, now or utcnow())


def change_some_imported(action: str, changes: List[Tuple[dict, dict]], method: str, user_id: Optional[int], now: datetime.datetime):
  rows = []
  for current, values in changes:
    before = {key: current[key] for key in SNAPSHOT}
    after = {**before, **{key: values[key] for key in EDITABLE if key in values}, **({'method': method} if values else {})}
    rows.append({"id": current['id'], **{key: after[key] for key in (*EDITABLE, 'method')}, "before": before, "after": after})
  catalog.execute(f"""
    WITH changed AS (
      SELECT * FROM jsonb_to_recordset(CAST(:rows AS jsonb)) AS r(
        id bigint, region jsonb, labels text[], description text, color text, attributes jsonb, method text, before jsonb, after jsonb)
    ), done AS (
      UPDATE annotations a SET region = c.region, labels = c.labels, description = c.description, color = c.color, attributes = c.attributes, method = c.method,
        deleted_at = {':now' if action == 'delete' else 'NULL'}, updated_by = CAST(:user_id AS integer), updated_at = :now,
        version = a.version + 1, imported_version = a.version + 1
      FROM changed c WHERE a.id = c.id RETURNING a.id, a.version
    )
    INSERT INTO annotation_changes (annotation_id, version, action, changed_by, changed_at, before, after)
    SELECT done.id, done.version, :action, CAST(:user_id AS integer), :now, c.before, c.after FROM done JOIN changed c ON c.id = done.id
  """, {"rows": jsonb(rows), "action": action, "user_id": user_id, "now": now})


def follow_source(annotation_ids: Sequence[int]):
  """The next imports change them again: what they say is what the source says"""
  if annotation_ids:
    catalog.execute("UPDATE annotations SET imported_version = version WHERE id = ANY(CAST(:ids AS bigint[]))", {"ids": list(annotation_ids)})


def history(annotation_id: int) -> List[dict]:
  """Its changes, the latest first"""
  return catalog.rows_of("""
    SELECT c.version, c.action, c.changed_at, c.before, c.after,
           u.id AS changed_by_id, u.public_id AS changed_by_public_id, u.user_name AS changed_by_user_name, u.full_name AS changed_by_full_name
    FROM annotation_changes c LEFT JOIN users u ON u.id = c.changed_by
    WHERE c.annotation_id = :id ORDER BY c.version DESC, c.id DESC
  """, {"id": annotation_id})


# An annotation's labels, as rows l(label)
LABELS_OF = "CROSS JOIN LATERAL unnest(a.labels) AS l(label)"


def has_label_sql(param: str, alias: str = 'a') -> str:
  """A condition: the annotation `alias` has the label :param"""
  return f"CAST(:{param} AS text) = ANY({alias}.labels)"


def labels_of_set(set_id: int, q: str = '', limit: int = 20, scope: Optional[Sequence[str]] = None) -> List[dict]:
  """[{label, count}] of the set's annotations, for autocomplete: those that contain `q`, those that start with it first, then the most used.
  `scope`: only on the inputs of these projects"""
  params = {"scope": list(scope or []), "set_id": set_id, "limit": limit, "contains": f"%{escape_like(q)}%", "prefix": f"{escape_like(q)}%"}
  search = "AND l.label ILIKE :contains ESCAPE '\\'" if q else ""
  prefix_first = "(l.label ILIKE :prefix ESCAPE '\\') DESC, " if q else ""
  rows = catalog.rows_of(f"""
    SELECT l.label, count(*) AS count
    FROM annotations a {LABELS_OF}
    WHERE a.set_id = :set_id AND a.deleted_at IS NULL {'' if scope is None else IN_SCOPE} {search}
    GROUP BY l.label
    ORDER BY {prefix_first}count(*) DESC, l.label
    LIMIT :limit
  """, params)
  return [{"label": row['label'], "count": int(row['count'])} for row in rows]


def annotations_by_ref(refs: Sequence) -> List[dict]:
  """
  [{id, public_id, set_id, input_id, region, labels, description, color, attributes, version, deleted_at}] of the annotations named by these integer or public ids: crops in
  collections say which box they came from (api/collections.py check_regions)
  """
  ids = [ref for ref in refs if isinstance(ref, int)]
  public_ids = [ref for ref in refs if isinstance(ref, str)]
  if not ids and not public_ids:
    return []
  return catalog.rows_of("""
    SELECT a.id, a.public_id, a.set_id, a.input_id, a.region, a.labels, a.description, a.color, a.attributes, a.version, a.deleted_at FROM annotations a
    WHERE a.id = ANY(CAST(:ids AS bigint[])) OR a.public_id = ANY(CAST(:public_ids AS text[]))
  """, {"ids": list(set(ids)), "public_ids": list(set(public_ids))})
