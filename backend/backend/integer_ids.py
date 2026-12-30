"""
`api.hide_integer_ids`: answers name rows by their public id only (docs/design/public-ids.md, "Hiding integer ids").

Answers send `public_id` next to the integer `id`, for older clients. Any signed-in user then learns how many runs,
batches, users... the server has, and how fast they grow, from the ids of their own objects. With the setting on,
every integer id of a row that has a public id is replaced by that public id, in one place: `scrub()`, which
`register()` applies to every JSON answer (after_request), and exports apply to their rows. Code that builds texts
(messages, links, emails, file names) names rows with `public_ids.ref_of()`, which already prefers public ids.

What `scrub()` replaces, in dicts at any depth:
- `id` when the dict has a `public_id`: `id` becomes the public id. Clients that read `id` and send it back keep
  working: requests take both kinds of ids (backend/public_ids.py).
- `<x>_id` (`<x>_ids`) when the dict has `<x>_public_id` (`<x>_public_ids`): the public id(s), e.g. `batch_id`,
  `target_id` of audit events.
- the keys of FOREIGN_KEYS without such a neighbour (`batch_id` in audit events' `meta`...): looked up, one query per
  table for the whole answer.
- keys of dicts keyed by the integer ids of what they hold (`{"184467": {"id": 184467, "public_id": ...}}`).
Rows without a public id (from before the migration, until the `public_ids` job gives them one) keep their integer
id: the setting can't be turned on before the job ran (`check_backfilled`), and Admin → Overview says when some
appeared since (rows created by an older server during a rolling upgrade).

What clients sent is never changed: runs' metrics, parameters and configurations, inputs' metadata (OPAQUE_KEYS).

`qa` and the SDK say they understand answers without integer ids with CLIENT_HEADER. Older versions crash or lose a
run's files on them (an id that isn't an int: docs/design/public-ids.md): with the setting on, the server refuses
their requests with `client_outdated` (qaboard/conventions.py Reason) and says to upgrade, in the error and in
X-QABoard-Warning, which they print.
"""
import logging
import re
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

SETTING = 'api.hide_integer_ids'
# sent by `qa` and the SDK that read ids as strings or integers alike (qaboard/http_client.py)
CLIENT_HEADER = 'X-QABoard-Ids'
CLIENT_HEADER_VALUE = 'public'
# how `qa` names itself (qaboard/http_client.py): `qaboard/1.2.0`
QA_USER_AGENT = re.compile(r'^qaboard/')
OUTDATED_REASON = 'client_outdated'
OUTDATED_MESSAGE = ("This QA-Board server doesn't send integer ids, and this version of qa needs them. "
                    "Upgrade it: pip install -U qaboard.")

# Integer ids of rows with a public id, under another name than `id`, without a `<x>_public_id` neighbour: the table
# they're in. Only integers are replaced (e.g. a job id of LSF is a string), and only where the whole answer is ours:
# not in OPAQUE_KEYS.
FOREIGN_KEYS = {
  'output_id': 'outputs', 'output_ids': 'outputs', 'run_id': 'outputs', 'reference_output_id': 'outputs',
  'batch_id': 'batches', 'batch_ids': 'batches', 'to_batch_id': 'batches', 'from_batch_id': 'batches',
  'test_input_id': 'test_inputs', 'input_id': 'test_inputs', 'input_ids': 'test_inputs',
  'milestone_id': 'milestones',
  'collection_id': 'collections',
  'annotation_set_id': 'annotation_sets', 'annotation_id': 'annotations', 'set_id': 'annotation_sets',
  'user_id': 'users', 'user_ids': 'users', 'owner_id': 'users', 'actor_user_id': 'users', 'updated_by_id': 'users',
  'created_by_id': 'users', 'decided_by_id': 'users', 'requested_by_id': 'users', 'granted_by_id': 'users',
  'group_id': 'groups', 'group_ids': 'groups',
  'grant_id': 'role_grants',
  'token_id': 'tokens', 'actor_token_id': 'tokens', 'agent_token_id': 'tokens',
  'export_id': 'exports', 'export_ids': 'exports',
  'bucket_id': 'buckets',
  'quota_id': 'storage_quotas',
}
# Integer ids of rows without a public id, that answers don't need: removed. Commits are named by their sha.
DROPPED_KEYS = frozenset({'ci_commit_id'})
# What clients sent, kept as they sent it: a run's `metrics` may well have a `user_id`
OPAQUE_KEYS = frozenset({
  'metrics', 'lost_metrics', 'not_finite', 'reference_not_finite', 'params', 'configurations', 'configuration', 'extra_parameters', 'qaboard_config', 'qaboard_metrics',
  'test_input_metadata', 'metadata', 'tuning_search', 'local_changes',
})


def hidden() -> bool:
  from .settings import setting
  try:
    return bool(setting(SETTING))
  except Exception:
    return False


def _sibling(key: str) -> Optional[str]:
  if key == 'id':
    return 'public_id'
  if key.endswith('_ids'):
    return key[:-4] + '_public_ids'
  if key.endswith('_id'):
    return key[:-3] + '_public_id'
  return None


def _is_id(value) -> bool:
  return isinstance(value, int) and not isinstance(value, bool)


def _is_ids(value) -> bool:
  return isinstance(value, list) and bool(value) and all(_is_id(v) for v in value)


def _rekeyed(value: dict) -> Optional[dict]:
  """A dict keyed by the integer ids of the rows it holds, keyed by their public ids instead; None if it isn't one"""
  if not value or not all(isinstance(k, str) and k.isdigit() for k in value):
    return None
  renamed = {}
  for key, item in value.items():
    if not isinstance(item, dict) or not item.get('public_id') or str(item.get('id')) != key:
      return None
    renamed[item['public_id']] = item
  return renamed


Slot = Tuple[Any, Any, str]  # (container, key, table)


def _walk(value, slots: List[Slot]):
  """Replaces in place what the answer itself says, lists in `slots` what needs a lookup. Returns the value."""
  if isinstance(value, list):
    for index, item in enumerate(value):
      if isinstance(item, (dict, list)):
        value[index] = _walk(item, slots)
    return value
  if not isinstance(value, dict):
    return value
  rekeyed = _rekeyed(value)
  if rekeyed is not None:
    value = rekeyed
  for key in list(value):
    item = value[key]
    if key in OPAQUE_KEYS:
      continue
    if key in DROPPED_KEYS and _is_id(item):
      del value[key]
      continue
    if isinstance(item, (dict, list)):
      value[key] = item = _walk(item, slots)
    digits = isinstance(item, str) and item.isdigit()  # e.g. audit events' target_id
    if not (_is_id(item) or _is_ids(item) or digits):
      continue
    sibling = _sibling(key) if isinstance(key, str) else None
    if sibling is not None and sibling in value:
      replacement = value[sibling]
      # null: a row without a public id, or a target that isn't a row (a project, a setting): kept
      if replacement:
        value[key] = replacement
    elif key in FOREIGN_KEYS and not digits:
      slots.append((value, key, FOREIGN_KEYS[key]))
  return value


def _public_ids(session, table: str, ids) -> Dict[int, str]:
  """{id: public id} of the rows of `table` among `ids` that have one"""
  from sqlalchemy import text
  rows = session.execute(text(f'SELECT id, public_id FROM "{table}" WHERE id = ANY(:ids) AND public_id IS NOT NULL'),
                         {'ids': sorted(ids)}).all()
  return {id: public_id for id, public_id in rows}


def _lookup(slots: List[Slot], session=None):
  if not slots:
    return
  wanted: Dict[str, set] = {}
  for container, key, table in slots:
    item = container[key]
    wanted.setdefault(table, set()).update(item if isinstance(item, list) else [item])
  if session is None:
    from .database import db_session as session
  found = {table: _public_ids(session, table, ids) for table, ids in wanted.items()}
  for container, key, table in slots:
    item, public_ids = container[key], found[table]
    if isinstance(item, list):
      container[key] = [public_ids.get(i, i) for i in item]
    else:
      container[key] = public_ids.get(item, item)


def name_of(row):
  """How texts the server writes (file names, manifests) name a row: its public id with the setting on, else its integer id"""
  if hidden() and getattr(row, 'public_id', None):
    return row.public_id
  return row.id


def scrub(value, session=None):
  """`value` (parsed JSON, changed in place) with public ids instead of the integer ids of rows that have one"""
  slots: List[Slot] = []
  value = _walk(value, slots)
  _lookup(slots, session)
  return value


def scrub_rows(rows: list, session=None) -> list:
  """For exports: their rows, all at once (one query per table)"""
  return scrub(rows, session)


# ——— Clients

def outdated_client(request) -> bool:
  """`qa` (and the SDK) from before answers without integer ids: they crash on them, or lose a run's files"""
  user_agent = request.headers.get('User-Agent') or ''
  return bool(QA_USER_AGENT.match(user_agent)) and request.headers.get(CLIENT_HEADER, '').strip().lower() != CLIENT_HEADER_VALUE


def refuse_outdated_clients():
  """before_request: with the setting on, older `qa` are told to upgrade, before they misread an answer"""
  from flask import request, jsonify, g
  if not request.path.startswith('/api/') or not hidden() or not outdated_client(request):
    return None
  g.qaboard_warning = OUTDATED_MESSAGE
  return jsonify({"error": OUTDATED_MESSAGE, "reason": OUTDATED_REASON}), 409


# ——— Answers

def scrub_response(response):
  """after_request: JSON answers with public ids instead of integer ids, when the setting is on"""
  if response.direct_passthrough or response.is_streamed or response.status_code in (204, 304):
    return response
  if response.mimetype != 'application/json' or not hidden():
    return response
  import ujson
  try:
    data = ujson.loads(response.get_data())
  except ValueError:
    return response
  try:
    scrubbed = scrub(data)
  except Exception:
    # never an answer with integer ids: an error instead
    logger.exception("could not replace the integer ids of an answer")
    from .database import db_session
    db_session.rollback()
    response.set_data(ujson.dumps({"error": "The server could not prepare this answer."}))
    response.status_code = 500
    return response
  response.set_data(ujson.dumps(scrubbed, escape_forward_slashes=False))
  return response


def register(app):
  app.before_request(refuse_outdated_clients)
  app.after_request(scrub_response)


# ——— Admins

def rows_without_public_ids(session=None) -> Dict[str, bool]:
  """{table: True} for the tables with rows the `public_ids` job hasn't given a public id yet"""
  from sqlalchemy import text
  from .public_ids import TABLES
  if session is None:
    from .database import db_session as session
  missing = {}
  for table in TABLES:
    # the unique index on public_id also indexes nulls: a quick look, on any size
    if session.execute(text(f'SELECT 1 FROM "{table}" WHERE public_id IS NULL LIMIT 1')).first() is not None:
      missing[table] = True
  return missing


def check_backfilled(value):
  """The setting's check: turned on only once every row has a public id, else they'd keep their integer id"""
  if not value:
    return
  try:
    missing = rows_without_public_ids()
  except Exception as e:
    logger.warning("could not check the rows without public ids: %s", e)
    return
  if missing:
    raise ValueError(f"some rows don't have a public id yet ({', '.join(sorted(missing))}): they would keep their "
                     "integer id. Run the public_ids job first (Admin → Jobs, or `qaboard-admin jobs start public_ids`).")
