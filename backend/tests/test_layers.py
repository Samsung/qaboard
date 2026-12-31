"""
How the backend's modules import each other, read from their code: modules can be read, and tested, one at a time.
What's imported inside functions doesn't count: it's how a module uses one that imports it.
"""
import ast
from functools import cache
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

ROOT = Path(__file__).parent.parent / "backend"


def module_name(path: Path) -> str:
  return ".".join(("backend", *path.relative_to(ROOT).with_suffix("").parts)).removesuffix(".__init__")


# merged migrations never change, and nothing imports them
MODULES = {module_name(path): path for path in ROOT.rglob("*.py") if "alembic" not in path.relative_to(ROOT).parts}


@cache
def parsed(module: str) -> ast.Module:
  return ast.parse(MODULES[module].read_text())


def imported(module: str, node) -> list[tuple[str, str | None]]:
  """What an import statement reads: (module, name), the name is None when it's the module itself"""
  if isinstance(node, ast.Import):
    return [(alias.name, None) for alias in node.names if alias.name in MODULES]
  source = node.module or ""
  if node.level:
    package = module.split(".") if MODULES[module].name == "__init__.py" else module.split(".")[:-1]
    source = ".".join(package[:len(package) - node.level + 1] + ([source] if source else []))
  submodules = [(f"{source}.{alias.name}", None) if f"{source}.{alias.name}" in MODULES else (source, alias.name) for alias in node.names]
  return [(m, name) for m, name in submodules if m in MODULES]


def imports_when_loaded(module: str) -> set[str]:
  found = set()
  nodes: list[ast.AST] = [parsed(module)]
  while nodes:
    node = nodes.pop()
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
      continue
    if isinstance(node, (ast.Import, ast.ImportFrom)):
      found |= {m for m, _ in imported(module, node)}
    nodes.extend(ast.iter_child_nodes(node))
  return found - {module}


def test_no_import_cycle():
  try:
    TopologicalSorter({module: imports_when_loaded(module) for module in MODULES}).prepare()
  except CycleError as e:
    raise AssertionError(
      f"These modules import each other: {' <- '.join(e.args[1])}. Import from the module that defines the name, "
      "move what both need to a module of its own, or import inside the function that needs it.") from None


def test_nothing_is_imported_from_the_package():
  """`backend` imports every route: what reads a name from it depends on all of them"""
  wrong = [f"{MODULES[module].relative_to(ROOT.parent)}:{node.lineno} ({name})"
           for module in MODULES for node in ast.walk(parsed(module)) if isinstance(node, (ast.Import, ast.ImportFrom))
           for source, name in imported(module, node) if source == "backend" and name]
  assert not wrong, f"Import `app` from backend.flask_app, `db_session` from backend.database: {wrong}"
