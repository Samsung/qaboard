"""
Looking commits up by their id, or by the start of it: every query on `ci_commits.hexsha` for an id that someone gives
goes through `id_filter`.

- A full id (40 hexadecimal digits, 64 in SHA-256 repositories) is an equality: never a scan, whatever the collation.
- The start of an id (at least 4 digits, like git) is a range, `hexsha >= 'abc1' AND hexsha < 'abc1g'`: it uses the same
  index. `LIKE 'abc1%'` alone doesn't, unless the database's collation is C: PostgreSQL's image defaults to another, and
  each lookup then read the whole table.
- Anything else (`<local:alice>`, the commit of runs outside git; a branch; `%`) only matches itself. As a LIKE
  pattern, its `_` and `%` were wildcards, and it matched others' commits.
"""
import re


full_id = re.compile(r'[0-9a-f]{40}|[0-9a-f]{64}')
start_of_id = re.compile(r'[0-9a-f]+')
# shorter ones are more likely the name of something else, and match many commits
MIN_LENGTH = 4


def is_full_id(commit_id) -> bool:
  return isinstance(commit_id, str) and bool(full_id.fullmatch(commit_id))


def starts_with(column, digits: str):
  """`column` starts with these lowercase hexadecimal digits, read from the column's index in any collation"""
  # The LIKE only checks what the range found: in some collations it has other strings too, e.g. with punctuation.
  # There are only digits and letters in it: no wildcards
  return (column >= digits) & (column < digits + 'g') & column.like(digits + '%')


def id_filter(column, commit_id: str):
  """A SQLAlchemy filter on a column of commit ids: this one, or those that start with it when it's the start of an id"""
  if is_full_id(commit_id) or len(commit_id) < MIN_LENGTH or not start_of_id.fullmatch(commit_id):
    return column == commit_id
  return starts_with(column, commit_id)
