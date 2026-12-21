"""
The commands, options and environment variables of `qa` are an API: CI scripts, runners, the server's redo commands
and people rely on them. This test fails when they change, so that it's never by accident. To accept a change:
  uv run python tests/test_cli_surface.py --update
and commit tests/cli_surface.json with it (and a release note when users see the change).
"""
import os
import sys
import json
import tempfile
import unittest
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT = Path(__file__).parent / 'cli_surface.json'

# In a new process: qaboard.qa reads its project when it's imported, here from a folder without one
DUMP = """
import os
import json
import click
from qaboard.qa import qa
from qaboard.compat import DEPRECATED_RENAMINGS

def envvar(param, ctx):
  # The variable Click reads the parameter from, with qa's auto_envvar_prefix='QA': QA_<COMMAND>_<OPTION>
  name = param.envvar
  if not name and isinstance(param, click.Option) and param.allow_from_autoenv and param.name and ctx.auto_envvar_prefix:
    name = f"{ctx.auto_envvar_prefix}_{param.name.upper()}"
  if name:
    # checked against Click itself
    os.environ[name] = "from-the-environment"
    assert param.resolve_envvar_value(ctx) == "from-the-environment", (name, ctx.command_path)
    del os.environ[name]
  return name

def dump(command, ctx):
  surface = {
    "context_settings": {k: v for k, v in sorted(command.context_settings.items()) if k in ("ignore_unknown_options", "allow_interspersed_args", "allow_extra_args")},
    "hidden": command.hidden,
    "params": {},
  }
  for param in command.params:
    if param.name in ("help", "version"):
      continue
    surface["params"][param.name] = {
      "kind": param.param_type_name,
      "opts": sorted(param.opts),
      "secondary_opts": sorted(param.secondary_opts),
      "multiple": param.multiple,
      "is_flag": getattr(param, "is_flag", False),
      "count": getattr(param, "count", False),
      "nargs": param.nargs,
      "required": param.required,
      "hidden": getattr(param, "hidden", False),
      "envvar": envvar(param, ctx),
      "choices": [str(c) for c in param.type.choices] if isinstance(param.type, click.Choice) else None,
    }
  if isinstance(command, click.Group):
    # Click names the prefix of a subcommand's variables after it (Context.__init__)
    surface["commands"] = {
      name: dump(subcommand, click.Context(subcommand, parent=ctx, info_name=name))
      for name, subcommand in sorted(command.commands.items())
    }
  return surface

print(json.dumps({
  "qa": dump(qa, click.Context(qa, info_name="qa", auto_envvar_prefix="QA")),
  "deprecated_renamings": dict(DEPRECATED_RENAMINGS),
}, indent=2, sort_keys=True))
"""


def current_surface() -> str:
  env = {k: v for k, v in os.environ.items() if not k.startswith(('QA_', 'QABOARD_'))}
  env.update({'PYTHONPATH': str(ROOT), 'QA_NO_CHECK_FOR_UPDATES': '1', 'QA_NO_ANALYTICS': '1'})
  with tempfile.TemporaryDirectory() as cwd:
    out = subprocess.run([sys.executable, '-c', DUMP], cwd=cwd, env=env, capture_output=True, text=True)
  if out.returncode:
    raise RuntimeError(out.stderr)
  return out.stdout


class TestCliSurface(unittest.TestCase):
  def test_surface_did_not_change(self):
    expected = json.loads(SNAPSHOT.read_text())
    current = json.loads(current_surface())
    self.maxDiff = None
    self.assertEqual(current, expected, f"qa's commands, options or environment variables changed. If it's on purpose: uv run python {Path(__file__).relative_to(ROOT)} --update")

  def test_environment_variables(self):
    """Some names of variables people use, e.g. in the docs (the dump checks every name with Click)"""
    surface = json.loads(SNAPSHOT.read_text())['qa']
    self.assertEqual(surface['params']['offline']['envvar'], 'QA_OFFLINE')
    self.assertEqual(surface['commands']['batch']['params']['runner']['envvar'], 'QA_BATCH_RUNNER')
    self.assertEqual(surface['commands']['batch']['params']['lsf_concurrency']['envvar'], 'QA_BATCH_LSF_CONCURRENCY')
    self.assertEqual(surface['commands']['save-artifacts']['params']['files']['envvar'], 'QA_SAVE_ARTIFACTS_FILES')
    # -v is read by qa itself, not from $QA_VERBOSE (older scripts set it to anything)
    self.assertIsNone(surface['params']['verbose']['envvar'])

if __name__ == '__main__':
  if '--update' in sys.argv:
    SNAPSHOT.write_text(current_surface())
    print(f"Updated {SNAPSHOT}")
  else:
    unittest.main()
