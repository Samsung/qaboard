"""
Public ids of runs (`outputs.public_id`): what URLs and API answers use instead of the integer primary key, which
tells how many runs the whole server has and how fast it grows, and invites probing the ids around one's own.
Design and what's left: docs/design/public-ids.md.

- 16 characters of lowercase base32 (a-z, 2-7): 80 random bits from `secrets`, never only digits, so that a path
  segment or a filter token is a public id or an integer id, never both.
- Given to new runs when they're created (the model's default). Runs created before have none until the
  `public_ids` job gives them one (jobs/public_ids.py): until then they keep using their integer id.
- Requests accept both: old links, bookmarks and older `qa` clients send integers. Access checks remain the
  protection: a public id only makes ids hard to guess and says nothing about counts.
"""
import base64
import re
import secrets
from typing import Optional, Tuple, Union

from werkzeug.routing import BaseConverter

LENGTH = 16
PATTERN = re.compile(r'[a-z2-7]{%d}' % LENGTH)
INTEGER = re.compile(r'[0-9]{1,18}')
# ids are PostgreSQL integers: larger ones would be a database error, they're just not found
MAX_ID = 2**31 - 1


def new_public_id() -> str:
  while True:
    value = base64.b32encode(secrets.token_bytes(10)).decode().lower()
    # 2e-12 of them are only digits: they'd read as integer ids
    if not value.isdigit():
      return value


def is_public_id(value) -> bool:
  return isinstance(value, str) and PATTERN.fullmatch(value) is not None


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


def ref_of(row) -> Union[int, str]:
  """How to refer to a row in URLs: its public id, else (rows from before public ids) its integer id"""
  return getattr(row, 'public_id', None) or row.id


class RefConverter(BaseConverter):
  """URL segments that are an integer id or a public id: <ref:output_id>. Integers are given to the view as int."""
  regex = r'(?:[0-9]{1,18}|[a-z2-7]{%d})' % LENGTH

  def to_python(self, value):
    return int(value) if value.isdigit() else value

  def to_url(self, value):
    return str(value)
