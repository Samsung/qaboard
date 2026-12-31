"""
Public ids (`<table>.public_id`): what URLs and API answers use instead of the integer primary key, which tells how
many runs, batches, users... the whole server has and how fast it grows, and invites probing the ids around one's own.
Integer ids stay the primary keys, and what foreign keys and joins use. Design and what's left: docs/design/public-ids.md.

- 16 characters of lowercase base32 (a-z, 2-7): 80 random bits from `secrets`, never only digits, so that a path
  segment or a filter token is a public id or an integer id, never both. Defined in qaboard/public_ids.py, shared with
  `qa`: it chooses the public id of the runs it creates, the server checks it (api/outputs.py `requested_public_id`).
- Given to new rows when they're created (`public_id_column()`'s default). Rows created before have none until the
  `public_ids` job gives them one (jobs/public_ids.py): until then they keep using their integer id.
- Requests accept both (`<ref:...>` in routes, `find()`, `ref_filter()`): old links, bookmarks and older `qa` clients
  send integers. Answers send `public_id` next to `id`; links use `ref_of()`. Access checks remain the protection: a
  public id only makes ids hard to guess and says nothing about counts.
"""
import functools
import inspect
import re
from typing import Optional, Tuple, Union

from werkzeug.routing import BaseConverter

# The format, and the generator: shared with `qa`, which chooses the public id of the runs it creates (POST /api/v1/output/)
from qaboard.public_ids import LENGTH, PATTERN, new_public_id, is_public_id  # noqa: F401 (used across the backend)

INTEGER = re.compile(r'[0-9]{1,18}')
# ids are PostgreSQL integers: larger ones would be a database error, they're just not found
MAX_ID = 2**31 - 1

# The tables whose rows have a public id, in the order the backfill job gives them one (jobs/public_ids.py). Migrations
# a7c3e5f1b9d2 (outputs), c8e2a4f6b1d3 (the others) and a6c8e0f2b4d6 (annotation sets and annotations, created with them) added their column
# and unique index ix_<table>_public_id.
TABLES = (
  'outputs', 'batches', 'test_inputs', 'milestones', 'collections', 'users', 'groups', 'role_grants', 'access_requests',
  'tokens', 'user_sessions', 'user_identities', 'oauth_grants', 'jobs', 'exports', 'buckets', 'storage_quotas',
  'quota_requests', 'audit_events', 'annotation_sets', 'annotations',
)


def parse_ref(value: Union[int, str, None]) -> Optional[Tuple[str, Union[int, str]]]:
  """('id', 123) or ('public_id', 'abc...'), or None if it's neither"""
  if isinstance(value, bool):
    return None
  if isinstance(value, int):
    return ('id', value) if 0 <= value <= MAX_ID else None
  if not isinstance(value, str):
    return None
  value = value.strip()
  if INTEGER.fullmatch(value):
    return ('id', int(value)) if int(value) <= MAX_ID else None
  if is_public_id(value):
    return 'public_id', value
  return None


def ref_filter(model, value):
  """The SQLAlchemy condition that finds a row of `model` by its integer or public id, or None if `value` is neither"""
  parsed = parse_ref(value)
  if parsed is None:
    return None
  kind, parsed_value = parsed
  return (model.id if kind == 'id' else model.public_id) == parsed_value


def public_id_column():
  """
  A model's `public_id`: nullable (rows from before have none until the job gives them one), its unique index is
  ix_<table>_public_id. Add the table to TABLES, and to a migration (a7c3e5f1b9d2 is the example to follow).
  """
  from sqlalchemy import String
  from sqlalchemy.orm import mapped_column
  return mapped_column(String(32), default=new_public_id, nullable=True, unique=True, index=True)


def find(model, ref, query=None):
  """The row of `model` whose integer or public id is `ref`, or None (also when `ref` is neither)"""
  condition = ref_filter(model, ref)
  if condition is None:
    return None
  return (query if query is not None else model.query).filter(condition).one_or_none()


def id_of(model, ref) -> Optional[int]:
  """
  The integer id of the row of `model` whose integer or public id is `ref`, for code that goes on with integer ids
  (raw SQL): None if `ref` is a public id no row has, or neither kind. Integer ids are returned as they are.
  """
  parsed = parse_ref(ref)
  if parsed is None:
    return None
  kind, value = parsed
  if kind == 'id':
    return int(value)
  found = model.query.with_entities(model.id).filter(model.public_id == value).first()
  return found[0] if found is not None else None


def ids_of(model, refs) -> dict:
  """{ref: id_of(model, ref)} of many refs, in one query"""
  parsed = {ref: parse_ref(ref) for ref in refs}
  asked = {value for kind, value in (p for p in parsed.values() if p is not None) if kind != 'id'}
  found = dict(model.query.with_entities(model.public_id, model.id).filter(model.public_id.in_(asked)).all()) if asked else {}
  return {ref: None if p is None else int(p[1]) if p[0] == 'id' else found.get(p[1]) for ref, p in parsed.items()}


# What `resolves` gives views for a public id that no row has: ids start at 1, nothing is found
MISSING = 0


def resolves(model, *names: str):
  """
  A view's decorator, below @app.route and the access checks: its `names` arguments (<ref:...> in the route: an
  integer or a public id) become the integer ids of `model`'s rows, MISSING for public ids no row has. For views
  written around integer ids: they find rows by id as before, answer 404 for MISSING as for any other id.
  """
  def decorator(view):
    signature = inspect.signature(view)
    @functools.wraps(view)
    def wrapper(*args, **kwargs):
      bound = signature.bind(*args, **kwargs)
      for name in names:
        found = id_of(model, bound.arguments[name])
        bound.arguments[name] = MISSING if found is None else found
      return view(*bound.args, **bound.kwargs)
    return wrapper
  return decorator


def ref_of(row) -> Union[int, str, None]:
  """How to refer to a row in URLs: its public id, else (rows from before public ids) its integer id"""
  if row is None:
    return None
  if isinstance(row, dict):
    return row.get('public_id') or row.get('id')
  return getattr(row, 'public_id', None) or row.id


# Commits are named by their project and sha (they have no public id): `group/project@<sha>` where pages and
# filters named them by their integer id (the activity and storage pages' groups). Integer ids are still taken.
def commit_key(project_id: str, hexsha: str) -> str:
  return f"{project_id}@{hexsha}"


def commit_id_of(value) -> Optional[int]:
  """The integer id of the commit named by `commit_key()` or by its integer id, None if it's neither (or unknown)"""
  if isinstance(value, str) and '@' in value:
    project_id, hexsha = value.rsplit('@', 1)
    from sqlalchemy import text
    from .database import db_session
    found = db_session.execute(text("SELECT id FROM ci_commits WHERE project_id = :project AND hexsha = :hexsha"),
                               {"project": project_id, "hexsha": hexsha}).first()
    return found[0] if found is not None else MISSING
  parsed = parse_ref(value)
  return int(parsed[1]) if parsed is not None and parsed[0] == 'id' else None


class RefConverter(BaseConverter):
  """URL segments that are an integer id or a public id: <ref:batch_id>. Integers are given to the view as int."""
  regex = r'(?:[0-9]{1,18}|[a-z2-7]{%d})' % LENGTH

  def to_python(self, value):
    return int(value) if value.isdigit() else value

  def to_url(self, value):
    return str(value)
