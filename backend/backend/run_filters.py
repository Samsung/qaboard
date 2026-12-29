"""
The web app's filter box, on the server: qaboard/filters.py with RE2's regular expressions.

Anyone who can read a project filters its runs, and each word of a filter is a regular expression. RE2 matches in a time
linear in the text, whatever the expression; Python's `re` can take forever on a few characters. RE2 has no lookarounds
nor backreferences. The filters the web app writes end with "(?![0-9a-z])", which we translate. We refuse the others
(FilterError, a 400: see `create_app`'s error handlers): matching them as text would keep other runs than the web app
shows, and people move and export the runs they filter.
"""
import re

import re2
from qaboard import filters

# Filters that list the ids of a batch's runs are long
MAX_LENGTH = 100_000
MAX_WORDS = 200

_options = re2.Options()
_options.log_errors = False
# "not followed by one of those characters", at the end
_not_followed_by = re.compile(r'\(\?!(\\d|\\w|\[[^\]\[\\^]+\])\)$')


class FilterError(ValueError):
  """A filter the server doesn't match. The message is for people."""


def _negated(characters):
  return characters.upper() if characters.startswith('\\') else f'[^{characters[1:]}'


def compile_linear(expression):
  """re.compile with RE2: raises re.error when the expression isn't valid, FilterError when only RE2 doesn't take it"""
  translated = _not_followed_by.sub(lambda m: f'(?:{_negated(m[1])}|$)', expression)
  try:
    return re2.compile(translated, _options)
  except re2.error as e:
    re.compile(expression)
    raise FilterError(
      f"The server can't use this regular expression in a filter: {expression[:100]}. "
      "Lookaheads, lookbehinds and backreferences aren't supported, nor very large expressions.") from e


def match_query(pattern):
  """A predicate on a run's description (qaboard.filters.searched_text)"""
  if pattern and (len(pattern) > MAX_LENGTH or len(pattern.split()) > MAX_WORDS):
    raise FilterError(f"This filter is too long: at most {MAX_WORDS} words and {MAX_LENGTH} characters.")
  return filters.match_query(pattern, compile=compile_linear)
