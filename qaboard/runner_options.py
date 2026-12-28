"""
The job options that `qa batch` gives its runner (qaboard/runners/): `runners:` in qaboard.yaml, over them a batch's own
settings (iterators.iter_inputs), over them what the command line says (--lsf-queue...) and what only `qa batch` knows.
And what the server needs of them to stop the batch.
"""
import os
from typing import Any

from .iterators import local_job_options

# The options of `qa batch` for a runner, and what the runner calls them. Their defaults come from qaboard.yaml (default_options, qa.py)
LOCAL_OPTIONS = {'local_concurrency': 'concurrency', 'local_timeout': 'timeout'}
LSF_OPTIONS = {
  'lsf_queue': 'queue',
  'lsf_priority': 'priority',
  'lsf_max_threads': 'max_threads',
  'lsf_max_memory': 'max_memory',
  'lsf_resources': 'resources',
  'lsf_options': 'options',
  'lsf_concurrency': 'concurrency',
}
DASK_OPTIONS = {'dask_concurrency': 'concurrency'}

JobOptions = dict[str, Any]


def lsf_settings(config: dict) -> dict:
  # `runners:` or `runners.lsf:` left empty in qaboard.yaml are None
  return (config['lsf'] if 'lsf' in config else (config.get('runners') or {}).get('lsf')) or {}


def runner_settings(config: dict, runner: str) -> dict:
  """runners.<runner> in qaboard.yaml. LSF's: lsf_settings"""
  return (config.get('runners') or {}).get(runner) or {}


def runner_by_default(config: dict) -> str:
  """The runner of `qa batch` without --runner"""
  runners_config = config.get('runners') or {}
  if 'default' in runners_config:
    default_runner = runners_config['default']
  else:
    task_runners = [r for r in runners_config if r not in ['default', 'local']]
    default_runner = task_runners[0] if task_runners else 'local'
  if 'lsf' in config:
    default_runner = 'lsf'
  if default_runner ==  'lsf' and os.name=='nt':
    default_runner = 'local'
  return default_runner


def given(ctx, option: str) -> bool:
  """Whether an option was given, on the command line or as QA_BATCH_<OPTION>, even with its default value."""
  from click.core import ParameterSource
  return ctx.get_parameter_source(option) not in (ParameterSource.DEFAULT, ParameterSource.DEFAULT_MAP)


def by_source(ctx, params: dict[str, Any], options: dict[str, str]) -> tuple[JobOptions, JobOptions]:
  """The values of these options, as the runner calls them: (those left to their defaults, those that were given)"""
  defaults, overrides = {}, {}
  for option, name in options.items():
    (overrides if given(ctx, option) else defaults)[name] = params[option]
  return defaults, overrides


def batch_job_options(ctx, runner: str, params: dict[str, Any], command_id: str) -> tuple[JobOptions, JobOptions]:
  """
  (the options that a batch's own settings replace, the options that replace them) for `qa batch --runner <runner>`.
  `params`: the values of the runners' options of `qa batch`, e.g. {"lsf_queue": ...}
  """
  from .config import config
  # TODO: Having --runner-X prefixes makes it all a mess, but still the help text is useful
  # TODO: It would be nice to generate the CLI help depending on the runner that's chosen
  options_of_runner = {'local': local_options, 'lsf': lsf_options, 'dask': dask_options, 'kubernetes': kubernetes_options}
  base, overrides = options_of_runner[runner](ctx, params) if runner in options_of_runner else ({}, {})
  if runner == 'local' or runner == 'celery':
    overrides["cwd"] = ctx.obj['previous_cwd'] if 'previous_cwd' in ctx.obj else os.getcwd()
  return (
    {"command_id": command_id, "type": runner_by_default(config), **base},
    {"type": runner, **overrides},  # CLI --runner flag should have highest priority
  )


def local_options(ctx, params: dict[str, Any]) -> tuple[JobOptions, JobOptions]:
  return by_source(ctx, params, LOCAL_OPTIONS)


def lsf_options(ctx, params: dict[str, Any]) -> tuple[JobOptions, JobOptions]:
  from .config import config
  lsf_config = lsf_settings(config)
  base, overrides = by_source(ctx, params, LSF_OPTIONS)
  if 'concurrency_strategy' in lsf_config:
    base['concurrency_strategy'] = lsf_config['concurrency_strategy']
  # Job arrays keep some bookkeeping there
  base['batch_dir'] = str(ctx.obj['batch_dir'])
  # These are always set for LSF
  return base, {**overrides, "project": lsf_project(lsf_config), "user": ctx.obj['user']}


def lsf_project(lsf_config: dict) -> str:
  from .config import project
  return lsf_config.get('project', str(project) if project else "qaboard")


def dask_options(ctx, params: dict[str, Any]) -> tuple[JobOptions, JobOptions]:
  from .config import config, project, commit_id
  dask_config, lsf_config = runner_settings(config, 'dask'), lsf_settings(config)
  # scheduler_address, cluster (its type and kwargs for its class, e.g. dask_jobqueue.LSFCluster)...
  base = {**dask_config}
  # By default dask workers are LSF jobs, sent with the same queue/project... as the LSF runner
  base['lsf'] = {
    "project": lsf_project(lsf_config),
    **{k: v for k, v in lsf_config.items() if k in ('queue', 'project', 'resources', 'max_memory', 'options')},
  }
  # On Kubernetes, the workers' pods (and the --no-wait driver) are like the kubernetes runner's
  if (dask_config.get('cluster') or {}).get('type') == 'kubernetes':
    from .runners.dask_runner import kubernetes_defaults
    # The project labels the DaskCluster and driver Job: the server stops the batch by command id and project
    base['kubernetes'] = {**kubernetes_defaults(config), **({"project": project.as_posix()} if project else {}), "commit": commit_id}
  # We save logs there
  base['batch_dir'] = str(ctx.obj['batch_dir'])
  # its default is in dask_config
  _, overrides = by_source(ctx, params, DASK_OPTIONS)
  return base, overrides


def kubernetes_options(ctx, params: dict[str, Any]) -> tuple[JobOptions, JobOptions]:
  from .config import config, project, commit_id, repo_root
  # namespace, image, mounts, run_as... (see qaboard/runners/kubernetes.py)
  base = {**runner_settings(config, 'kubernetes'), 'batch_dir': str(ctx.obj['batch_dir'])}
  return base, {
    # Labels on the Jobs, e.g. for quotas and dashboards per user or project
    "user": ctx.obj['user'],
    "project": project.as_posix() if project else None,
    # {commit} in the image, and where the repository is: `workdir` in images with the code
    "commit": commit_id,
    "repo_root": str(repo_root),
  }


def overrides_of_runs(overrides: JobOptions, keeps_runner: bool) -> JobOptions:
  """`qa batch --runs-file`: the runs keep the job options they were started with, except those we were explicitly given"""
  explicit = {k: v for k, v in overrides.items() if k not in (*local_job_options, 'type', 'project')}
  return explicit if keeps_runner else {**explicit, 'type': overrides['type']}


def stop_target(runner: str, runs_job_options: JobOptions) -> dict[str, Any]:
  """
  What QA-Board is told of a batch so that it can stop it: where its runner runs it, with dask and Kubernetes.
  `runs_job_options`: how the runs of a --runs-file were started.
  """
  from .config import config
  if runner == 'dask':
    return dask_stop_target(runs_job_options, config)
  if runner == 'kubernetes':
    # it deletes its Jobs there
    from .runners.kubernetes import batch_target
    return batch_target({**runner_settings(config, 'kubernetes'), **runs_job_options})
  return {}


def dask_stop_target(runs_job_options: JobOptions, config: dict) -> dict[str, Any]:
  dask_config = runner_settings(config, 'dask')
  target: dict[str, Any] = {}
  scheduler_address = runs_job_options.get('scheduler_address', dask_config.get('scheduler_address'))
  if scheduler_address:
    target['scheduler_address'] = scheduler_address
  dask_cluster = runs_job_options.get('cluster', dask_config.get('cluster')) or {}
  target['cluster_type'] = dask_cluster.get('type', 'lsf')
  if target['cluster_type'] == 'kubernetes':
    from .runners.dask_runner import kubernetes_namespace
    kubernetes_config = runs_job_options.get('kubernetes', runner_settings(config, 'kubernetes')) or {}
    target['kubernetes'] = {
      # Resolved: the server doesn't have our kubeconfig's default namespace
      "namespace": kubernetes_namespace(dask_cluster.get('namespace') or kubernetes_config.get('namespace'), kubernetes_config.get('context')),
      "context": kubernetes_config.get('context'),
    }
  return target
