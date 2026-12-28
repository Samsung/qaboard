"""
The web app's filter box, in Python: which runs a filter like "night -crash status:success" keeps.

It's a port of `filter_batch` and `match_query` (webapp/src/utils/runFilters.js), so that `qaboard.runs(url)`, the CLI and the
server keep exactly the runs the web app shows. Both are tested against tests/fixtures/filters.json: change one,
change the other.

A filter is a list of words. A run matches when its description contains every word (as a regular expression), and
none of those starting with "-". The description is the input's path, the configurations, the input's metadata, the
tuning parameters, the batch of qaboard.yaml it comes from, "fail crash status:failed" when it failed, "pending running"
when it hasn't finished, "status:success" when it succeeded, followed by "status:missed" if it misses its targets, the
platform and "id:<run id>". Everything is lowercase, and "key=value" or "key: value" count as "key:value". "id:12" is
run 12, not 123.

Numbers are compared as numbers: "wd=0" doesn't keep wd=0.05, "lr=1e-3" keeps lr=0.001, and "lr>0.01", "lr<=1e-3" work.
A value that isn't a number still matches by its start: "version=1" keeps version=1.2.3 ("wd=0.*" for the numbers too).

Python's regular expressions can take exponential time: fine on one's own machine, with one's own filter. The server
matches others' filters, so it compiles them with RE2 (`compile`, backend/backend/run_filters.py).
"""
import re
from typing import Any
from collections.abc import Callable, Iterable

from .matching import js_stringify


# compiles a regular expression, or raises re.error
Compile = Callable[[str], "re.Pattern[str]"]


def _safe_regex(token: str, compile: Compile) -> "re.Pattern[str]":
  """Filters are typed by people: an invalid regular expression matches literally, like in the web app."""
  try:
    return compile(token)
  except re.error:
    return compile(re.sub(r'\W', '.', token))


def _token_regex(token: str, compile: Compile) -> "re.Pattern[str]":
  """A word of a filter as a regular expression: "id:12" is run 12, not 123."""
  if re.fullmatch(r'id:\d+', token):
    return compile(rf'{token}(?:\D|$)')
  return _safe_regex(token, compile)


# "lr:0.001", "lr>0.001", "lr>:0.001" (from "lr>=0.001"). A key with other characters is a regular expression, like before
_NUMBER = r'[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:e[+-]?[0-9]+)?'
_ON_NUMBER = re.compile(rf'([a-z0-9_./@-]+)(:|[<>]:?)({_NUMBER})')
_IS_NUMBER = re.compile(_NUMBER)
_END_OF_VALUE = re.compile(r'[\s,}\]]')


def _number_matcher(token: str) -> Callable[[str], bool] | None:
  """The predicate of a word that says something of a number, else None"""
  parsed = _ON_NUMBER.fullmatch(token)
  if parsed is None or re.fullmatch(r'id:\d+', token):
    return None
  start, operator, text = f'{parsed[1]}:', parsed[2], parsed[3]
  wanted = float(text)

  def matches(searched: str) -> bool:
    at = searched.find(start)
    while at >= 0:
      begin = at + len(start)
      end = _END_OF_VALUE.search(searched, begin)
      value = searched[begin:end.start() if end else len(searched)]
      if _IS_NUMBER.fullmatch(value):
        number = float(value)
        if (number == wanted if operator == ':' else number < wanted if operator == '<' else number > wanted if operator == '>'
            else number <= wanted if operator == '<:' else number >= wanted):
          return True
      elif operator == ':' and value.startswith(text):
        return True
      at = searched.find(start, begin)
    return False
  return matches


def match_query(pattern: str | None, compile: Compile = re.compile) -> Callable[[str], bool]:
  """A predicate on a run's description (see `searched_text`) for a filter like the web app's filter box."""
  if pattern is None:
    return lambda searched: True
  tokens = (pattern.strip().lower()
            .replace('"', '')
            # "key=value" and "key: value" are "key:value"
            )
  tokens = re.sub(r'(=+|: )', ':', tokens)
  # Some hardware teams have pipes in register names: the web app is accommodating too
  for ext in ('sim', 'def', 'eco'):
    tokens = tokens.replace(f'.{ext}|', f'.{ext}.')
  words = tokens.split(' ')
  negative = [t[1:] for t in words if t.startswith('-') and len(t) > 1]
  positive = [t for t in words if not t.startswith('-')]
  on_numbers = [m for t in positive if (m := _number_matcher(t))]
  not_on_numbers = [m for t in negative if (m := _number_matcher(t))]
  positive = [t for t in positive if not _number_matcher(t)]
  negative = [t for t in negative if not _number_matcher(t)]
  positive_regexes = [_token_regex(t, compile) for t in positive]
  negative_ids = [_token_regex(t, compile) for t in negative if re.fullmatch(r'id:\d+', t)]
  negative = [t for t in negative if not re.fullmatch(r'id:\d+', t)]

  def matches(searched: str) -> bool:
    searched = re.sub(r'(=+|: )', ':', searched.lower()).replace('"', '')
    if any(token in searched for token in negative) or any(r.search(searched) for r in negative_ids) or any(m(searched) for m in not_on_numbers):
      return False
    if not all(m(searched) for m in on_numbers):
      return False
    # "" (from an empty filter, or spaces) matches everything, like in the web app
    return all(r.search(searched) for r in positive_regexes)
  return matches


def run_params(configurations: list[Any] | None, extra_parameters: dict[str, Any] | None) -> dict[str, Any]:
  """Every parameter of a run, as the web app shows them: the keys of its configurations' objects, then the tuning parameters."""
  params: dict[str, Any] = {}
  for c in [*(configurations or []), extra_parameters]:
    if isinstance(c, dict):
      params.update(c)
  return params


def searched_text(*, id: Any, public_id: str | None = None, test_input_path: str, platform: str | None, configurations: list[Any] | None,
                  extra_parameters: dict[str, Any] | None, test_input_metadata: dict[str, Any] | None = None,
                  batch: str | None = None, is_failed: bool = False, is_pending: bool = False, is_running: bool = False, is_missed: bool = False,
                  changes: str = '') -> str:
  """
  What a filter is matched against, for one run: the same text as the web app's `filter_batch`, so the same runs match.
  `batch` is the batch of qaboard.yaml the run comes from (`data.batch`), not the batch label. `changes`: changes_keyword().
  `is_missed`: it misses its targets (`missed`, qaboard/targets.py). It still succeeded, and failed runs only count as failed.
  """
  metadata = js_stringify(test_input_metadata) if test_input_metadata else ''
  failed = 'fail crash status:failed' if is_failed else ''
  pending = 'pending running' if is_pending else ''
  status = f"status:success{' status:missed' if is_missed else ''}" if not (is_failed or is_pending or is_running) else ''
  # JavaScript prints a missing batch as "undefined": nobody filters on it, we keep the texts identical
  batch_text = batch if batch is not None else 'undefined'
  params = js_stringify(run_params(configurations, extra_parameters))
  # the public id (backend/public_ids.py) before the integer id: links with id:<id>$ keep matching
  ids = f"id:{public_id} id:{id}" if public_id else f"id:{id}"
  return f"{test_input_path} {js_stringify(configurations)} {metadata} {params} {batch_text} {failed} {pending} {status} {platform} {ids}{changes}"


def changes_keyword(data: dict[str, Any]) -> str:
  """Runs that recorded their local changes (qaboard/local_changes.py): changes:local, changes:none or changes:unknown"""
  changes = data.get('local_changes') if isinstance(data.get('local_changes'), dict) else None
  dirty = changes.get('dirty') if changes is not None else data.get('dirty')
  if dirty is True:
    return ' changes:local'
  if dirty is False:
    return ' changes:none'
  return ' changes:unknown' if changes is not None else ''


def searched_text_of(output: dict[str, Any]) -> str:
  """`searched_text` for a run as the API gives it (an "output" of /api/v1/commit/<id>)."""
  data: dict[str, Any] = output['data'] if isinstance(output.get('data'), dict) else {}
  extra_parameters: dict[str, Any] = output.get('extra_parameters') or {}
  # runs can send their effective parameters, the web app shows them over the tuning parameters
  if isinstance(data.get('params'), dict):
    extra_parameters = {**extra_parameters, **data['params']}
  return searched_text(
    id=output.get('id'),
    public_id=output.get('public_id'),
    test_input_path=str(output.get('test_input_path', '')),
    platform=output.get('platform'),
    configurations=output.get('configurations'),
    extra_parameters=extra_parameters,
    test_input_metadata=output.get('test_input_metadata'),
    batch=data.get('batch'),
    is_failed=bool(output.get('is_failed')),
    is_pending=bool(output.get('is_pending')),
    is_running=bool(output.get('is_running')),
    is_missed=bool(output.get('missed')),
    changes=changes_keyword(data),
  )


def filter_runs(pattern: str | None, outputs: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
  """The runs (as the API gives them) a filter keeps, in order."""
  if not pattern or not pattern.strip():
    return list(outputs)
  matches = match_query(pattern)
  return [o for o in outputs if matches(searched_text_of(o))]
