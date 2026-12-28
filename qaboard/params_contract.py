"""
The parameters a project describes for the tuning form: its entrypoint's optional `params(context)` hook
(website/docs/tuning-from-the-webapp.mdx).

`qa batch BATCH --params` lists the batch's tests, groups them by configuration, calls `params(context)` once per
configuration with the context of its first test, and prints what the hook answers, checked:

  {"version": 1, "available": true,
   "configurations": [{"configs": [...], "tests": 40, "params": [{"key", "type", "value", ...}], "error"?: "..."}],
   "warnings": [...]}

Projects without the hook see no difference. With it, the answer is a menu for the web app's form, and `qa batch` with a
tuning search also asks it which tests have which parameters (TunedParameters). `run()` never gets the answer.
Structural changes the person made (e.g. another version of a block) reach the hook in `context.params`, like tuning
values reach `run()`. The web app reads the same answer: webapp/src/components/tuning/params.js.
"""
from __future__ import annotations

import ast
import copy
import itertools
import json
import logging
import math
import re
from typing import Any, Callable, Iterable

from qaboard import ui
from qaboard.json_output import stdout_to_stderr

logger = logging.getLogger(__name__)

# The format of the contract. A project may send a later one: we read the fields we know. The server's answers are kept
# by it (backend/api/tuning_params.py): bump it when what `qa batch --params` lists changes.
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
# What `qa batch --params` may print, at most: a menu for a form (a real project's is 3 MB)
MAX_ANSWER_BYTES = 8 * 1024 * 1024


def _is_number(v: Any) -> bool:
  return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def check_answer(answer: Any) -> tuple[list[dict], list[str]]:
  """
  The parameters of a hook's answer that follow the contract, and why the others were left out.
  A parameter needs `key`, `type` and `value`; an optional field of the wrong kind is dropped, not the parameter.
  A field sent as null is one the project doesn't provide: it is dropped silently.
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
      # A project that writes every key sends null for what it
      # doesn't provide: that is the same as not sending the field, not a wrong value.
      if param.get(field) is None:
        continue
      if valid(param[field]):
        kept[field] = param[field]
      else:
        warnings.append(f"{key}: \"{field}\" is not valid ({param[field]!r}): ignored.")
    try:
      # NaN and Infinity aren't JSON: a browser would refuse the whole answer
      json.dumps(kept, allow_nan=False)
    except (TypeError, ValueError) as e:
      warnings.append(f"{key}: its values can't be sent as JSON ({e}): left out.")
      continue
    seen.add(key)
    checked.append(kept)
  return checked, warnings


def has_params_hook(source: str | None) -> bool:
  """
  Whether an entrypoint's source defines or imports `params` at its top level (not with `import *`). Read without
  running it: the server and agents only run a project's code for its parameters when it describes some.
  """
  if not source:
    return False
  try:
    statements: list[ast.AST] = list(ast.parse(source).body)
  except (SyntaxError, ValueError, RecursionError):  # written for another version of Python
    return re.search(r'^(async\s+)?def params\(|^from .* import.*\bparams\b', source, re.MULTILINE) is not None
  while statements:
    node = statements.pop()
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
      if node.name == 'params':
        return True
      continue  # what's inside isn't the module's
    if isinstance(node, (ast.Import, ast.ImportFrom)) and any((alias.asname or alias.name) == 'params' for alias in node.names):
      return True
    if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None:
      targets = node.targets if isinstance(node, ast.Assign) else [node.target]
      if any(isinstance(name, ast.Name) and name.id == 'params' and isinstance(name.ctx, ast.Store) for target in targets for name in ast.walk(target)):
        return True
    statements.extend(ast.iter_child_nodes(node))  # if, try, with...
  return False


def check_description(answer: Any) -> dict:
  """
  What `qa batch --params` printed, for the server to keep and send to the form: checked again, since it comes from
  the project's environment (its own version of `qa`, or an agent's machine). Raises ValueError when it isn't one.
  """
  if not isinstance(answer, dict) or not isinstance(answer.get('configurations'), list):
    raise ValueError("not a description of parameters")
  warnings = [w for w in answer.get('warnings') or [] if isinstance(w, str)] if isinstance(answer.get('warnings'), list) else []
  if answer.get('available') is not True:
    return {"version": VERSION, "available": False, "configurations": [], "warnings": warnings}
  configurations = []
  for described in answer['configurations']:
    if not isinstance(described, dict):
      raise ValueError("a configuration is not an object")
    params, problems = check_answer({"version": VERSION, "params": described.get('params')})
    warnings.extend(p for p in problems if p not in warnings)
    tests, configs = described.get('tests'), described.get('configs')
    configurations.append({
      # (configurations hold what the batch files say: NaN too)
      "configs": json.loads(json.dumps(configs), parse_constant=str) if isinstance(configs, list) else [],
      "tests": tests if isinstance(tests, int) and not isinstance(tests, bool) and tests >= 0 else 0,
      "params": params, **({"error": str(described['error'])} if described.get('error') else {}),
    })
  return {"version": VERSION, "available": True, "configurations": configurations, "warnings": warnings}


def read_description(returncode: int, stdout: str, stderr: str) -> dict:
  """
  What a `qa batch --params` process answered (check_description). Raises ValueError with what to tell people when it
  failed. Both who runs it use it: the server (backend/api/tuning_params.py) and agents (qaboard/agent.py).
  """
  if returncode == 0:
    try:
      return check_description(json.loads(stdout))
    except (ValueError, RecursionError):
      raise ValueError("The project's qa is too old for `qa batch --params`, or its code prints something else on stdout: "
                       "upgrade qaboard where its batches run.") from None
  # `qa` ends with "Error: <message>" for errors it understands
  errors = re.findall(r'^Error: (.*)$', stderr, re.MULTILINE)
  raise ValueError(errors[-1] if errors else stderr[-5000:].strip() or stdout[-5000:].strip() or f"`qa batch --params` failed with exit code {returncode}.")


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


def ask(context: Any, hook: Callable, changes: dict | None = None) -> tuple[dict, list[str], set[str]]:
  """
  What the hook says of one configuration, from a test's context: ({"configs", "params", "error"?}, what is wrong with
  its answer, every key it lists, also those left out). The hook gets a copy: what it changes doesn't reach the runs.
  """
  context = copy.copy(context)
  context.configurations = copy.deepcopy(context.configurations)
  context.extra_parameters = {**copy.deepcopy(context.extra_parameters or {}), **(changes or {})}
  described: dict[str, Any] = {"configs": copy.deepcopy(context.configurations), "params": []}
  try:
    answer = hook(context)
  except (Exception, SystemExit) as e:
    logger.debug("params() raised for %s", described["configs"], exc_info=True)
    return {**described, "error": f"params() raised {type(e).__name__}: {e}"}, [], set()
  params, problems = check_answer(answer)
  if not isinstance(answer, dict) or not isinstance(answer.get('params'), list):
    return {**described, "error": problems[-1]}, problems[:-1], set()
  keys = {p['key'] for p in answer['params'] if isinstance(p, dict) and isinstance(p.get('key'), str)}
  return {**described, "params": params}, problems, keys


def describe(contexts: Iterable[Any], hook: Callable | None, changes: dict | None = None) -> dict:
  """
  What `qa batch --params` prints, from the tests' run contexts and the entrypoint's `params` (None without one).
  `changes`: the structural changes the person made in the form, given to the hook in `context.params`.
  """
  if hook is None:
    return {"version": VERSION, "available": False, "configurations": [], "warnings": []}
  configurations, warnings = [], []
  for context, tests in group_by_configuration(contexts):
    described, problems, _ = ask(context, hook, changes)
    warnings.extend(p for p in problems if p not in warnings)
    configurations.append({**described, "tests": tests})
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
    raise ValueError("--params-changes must be a JSON object, like '{\"block.__Version__\": \"1.2.0\"}'.")
  return changes


class TunedParameters:
  """
  Tuning parameters go only to the tests that have them: a parameter the project describes for some configurations
  of the batch is left out of the runs of the others, which run without it. Parameters the project
  describes nowhere go to every test, since its code may still read them. Where params() fails, tests get them all.
  `params()` is called once per configuration, and again with each combination of the structural values (e.g. a block's
  version) of `searches`, [{parameter: [values]}], since they add or remove parameters. All of them before the first
  run: what a test gets can't depend on the tests before it.
  """
  def __init__(self, contexts: Iterable[Any], hook: Callable, searches: Iterable[dict[str, list]] = ()):
    self.hook = hook
    # {configuration and structural values: (the keys described, those that are structural), None if params() failed}
    self.answers: dict[str, tuple[set, set] | None] = {}
    self.known: set = set()
    self.told: set = set()
    # the hook gets each configuration's first test, as it was: `qa batch` puts each combination in its tests' contexts
    self.contexts = {self._key(context): copy.copy(context) for context, _ in group_by_configuration(contexts)}
    searches = list(searches) or [{}]
    for context in self.contexts.values():
      for search in searches:
        self._learn(context, search, {})

  @staticmethod
  def _key(context: Any) -> str:
    return json.dumps(context.configurations, sort_keys=True, default=str)

  def _learn(self, context: Any, search: dict[str, list], changes: dict) -> None:
    answer = self._answer(context, changes)
    # (a structural value may add structural parameters)
    found = sorted(key for key in answer[1] if key in search and key not in changes) if answer else []
    if found:
      for values in itertools.product(*(search[key] for key in found)):
        self._learn(context, search, {**changes, **dict(zip(found, values))})

  def _answer(self, context: Any, changes: dict) -> tuple[set, set] | None:
    cache_key = json.dumps([context.configurations, changes], sort_keys=True, default=str)
    if cache_key not in self.answers:
      with stdout_to_stderr():  # `qa batch --list` prints JSON
        described, problems, keys = ask(self.contexts.get(self._key(context), context), self.hook, changes)
      for problem in problems:
        self._tell(problem)
      if described.get("error"):
        self._tell(f"Tuning parameters go to every test of {context.configurations}: {described['error']}")
        self.answers[cache_key] = None
      else:
        self.known |= keys
        self.answers[cache_key] = (keys, {p["key"] for p in described["params"] if p.get("structural")})
    return self.answers[cache_key]

  def _tell(self, warning: str) -> None:
    if warning not in self.told:
      self.told.add(warning)
      ui.warning(warning)

  def kept(self, context: Any, params: dict) -> dict:
    """The parameters of a combination that this test's run gets"""
    changes: dict = {}
    while True:
      answer = self._answer(context, changes)
      if answer is None:
        return params
      found = {key: params[key] for key in answer[1] if key in params and key not in changes}
      if not found:
        break
      changes = {**changes, **found}
    left_out = [key for key in params if key in self.known and key not in answer[0]]
    if left_out:
      self._tell(f"{', '.join(left_out)}: not given to the tests of {context.configurations}{f' with {changes}' if changes else ''}, "
                 "whose params() doesn't describe them.")
    return {key: value for key, value in params.items() if key not in left_out}
