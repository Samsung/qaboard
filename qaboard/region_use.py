"""
A run about a region of its input (RunContext.annotation) whose code never reads the region measures the whole input, under
the region's name: `qa run` watches what run() and postprocess() read of their context, to say it (qaboard/qa.py).

Never a false alarm, as wrong warnings hide the right ones: `not_read()` is True only when we know that the code couldn't get
the region. It isn't when the code:
- reads `context.annotation`, or only mentions it (`.annotation`, or the parameter `input_region`): code that runs in another process, or that reads it for some inputs
  only. Not `context.annotations`, all those of the input: it doesn't say which one the run is about;
- may pass it on: it uses `context.extra_parameters` for something else than the names it asks for (`context.extra_parameters["threshold"]`), e.g. to
  write a command line, or takes the whole context (`context.obj`, a copy). `context.params` and `configs` don't have the region.
We don't replace the parameters by objects that know who reads them: projects save them as YAML, compare their type...
What we can't see is a program that reads the run's run.json by itself: reading `context.annotation` in run() is then enough.
"""
import ast
import json
import linecache
import re
import sys
import sysconfig
from pathlib import Path
from typing import Any, TypeGuard

from .matching import INPUT_REGION, is_interval, is_region
from .run import RunContext
from .words import plural

PARAMETERS = {'extra_parameters'}
# everything about the run at once
WHOLE = {'obj', 'asdict', 'click_context', '__dict__', '__getstate__', '__reduce_ex__', '__deepcopy__'}
# they see all the variables of a function
SEES_VARIABLES = {'locals', 'vars', 'eval', 'exec'}
NAMES_IT = re.compile(rf'''\.annotation\b|["']annotation["']|{INPUT_REGION}''')


class WatchedContext(RunContext):
  """The context of a run about a region. It notes what the project's code reads, not what qaboard does"""
  _region_use: dict[str, Any]

  def __getattribute__(self, name):
    if name == 'annotation' or name in PARAMETERS or name in WHOLE:
      caller = sys._getframe(1)
      # (a copy being made doesn't have it yet)
      use = object.__getattribute__(self, '__dict__').get('_region_use')
      if use is not None and not str(caller.f_globals.get('__name__')).startswith('qaboard.'):
        if name in PARAMETERS:
          use['functions'].add((caller.f_code.co_filename, caller.f_code.co_name, caller.f_code.co_firstlineno))
        else:
          use['maybe'] = True
    return super().__getattribute__(name)


def watch(run_context: RunContext) -> None:
  """From now on, notes what the project's code reads of a run about a region"""
  if type(run_context) is RunContext and is_region(run_context.extra_parameters.get(INPUT_REGION)):
    run_context.__dict__['_region_use'] = {'maybe': False, 'functions': set()}
    run_context.__class__ = WatchedContext


def is_watched(run_context) -> TypeGuard[WatchedContext]:
  return isinstance(run_context, WatchedContext)


def not_read(run_context: RunContext, entrypoint=None) -> bool:
  """
  Whether the run is about a region that its code didn't read, once it ended. `entrypoint`: the project's module, as it isn't
  among those Python lists
  """
  if not is_watched(run_context):
    return False
  use = run_context._region_use
  return not use['maybe'] and all(asks_by_name(*function) for function in use['functions']) and not is_named(entrypoint)


def is_named(entrypoint=None) -> bool:
  """Whether the code of the project that was imported names the region: `context.annotation`, `getattr(context, "annotation")`, or `input_region`"""
  ours, standard = Path(__file__).parent, Path(sysconfig.get_path('stdlib'))
  for module in [entrypoint, *list(sys.modules.values())]:
    path = getattr(module, '__file__', None)
    if not isinstance(path, str) or not path.endswith('.py'):
      continue
    parents = Path(path).parents
    if module is not entrypoint and (ours in parents or standard in parents or any(p.name in ('site-packages', 'dist-packages') for p in parents)):
      continue
    try:
      if NAMES_IT.search(Path(path).read_text(encoding='utf-8', errors='replace')):
        return True
    except OSError:
      return True  # we can't tell
  return False


def asks_by_name(filename: str, name: str, first_line: int) -> bool:
  """
  Whether all a function does with the parameters is asking for some by their name, other than the region's: `context.extra_parameters["x"]`,
  `.get("x")`, `"x" in context.extra_parameters`, also from a variable: `params = context.extra_parameters`. False when we can't tell
  """
  try:
    tree = ast.parse(''.join(linecache.getlines(filename)))
  except (SyntaxError, ValueError):
    return False
  functions = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
               and min([node.lineno, *(d.lineno for d in node.decorator_list)]) == first_line]
  if len(functions) != 1:
    return False
  nodes = list(ast.walk(functions[0]))
  parents = {child: node for node in nodes for child in ast.iter_child_nodes(node)}
  names = [node for node in nodes if isinstance(node, ast.Name)]
  shared = {name for node in nodes if isinstance(node, (ast.Global, ast.Nonlocal)) for name in node.names}
  if any(node.id in SEES_VARIABLES for node in names):
    return False

  def is_name(node) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value != INPUT_REGION

  def by_name(node) -> bool:
    parent = parents.get(node)
    if isinstance(parent, ast.Subscript):
      return parent.value is node and is_name(parent.slice) and isinstance(parent.ctx, ast.Load)
    if isinstance(parent, ast.Attribute) and parent.attr == 'get':
      call = parents.get(parent)
      return isinstance(call, ast.Call) and call.func is parent and bool(call.args) and is_name(call.args[0])
    if isinstance(parent, ast.Compare):
      return len(parent.ops) == 1 and isinstance(parent.ops[0], (ast.In, ast.NotIn)) and parent.comparators[0] is node and is_name(parent.left)
    return False

  def is_safe(node) -> bool:
    parent = parents.get(node)
    if isinstance(parent, ast.Assign) and len(parent.targets) == 1 and isinstance(variable := parent.targets[0], ast.Name):
      uses = [n for n in names if n.id == variable.id and n is not variable]
      return variable.id not in shared and all(isinstance(n.ctx, ast.Load) and by_name(n) for n in uses)
    return by_name(node)

  reads = [node for node in nodes if isinstance(node, ast.Attribute) and node.attr in PARAMETERS]
  return bool(reads) and all(is_safe(node) for node in reads)


HOW_TO_READ = '''In run(), keep only the region, e.g. for an image:
  if context.annotation:
      x, y, w, h = (context.annotation["region"][k] for k in "xywh")
      image = image.crop((x, y, x + w, y + h))    # PIL. With numpy: image[y:y+h, x:x+w]'''

HOW_TO_READ_TIMES = '''In run(), keep only the region, e.g. for a sound:
  if context.annotation:
      region = context.annotation["region"]
      start, end = region["start"], region["end"]    # in seconds
      samples = samples[int(start * sample_rate):int(end * sample_rate)]'''


def how_to_read(run_context: RunContext) -> str:
  return HOW_TO_READ_TIMES if is_interval(run_context.extra_parameters.get(INPUT_REGION)) else HOW_TO_READ


def message(runs: int = 1, total: int = 1) -> str:
  """What to say of the runs of a batch, or of one"""
  if total == 1:
    return "This run is about a region of its input, but run() never read which one: its results are the whole input's."
  one = runs == 1
  return (f"{runs} of {plural(total, 'run')} {'is' if one else 'are'} about a region of {'its' if one else 'their'} input, but run() never "
          f"read which one: {'its' if one else 'their'} results are the whole input's.")


def note(run_dir: Path) -> None:
  """In the run's run.json, for the `qa batch` that started it, also without a server"""
  path = run_dir / 'run.json'
  try:
    path.write_text(json.dumps({**json.loads(path.read_text()), 'region_not_read': True}, sort_keys=True, indent=2, separators=(',', ': ')))
  except (OSError, ValueError):
    pass


def noted(run_dir: Path) -> bool:
  try:
    return json.loads((run_dir / 'run.json').read_text()).get('region_not_read') is True
  except (OSError, ValueError, AttributeError):
    return False
