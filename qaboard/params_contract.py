"""
The parameters a project describes for the tuning form: its entrypoint's optional `params(context)` hook (ADR-001).

`qa batch BATCH --params` lists the batch's tests, groups them by configuration, calls `params(context)` once per
configuration with the context of its first test, and prints what the hook answers, checked:

  {"version": 1, "available": true,
   "configurations": [{"configs": [...], "tests": 40, "params": [{"key", "type", "value", ...}], "error"?: "..."}],
   "warnings": [...]}

The answer is a menu for the web app's form only: runs never read it, and `qa batch` runs as before.
Structural changes the person made (e.g. another version of a block) reach the hook in `context.params`, like tuning
values reach `run()`. The web app reads the same answer: webapp/src/components/tuning/params.js.
"""
from __future__ import annotations

import copy
import json
import logging
import math
from typing import Any, Callable, Iterable

from qaboard import ui

logger = logging.getLogger(__name__)

# The format of the contract. A project may send a later one: we read the fields we know.
VERSION = 1
# The optimizer's words (optimize_config.js), plus Bool and String which it can't search
TYPES = ('Integer', 'Real', 'Bool', 'String', 'Categorical')
# Optional fields, and what each must be
OPTIONAL: dict[str, Callable[[Any], bool]] = {
  'min': lambda v: _is_number(v),
  'max': lambda v: _is_number(v),
  'categories': lambda v: isinstance(v, list),
  'shape': lambda v: isinstance(v, list) and all(isinstance(n, int) and not isinstance(n, bool) and n >= 0 for n in v),
  'default': lambda v: True,
  'description': lambda v: isinstance(v, str),
  'path': lambda v: isinstance(v, list) and all(isinstance(p, str) for p in v),
  'source': lambda v: isinstance(v, dict) and all(isinstance(v.get(k, ''), str) for k in ('path', 'comment')),
  'structural': lambda v: isinstance(v, bool),
  'readonly': lambda v: isinstance(v, bool),
}
# At most that many parameters per configuration: the form stays usable, the answer small
MAX_PARAMS = 20_000


def _is_number(v: Any) -> bool:
  return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def check_answer(answer: Any) -> tuple[list[dict], list[str]]:
  """
  The parameters of a hook's answer that follow the contract, and why the others were left out.
  A parameter needs `key`, `type` and `value`; an optional field of the wrong kind is dropped, not the parameter.
  """
  if not isinstance(answer, dict):
    return [], [f"params() must return a dict like {{\"version\": {VERSION}, \"params\": [...]}}, not a {type(answer).__name__}."]
  warnings = []
  version = answer.get('version')
  if not isinstance(version, int) or isinstance(version, bool):
    warnings.append(f"params() returned no \"version\": read as version {VERSION}.")
  elif version > VERSION:
    warnings.append(f"params() returned version {version}: this qa knows version {VERSION}, and reads the fields it knows.")
  params = answer.get('params')
  if not isinstance(params, list):
    return [], [*warnings, "params() must return the parameters as a list, under \"params\"."]
  checked: list[dict] = []
  seen: set[str] = set()
  for index, param in enumerate(params):
    if len(checked) >= MAX_PARAMS:
      warnings.append(f"params() returned more than {MAX_PARAMS} parameters: the others are left out.")
      break
    if not isinstance(param, dict):
      warnings.append(f"params()[{index}] is not a dict: left out.")
      continue
    key = param.get('key')
    if not isinstance(key, str) or not key:
      warnings.append(f"params()[{index}] has no \"key\": left out.")
      continue
    if key in seen:
      warnings.append(f"{key} is listed twice: the first is kept.")
      continue
    if param.get('type') not in TYPES:
      warnings.append(f"{key}: \"type\" must be one of {', '.join(TYPES)}, not {param.get('type')!r}: left out.")
      continue
    if 'value' not in param:
      warnings.append(f"{key} has no \"value\": left out.")
      continue
    kept = {'key': key, 'type': param['type'], 'value': param['value']}
    for field, valid in OPTIONAL.items():
      if field not in param:
        continue
      if valid(param[field]):
        kept[field] = param[field]
      else:
        warnings.append(f"{key}: \"{field}\" is not valid ({param[field]!r}): ignored.")
    try:
      json.dumps(kept)
    except (TypeError, ValueError) as e:
      warnings.append(f"{key}: its values can't be sent as JSON ({e}): left out.")
      continue
    seen.add(key)
    checked.append(kept)
  return checked, warnings


def group_by_configuration(contexts: Iterable[Any]) -> list[tuple[Any, int]]:
  """[(the first test's context, how many tests)] for each configuration of the tests, in the order they come."""
  groups: dict[str, list] = {}
  for context in contexts:
    key = json.dumps(context.configurations, sort_keys=True, default=str)
    if key in groups:
      groups[key][1] += 1
    else:
      groups[key] = [context, 1]
  return [(context, count) for context, count in groups.values()]


def describe(contexts: Iterable[Any], hook: Callable | None, changes: dict | None = None) -> dict:
  """
  What `qa batch --params` prints, from the tests' run contexts and the entrypoint's `params` (None without one).
  `changes`: the structural changes the person made in the form, given to the hook in `context.params`.
  """
  if hook is None:
    return {"version": VERSION, "available": False, "configurations": [], "warnings": []}
  configurations, warnings = [], []
  for context, tests in group_by_configuration(contexts):
    context = copy.copy(context)
    context.extra_parameters = {**(context.extra_parameters or {}), **(changes or {})}
    described: dict[str, Any] = {"configs": context.configurations, "tests": tests}
    try:
      answer = hook(context)
    except Exception as e:
      logger.debug("params() raised for %s", context.configurations, exc_info=True)
      described.update(params=[], error=f"params() raised {type(e).__name__}: {e}")
      configurations.append(described)
      continue
    params, problems = check_answer(answer)
    described["params"] = params
    warnings.extend(p for p in problems if p not in warnings)
    configurations.append(described)
  return {"version": VERSION, "available": True, "configurations": configurations, "warnings": warnings}


def parse_changes(text: str | None) -> dict:
  """`--params-changes`: a JSON object of parameter values, e.g. '{"denoise.__Version__": "1.2.0"}'."""
  if not text:
    return {}
  try:
    changes = json.loads(text)
  except ValueError as e:
    raise ValueError(f"--params-changes must be a JSON object: {e}") from e
  if not isinstance(changes, dict):
    raise ValueError("--params-changes must be a JSON object, like '{\"block.version\": \"1.2.0\"}'.")
  return changes


class TunedParameters:
  """
  Tuning parameters go only to the tests that have them: a parameter the project describes for some configurations
  of the batch is left out of the runs of the others, which run without it (ADR-001). Parameters the project
  describes nowhere go to every test, since its code may still read them. Where params() fails, tests get them all.
  `params()` is called once per configuration, and again with a combination's structural values (e.g. a block's
  version), which can add or remove parameters.
  """
  def __init__(self, contexts: Iterable[Any], hook: Callable):
    self.hook = hook
    self.answers: dict[str, tuple[set, set] | None] = {}
    self.known: set = set()
    for context, _ in group_by_configuration(contexts):
      self.described(context, {})

  def described(self, context: Any, changes: dict) -> tuple[set, set] | None:
    """(the keys params() describes for this context's configuration, those that are structural), or None if it failed"""
    cache_key = json.dumps([context.configurations, changes], sort_keys=True, default=str)
    if cache_key not in self.answers:
      configuration = describe([context], self.hook, changes)["configurations"][0]
      if configuration.get("error"):
        ui.warning(f"Tuning parameters go to every test of {context.configurations}: {configuration['error']}")
        self.answers[cache_key] = None
      else:
        params = configuration["params"]
        keys = {p["key"] for p in params}
        self.known |= keys
        self.answers[cache_key] = (keys, {p["key"] for p in params if p.get("structural")})
    return self.answers[cache_key]

  def kept(self, context: Any, params: dict) -> dict:
    """The parameters of a combination that this test's run gets"""
    described = self.described(context, {})
    if described is None:
      return params
    changes = {key: params[key] for key in sorted(described[1]) if key in params}
    if changes:
      described = self.described(context, changes)
      if described is None:
        return params
    return {key: value for key, value in params.items() if key in described[0] or key not in self.known}
