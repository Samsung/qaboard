"""
What the server does for projects (backend/server_actions.py), read from the code (no app, no database):
every function that starts a process, a Celery task or an HTTP request says which action admins turn off to stop it
(GATES, and it calls require() or refusal() itself), or why it needs none (NOT_GATED).
"""
import ast
import importlib.util
from pathlib import Path
from unittest.mock import patch

import pytest


BACKEND = Path(__file__).resolve().parent.parent / 'backend'
spec = importlib.util.spec_from_file_location('server_actions_under_test', BACKEND / 'server_actions.py')
server_actions = importlib.util.module_from_spec(spec)
spec.loader.exec_module(server_actions)

# module.function(...) calls that start something outside the server's process
STARTS = {
  'subprocess': {'run', 'Popen', 'call', 'check_call', 'check_output'},
  'os': {'system', 'popen', 'execv', 'execve', 'execvp', 'spawnv'},
  'requests': {'get', 'post', 'put', 'patch', 'delete', 'head', 'request', 'Session'},
  'Repo': {'clone_from'},
}
# <anything>.delay(...): Celery tasks
TASK_METHODS = {'delay', 'apply_async', 'send_task'}
# scripts admins run by hand, and the code of the jobs themselves
SKIPPED = ('alembic', 'scripts')
CHECKS = {'require', 'refusal'}


def starts_something(call: ast.Call) -> bool:
  f = call.func
  if not isinstance(f, ast.Attribute):
    return False
  if f.attr in TASK_METHODS:
    return True
  return isinstance(f.value, ast.Name) and f.attr in STARTS.get(f.value.id, ())


def functions_that_start():
  """'file.py:function': the function's node, for the outermost function around each start"""
  found = {}
  for path in sorted(BACKEND.rglob('*.py')):
    if any(part in SKIPPED for part in path.relative_to(BACKEND).parts):
      continue
    tree = ast.parse(path.read_text(), filename=str(path))

    def visit(node, function):
      if function is None and isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        function = node
      if isinstance(node, ast.Call) and starts_something(node):
        name = function.name if function is not None else '<module>'
        found[f"{path.relative_to(BACKEND).as_posix()}:{name}"] = function
      for child in ast.iter_child_nodes(node):
        visit(child, function)
    visit(tree, None)
  return found


def checked_actions(function) -> set:
  """The actions a function asks about: require('ci_jobs'), server_actions.refusal('webhooks')"""
  actions = set()
  for node in ast.walk(function):
    if not isinstance(node, ast.Call) or not node.args:
      continue
    name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, 'id', None)
    if name in CHECKS and isinstance(node.args[0], ast.Constant):
      actions.add(node.args[0].value)
  return actions


def test_every_start_is_classified():
  found = functions_that_start()
  assert len(found) > 15, "the scan should find where the backend starts processes and requests"
  unclassified = sorted(set(found) - set(server_actions.GATES) - set(server_actions.NOT_GATED))
  assert not unclassified, (
    "These functions start a process, a task or an HTTP request. If a project or its users choose what runs or "
    "where it goes, add them to GATES in backend/server_actions.py with the action admins turn off, and call "
    f"server_actions.require('<action>') in them. Otherwise say why not in NOT_GATED: {unclassified}"
  )


def test_no_stale_entries():
  found = functions_that_start()
  both = set(server_actions.GATES) & set(server_actions.NOT_GATED)
  assert not both, f"In GATES and in NOT_GATED: {sorted(both)}"
  stale = sorted(set(server_actions.NOT_GATED) - set(found))
  assert not stale, f"These NOT_GATED functions of backend/server_actions.py start nothing anymore, or were renamed: {stale}"


def function_named(key):
  """GATES also lists functions that start things in ways the scan doesn't see (a git host's API, Kubernetes)"""
  file, name = key.split(':')
  tree = ast.parse((BACKEND / file).read_text())
  return next((n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name), None)


def test_gated_functions_check_their_action():
  for key, action in server_actions.GATES.items():
    assert action in server_actions.ACTIONS, f"{key}: unknown action {action!r}"
    function = function_named(key)
    assert function is not None, f"{key} of GATES in backend/server_actions.py doesn't exist anymore"
    assert action in checked_actions(function), f"{key} must call server_actions.require({action!r}) or refusal() itself"


def test_actions_have_settings():
  from backend import settings
  for action in server_actions.ACTIONS.values():
    if action.setting is None:
      continue
    definition = settings.DEFINITIONS[action.setting]
    assert definition.type is bool and definition.default is True, f"{action.setting}: on by default, as before the setting"
    assert definition.env, f"{action.setting}: deployments set it from the environment"


def test_require_and_summary():
  from backend import server_actions as module
  values = {'actions.restore_artifacts': True, 'actions.ci_jobs': False, 'actions.webhooks': True, 'actions.ssh_sessions': True}
  with patch('backend.settings.setting', side_effect=values.__getitem__), patch.dict('os.environ', {'QABOARD_TUNING_RUNNER': '', 'QA_RUNNERS_LSF_BRIDGE': ''}):
    module.require('restore_artifacts')
    with pytest.raises(module.ServerActionDisabled) as error:
      module.require('ci_jobs')
    assert error.value.action == 'ci_jobs' and "start CI jobs" in str(error.value)
    assert module.summary() == {'batches': False, 'restore_artifacts': True, 'ci_jobs': False, 'webhooks': True, 'ssh_sessions': True}
  with patch('backend.settings.setting', side_effect=values.__getitem__), patch.dict('os.environ', {'QABOARD_TUNING_RUNNER': 'kubernetes'}):
    assert module.summary()['batches'] is True
    module.require('batches')


def test_restoring_artifacts_follows_the_settings():
  """Nothing is checked out or asked to the CI when the admins turned the action off: users are told what to do"""
  from backend import recreate_artifacts
  # imported before `setting` is replaced: it would keep the replacement for the next tests
  import backend.api.integrations  # noqa: F401
  with patch('backend.settings.setting', side_effect=lambda key: key != 'actions.restore_artifacts'):
    result = recreate_artifacts.refused(None)
    assert recreate_artifacts.refused({"jenkins": {"build_url": "http://jenkins/job/x"}}) is None
  assert result["status"] == "failed" and result["reason"] == "server_action_disabled" and result["action"] == "restore_artifacts"
  assert "qa save-artifacts" in result["message"]

  with patch('backend.settings.setting', side_effect=lambda key: key != 'actions.ci_jobs'):
    assert recreate_artifacts.refused(None) is None
    assert recreate_artifacts.refused({"jenkins": {"build_url": "http://jenkins/job/x"}})["action"] == "ci_jobs"
    assert recreate_artifacts.refused({"webhook": {"url": "https://ci.example.com"}}) is None
    with pytest.raises(recreate_artifacts.server_actions.ServerActionDisabled):
      recreate_artifacts._trigger_jenkins({"build_url": "http://jenkins/job/x"}, None)
  with patch('backend.settings.setting', side_effect=lambda key: key != 'actions.webhooks'):
    assert recreate_artifacts.refused({"webhook": {"url": "https://ci.example.com"}})["action"] == "webhooks"
    with pytest.raises(recreate_artifacts.server_actions.ServerActionDisabled):
      recreate_artifacts._trigger_webhook({"url": "https://ci.example.com"}, None)
