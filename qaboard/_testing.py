"""
For qaboard's own tests: forgets what `qa` and start_run() keep for the whole process.

The tests run `qa` and start runs in one process, in any order (.github/scripts/shuffled_tests.py). What a run keeps
in a module-level variable (the run's reporter, what was said once, a refusal...) would change how the next test's
run behaves. Each such variable has a comment pointing here: **add a new one to `reset_process_state()`**.

Left out on purpose:
- What modules read when they're imported: `qaboard.api`'s server and token (tests that need others reload it),
  `qaboard.config`'s `user` and `is_ci` (tests/environment.py on_a_laptop).
- Runs that are still active (`active_run._active`, the wandb/mlflow integrations' runs) and the hooks installed for
  them (`active_run._hooks_installed`, `_bridge._hooks`): forgetting them would hide a test that doesn't end its runs,
  and would install the hooks again.
- What is registered when modules are imported (`ci_helpers.test_funcs`), or keyed by a command id
  (`runners.celery.sent_task_ids`, `runners.dask_runner._processes`).
"""
import os
import sys


def _module(name: str):
  """The module if it was imported: there is nothing to forget in the others"""
  return sys.modules.get(name)


def reset_process_state() -> None:
  """Forgets what earlier `qa` commands and start_run() kept for the process: what a run in a fresh process sees"""
  agent = _module('qaboard.agent')
  if agent is not None:
    agent._shutdown.clear()
    agent._builds_in_use.clear()
    agent._build_locks.clear()
  qa = _module('qaboard.qa')
  if qa is not None:
    # what runs that didn't end left running
    for name, stop in (('_system_metrics', 'stop'), ('_reporter', 'close')):
      value = getattr(qa, name, None)
      if value is not None:
        try:
          getattr(value, stop)()
        except Exception:
          pass
    qa._system_metrics = None
    qa._local_changes = None
    qa._local_changes_pending = None
    qa._reporter = None
    qa._run_end_lost = False

  api = _module('qaboard.api')
  if api is not None:
    api.results_refused = None
    api._said_unreachable.clear()
    api.aggregated_metrics.cache_clear()

  stopped = _module('qaboard.stopped')
  if stopped is not None:
    stopped._sigterm_at = None

  disk_full = _module('qaboard.disk_full')
  if disk_full is not None:
    # the watcher of a `qa batch` that didn't end
    disk_full.current = None

  http_client = _module('qaboard.http_client')
  if http_client is not None:
    http_client._maintenance.update(since=None, said=False, interrupted=False)
    http_client._answered.clear()

  storage_quota = _module('qaboard.storage_quota')
  if storage_quota is not None:
    storage_quota._said = False

  auth = _module('qaboard.auth')
  if auth is not None:
    auth._warnings_shown.clear()
  # auth.first_time sets it for the runs `qa batch` starts
  os.environ.pop('QA_AUTH_WARNING_SHOWN', None)

  credentials = _module('qaboard.credentials')
  if credentials is not None:
    credentials._exchanged.clear()

  config = _module('qaboard.config')
  if config is not None:
    config._current = None

  active_run = _module('qaboard.active_run')
  if active_run is not None:
    active_run._explained.clear()

  process_exit = _module('qaboard.process_exit')
  if process_exit is not None:
    process_exit._error = None

  analytics = _module('qaboard.analytics')
  if analytics is not None:
    analytics._state.clear()

  metrics = _module('qaboard.metrics')
  if metrics is not None:
    metrics._declared.clear()

  bit_accuracy = _module('qaboard.bit_accuracy')
  if bit_accuracy is not None:
    bit_accuracy.runs_known_by_qaboard.cache_clear()

  # what the installed site packages add
  manifests = _module('qaboard.manifests')
  if manifests is not None:
    manifests.site_manifests.cache_clear()
  site_hooks = _module('qaboard.site_hooks')
  if site_hooks is not None:
    site_hooks.after_run_hooks.cache_clear()

  git_hosts = _module('qaboard.git_hosts')
  if git_hosts is not None:
    git_hosts.git_host.cache_clear()

  entrypoint = _module('qaboard.entrypoint')
  if entrypoint is not None:
    entrypoint.entrypoint_module_path.cache_clear()

  for name in ('qaboard.integrations.mlflow.recorder', 'qaboard.integrations.wandb._bridge'):
    said = _module(name)
    if said is not None:
      said._said.clear()
