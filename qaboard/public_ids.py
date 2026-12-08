"""
Public ids: what URLs and API answers name runs (and other objects) by, instead of their integer id. The one
definition, shared by `qa` (which chooses the public id of the runs it creates) and the server
(backend/backend/public_ids.py, which checks those it's sent and gives one to the other rows). Design:
docs/design/public-ids.md.

16 characters of lowercase base32 (a-z, 2-7): 80 random bits from `secrets`, never only digits, so that a path segment
or a filter token is a public id or an integer id, never both.

Programs and the server import it alone: the standard library only.
"""
import base64
import re
import secrets

LENGTH = 16
PATTERN = re.compile(r'[a-z2-7]{%d}' % LENGTH)


def new_public_id() -> str:
  """A new random public id"""
  while True:
    value = base64.b32encode(secrets.token_bytes(10)).decode().lower()
    # 2e-12 of them are only digits: they'd read as integer ids
    if not value.isdigit():
      return value


def is_public_id(value) -> bool:
  """Whether `value` is a public id: 16 characters of a-z and 2-7, not only digits"""
  return isinstance(value, str) and PATTERN.fullmatch(value) is not None and not value.isdigit()
