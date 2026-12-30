import os
import sys
import uuid
import yaml
import json
import datetime
import shlex
import subprocess
from pathlib import Path
from typing import Any

import click

from . import ui
from .completion import complete_batches

from .lazy import lazy_function
# qaboard.api imports requests: not needed by `qa --help` (tests/test_startup.py)
makeNumpyEncoder = lazy_function('.api', 'makeNumpyEncoder')
batch_info = lazy_function('.api', 'batch_info')
notify_qa_database = lazy_function('.api', 'notify_qa_database')
print_url = lazy_function('.api', 'print_url')
matching_output = lazy_function('.api', 'matching_output')
from .config import default_platform
from .conventions import batch_dir
from .utils import PathType, getenvs
from . import disk_full
from .batch_logs import saves_logs, batch_log, run_in_log
from .run import RunContext
from .public_ids import new_public_id

seed = int(os.environ.get('QA_SEED', 101))


def iteration_args(ctx, batch_label: str, params: dict) -> list[str]:
  """
  The arguments of an iteration's `qa ... batch`. They are run without a shell: labels and batches' names come from
  requests when an agent runs us, and the arguments people forward stay one argument each.
  """
  obj = ctx.obj
  return [
    '--label', batch_label,
    *(['--offline'] if obj['offline'] or not obj['share'] else []),
    *(['--platform', str(obj['platform'])] if obj['platform'] != default_platform else []),
    *(['--configuration', str(obj['configuration'])] if ctx.params.get('configurations') else []),
    '--tuning', json.dumps(params, sort_keys=True, cls=makeNumpyEncoder()),
    'batch',
    *[arg for file in obj['batches_files'] for arg in ('--batches-file', str(file))],
    *[arg for batch in obj['batches'] for arg in ('--batch', str(batch))],
    # we notably forward --batch
    *obj['forwarded_args'],
  ]


def _run_on_option(f):
  from .on_server import run_on_option
  return run_on_option(f)

@click.command(context_settings=dict(
    ignore_unknown_options=True,
))
@_run_on_option
@click.option('--commit', 'on_commit', help="Have QA-Board run the optimization on this pushed commit (id, branch, tag), as from its web app, from the commit's artifacts. Batches come from the commit's inputs.batches, then your shared and private batches in QA-Board, then the --batches-file you send (read last, they win). Needs --label. Prints the batch's page and returns.")
@click.option('--batch', '-b', 'batches', required=True, multiple=True, shell_complete=complete_batches, help="Use the inputs+configs+database in those batches")
@click.option('--batches-file', 'batches_files', multiple=True, help="YAML file listing batches of inputs+config+database selected from the database.")
@click.option('--config-file', required=True, type=PathType(), help="YAML file with the search space, the objective and the number of evaluations.")
@click.option('--checkpoint', type=PathType(), help="Where to save the search, to resume it if it's interrupted. Default: in the batch's directory.")
@click.option('--parallel-param-sampling', type=int, help="How many parameter sets to evaluate at the same time (default: `parallel_sampling` in the config, or 1).")
@click.argument('forwarded_args', nargs=-1, type=click.UNPROCESSED)
@click.pass_context
@saves_logs
def optimize(ctx, on_commit, batches, batches_files, config_file, checkpoint, parallel_param_sampling, forwarded_args):
  """
  Search for the parameters that optimize your metrics.
  Each evaluation runs `qa batch` with the label <label>|iter<N>, the best one's runs end up in <label>.
  """
  if on_commit is not None:
    from .on_server import start_on_server
    return start_on_server(ctx, on_commit, list(batches), batches_files, optimize_config=config_file, forwarded_args=forwarded_args)
  from .qa import check_storage
  check_storage(ctx)
  from .conventions import with_extra_batches_files
  batches_files = with_extra_batches_files(batches_files)
  import random
  random.seed(seed)
  import numpy as np
  np.random.seed(seed)

  log = batch_log(ctx)
  command_id = os.environ.get('QA_BATCH_COMMAND_ID', log['command_id'] if log else str(uuid.uuid4())) # unique IDs for triggered runs makes it easier to wait/cancel them 
  # QA-Board knows the batch by it: if we run out of disk space, it emails who started it (disk_full.py)
  disk_full.ready(command_id)
  command_data = {
    "command_created_at_datetime":  datetime.datetime.now(datetime.UTC).replace(tzinfo=None).isoformat(), # UTC, without offset like qa batch
    "argv": sys.argv,
    **ctx.obj,
  }
  if log:
    command_data['log'] = log['path'] # relative to the batch directory
  job_url = getenvs(('BUILD_URL', 'CI_JOB_URL', 'CIRCLE_BUILD_URL', 'TRAVIS_BUILD_WEB_URL')) # jenkins, gitlabCI, cirlceCI, travisCI
  if job_url:
    command_data['job_url'] = job_url
  command={command_id: command_data}
  # Each iteration runs `qa batch`: they are part of this command (and never send QA_NOTIFY emails)
  from .notify import inherit_root_command
  inherit_root_command(ctx, os.environ.get('QA_BATCH_ROOT_COMMAND_ID') or command_id)

  # read now, not when this module was imported: the storage's folders are the current project's and environment's
  from .config import outputs_commit
  batch_dir_for = lambda label: batch_dir(outputs_commit, label, save_with_ci=True)
  optim_dir = batch_dir_for(ctx.obj['batch_label'])
  optim_dir.mkdir(parents=True, exist_ok=True)
  os.environ["QA_OPTIM_DIR"] = str(optim_dir)

  ctx.obj['batches'] = batches
  ctx.obj['batches_files'] = batches_files
  ctx.obj['forwarded_args'] = forwarded_args
  print_url(ctx)

  from shutil import rmtree
  from .api import aggregated_metrics
  from .optimization import describe_search_space, parse_solver, run_optimization, sampler_name, study_summary

  try:
    setup = init_optimization(config_file, checkpoint or optim_dir / 'optuna-journal.log', ctx, parallel_param_sampling)
  except (ValueError, ImportError) as e:
    raise click.ClickException(str(e))
  objective, study, distributions, options, optim_config, dim_mapping, directions = setup
  metric_names = options['objective_metrics']
  pareto = options['pareto']

  # What the web app shows about the search
  def update_batch(**data):
    notify_qa_database(object_type='batch', command=command, **ctx.obj, data={"optimization": True, **data})

  def objective_for_webapp():
    """The objective's settings, with which way is better for each metric: when the code declares it, after a run"""
    goals = directions.goals()
    return {m: {**{k: v for k, v in o.items() if v is not None}, "goal": goals[m]} for m, o in options['objective'].items()}
  optimization_config = {
    "search_space": describe_search_space(distributions),
    "objective": objective_for_webapp(),
    "pareto": pareto,
    "sampler": sampler_name(study),
    # the first evaluations try random parameters
    "n_startup_trials": parse_solver(optim_config.get('solver'))['n_startup_trials'],
    "parallel_sampling": options['parallel_sampling'],
    "early_stopping": options['patience'],
    "preset_params": optim_config.get('preset_params') or {},
    # to continue the search from the web app: the same config and batches, a bigger budget
    "config": optim_config,
    "batches": list(batches),
  }

  # trials left by an interrupted run keep their numbers: new iterations come after them
  previous_trials = len(study.trials)
  progress = {"iteration": max(1, previous_trials), "objective": optimization_config["objective"]}
  update_batch(
    # the server cleans up the iterations up to this one
    iteration=progress["iteration"],
    iterations=options['evaluations'],
    optimization_status="running",
    optimization_started_at=datetime.datetime.now(datetime.UTC).isoformat(),
    optimization_config=optimization_config,
    **study_summary(study, metric_names if pareto else None),
  )
  if previous_trials:
    click.secho(f"Resuming: {previous_trials} evaluations were already done", fg='blue', bold=True)

  def on_trial(trial_number, params, losses, loss, is_best):
    """Reports a finished evaluation to QA-Board, in iteration order (see run_optimization)."""
    iteration = trial_number + 1
    progress["iteration"] = iteration
    failed = losses is None
    iteration_batch_label = f"{ctx.obj['batch_label']}|iter{iteration}"
    iteration_batch_dir = batch_dir_for(iteration_batch_label)
    try:
      aggregated_metrics_ = aggregated_metrics(iteration_batch_label, metrics=tuple(metric_names))
    except Exception:
      # a failed evaluation may have no results to aggregate: that must not stop the search
      aggregated_metrics_ = {}
    if failed:
      ui.error(f"Iteration {iteration} failed: its runs are kept, their logs say why.")
    elif is_best:
      click.secho(f'New best @iteration{iteration}: {loss}', fg='green')
    try:
      notify_qa_database(**{
        **ctx.obj,
        **{
          "extra_parameters": dim_mapping(params),
          # TODO: we really should to tuning/platform in make_batch_conf_dir
          #       1. make change, 2. rename existing folders)
          "output_directory": iteration_batch_dir,
          'input_path': '|'.join(batches),
          # we want to show in the summary tab the best results for the tuning experiment
          # but in the exploration see the results per iteration....
          "input_type": 'optim_iteration', # or... single ? don't show them in the UI
          # a new run per iteration: we choose its public id (qaboard/public_ids.py)
          "public_id": new_public_id(),
          "is_pending": False,
          "is_failed": failed,
          "metrics": {
            "iteration": iteration,
            **({} if failed else {"objective": loss}),
            **aggregated_metrics_,
          },
        },
      }, command=command)
      # which way is better for metrics the code declared is known after their first run
      objective_now = objective_for_webapp()
      objective_changed = objective_now != progress["objective"]
      progress["objective"] = objective_now
      update_batch(
        iteration=iteration,
        iteration_label=iteration_batch_label,
        **({"optimization_config": {**optimization_config, "objective": objective_now}} if objective_changed else {}),
        **({
          "is_best_iter": True,
          "best_params": dim_mapping(params),
          "keep_all_best_iters": optim_config.get("keep_all_best_iters"),
          "best_metrics": {
            "objective": loss,
            **aggregated_metrics_,
          },
        } if is_best else {}),
        **study_summary(study, metric_names if pareto else None),
      )
    except Exception as e:
      ui.warning(f"Could not update QA-Board for iteration {iteration}: {e}")
    if not is_best and not failed:
      # We remove the results to make sure we don't waste disk space
      # It is also be done server-side...
      # Failed iterations are kept: their logs explain what went wrong.
      print(f"RM {iteration_batch_dir}")
      rmtree(iteration_batch_dir, ignore_errors=True)

  status = "interrupted"
  error = None
  try:
    summary = run_optimization(
      study,
      distributions,
      objective,
      evaluations=options['evaluations'],
      parallel_sampling=options['parallel_sampling'],
      patience=options['patience'],
      metric_names=metric_names if pareto else None,
      on_trial=on_trial,
      log=lambda message: click.secho(message, fg='blue'),
    )
    status = "stopped_early" if summary["early_stopped"] else "done"
    if best_objective(study) is None:
      status = "failed"
  except ObjectiveError as e:
    status, error = "failed", str(e)
  except Exception as e:
    # a bug or a broken setup: only KeyboardInterrupt (SIGINT) and the like leave the search "interrupted"
    status, error = "failed", f"{type(e).__name__}: {e}"
    raise
  finally:
    try:
      update_batch(
        iteration=progress["iteration"],
        optimization_status=status,
        **({"optimization_error": error} if error else {}),
        optimization_ended_at=datetime.datetime.now(datetime.UTC).isoformat(),
        **study_summary(study, metric_names if pareto else None),
      )
    except Exception as e:
      ui.warning(f"Could not update QA-Board: {e}")

  if error:
    raise click.ClickException(error)
  if status == "failed":
    raise ui.QAError("No evaluation succeeded.", hint="The logs of the iterations' runs say why")
  if summary['early_stopped']:
    click.secho(f"Stopped early after {summary['finished']} evaluations.", fg='blue', bold=True)
  click.secho(f"Best objective: {best_objective(study)}", fg='green', bold=True)
  if pareto:
    click.secho(f"Pareto front: {len(study.best_trials)} trade-offs", fg='green', bold=True)
    for t in sorted(study.best_trials, key=lambda t: t.number):
      losses = ', '.join(f'{name}: {value:.6g}' for name, value in zip(metric_names, t.values))
      click.secho(f"  iteration {t.number+1}: {losses}  {dim_mapping(t.params)}", fg='green')
  else:
    click.secho(f"Best parameters: {dim_mapping(study.best_params)}", fg='green')


def best_objective(study):
  """
  Best (summed) objective value so far, or None if no evaluation succeeded yet.
  `study.best_value` raises when every trial failed, and failures are expected here:
  a single batch that does not compute its metrics should not stop the whole search.
  """
  from optuna.trial import TrialState
  values = [sum(t.values) for t in study.trials if t.state == TrialState.COMPLETE]
  return min(values) if values else None


def init_optimization(optim_config_file, checkpoint, ctx, parallel_param_sampling=None):
  from shutil import rmtree
  from .config import project, subproject, commit_id
  from .run_annotations import KEPT_ENV
  from .optimization import check_resumable, make_storage, make_study, parse_options, parse_search_space, parse_solver

  with optim_config_file.open('r') as f:
    optim_config = yaml.load(f, Loader=yaml.SafeLoader)
  options = parse_options(optim_config)
  if parallel_param_sampling:
    options['parallel_sampling'] = parallel_param_sampling
  distributions = parse_search_space(optim_config.get('search_space'))
  parse_solver(optim_config.get('solver'))
  preset_params = optim_config.get('preset_params') or {}
  # wrong metrics would only fail after the first evaluation, maybe hours later
  directions = Directions(options['objective'])
  check_objective(optim_config['objective'], directions)

  click.secho("Search space:", fg="blue", err=True)
  for name, distribution in distributions.items():
    click.secho(f"  {name}: {distribution}", fg="blue", dim=True, err=True)
  if preset_params:
    click.secho("Preset parameters:", fg="blue", err=True)
    click.secho(str(preset_params), fg="blue", dim=True, err=True)

  def objective(opt_params, trial_number):
    """
    Runs a batch with the suggested parameters, and returns the loss of each metric of the objective.
    Returns None if they could not be computed: the evaluation counts as failed, and the search goes on.
    """
    iteration = trial_number + 1
    params = {**preset_params, **opt_params}
    batch_label = f"{ctx.obj['raw_batch_label']}|iter{iteration}"
    args = iteration_args(ctx, batch_label, params)
    click.secho(shlex.join(['qa', *args]), fg="blue")
    # the qaboard we are: helps make sure we run the right thing when testing
    command = [sys.executable, '-m', 'qaboard', *args]
    cwd = subproject if str(subproject) != '.' else None

    if not ctx.obj['dryrun']:
      if batch_log(ctx):
        # The iterations don't save their own logs, they would be lost with their batches
        returncode = run_in_log(command, cwd=cwd)
      else:
        returncode = subprocess.run(command, cwd=cwd).returncode
      if returncode != 0:
        ui.error(f"Iteration {iteration}'s batch failed (exit code {returncode}).", hint="Its runs' logs in QA-Board say which failed, and why")

    # Now that we finished computing all the results, we will download the results and
    # compute the objective function:
    shared_batch_label = f"{ctx.obj['batch_label']}|iter{iteration}"
    try:
      return batch_objective_components(project, commit_id, shared_batch_label, optim_config['objective'], directions)
    except ObjectiveError:
      raise
    except Exception as e:
      ui.error(f"Iteration {iteration}: could not compute the objective: {e}")
      return None

  # The search is saved as it goes: running the same experiment again resumes it
  checkpoint = Path(checkpoint)
  if checkpoint.suffix == '.pkl':
    # Older QA-Board servers and docs give scikit-optimize's pickle (e.g. checkpoint.pkl): we can't resume
    # from it, but we save next to it (e.g. checkpoint.optuna.log), and the same command resumes later.
    checkpoint = checkpoint.with_suffix('.optuna.log')
  # the annotations the runs got are part of what an evaluation means: the search keeps those it started with
  annotations = checkpoint.with_name(f'{checkpoint.name}.annotations')
  if not options['resume'] and checkpoint.exists():
    click.secho(f"Starting over (resume: false): removing {checkpoint}", fg='blue', err=True)
    checkpoint.unlink()
  if not checkpoint.exists() and annotations.exists():
    rmtree(annotations)
  os.environ[KEPT_ENV] = str(annotations.resolve())
  if annotations.exists():
    click.secho("The runs get the annotations the search started with, not the changes made since: with other ones, its evaluations couldn't be compared. "
                "`resume: false` starts over with those of now.", fg='blue', err=True)
  if checkpoint.exists() and checkpoint.stat().st_size > 0:
    with checkpoint.open('rb') as f:
      if f.read(1) != b'{':
        raise ValueError(
          f"{checkpoint} was saved by an older qa optimize, which QA-Board can't resume from. "
          "Remove it, or give another --checkpoint, to start over."
        )
  checkpoint.parent.mkdir(parents=True, exist_ok=True)
  n_objectives = len(options['objective_metrics']) if options['pareto'] else 1
  study = make_study(
    {**(optim_config.get('solver') or {})},
    storage=make_storage(checkpoint),
    n_objectives=n_objectives,
    parallel_sampling=options['parallel_sampling'],
  )
  reason = check_resumable(study, {
    "objective": options['objective'],
    "pareto": options['pareto'],
    "search_space": optim_config['search_space'],
  })
  if reason:
    raise ValueError(reason)

  # `ask` gives us only the parameters being optimized,
  # this wrapper adds back the parameters set to fixed values
  def dim_mapping(opt_params):
    return {**preset_params, **opt_params}

  return objective, study, distributions, options, optim_config, dim_mapping, directions


class ObjectiveError(Exception):
  """The objective can't be computed for any evaluation: the search stops instead of failing every evaluation"""


def code_definitions() -> dict[str, dict[str, Any]]:
  """
  The definitions of the metrics this commit's runs declared in code (qaboard.Metric, define_metric,
  metrics_definitions.json), as QA-Board's server keeps them. {} if it can't tell.
  """
  from .config import project, commit_id
  import requests
  from .api import api_prefix, api_verify, api_timeout, headers
  from .credentials import check_destination
  from .http_client import LOG_HOOKS
  try:
    check_destination(api_prefix)
    r = requests.get(f'{api_prefix}/commit/{commit_id}', params={
      "project": Path(project).as_posix() if project else '',
      "with_outputs": "false",
      "metrics": json.dumps({"none-required": 0}),
    }, headers=headers, verify=api_verify, timeout=api_timeout, hooks=LOG_HOOKS)
    r.raise_for_status()
    definitions = (r.json().get('data') or {}).get('metrics_definitions') or {}
    return definitions if isinstance(definitions, dict) else {}
  except Exception:
    return {}


def unknown_direction(metric: str) -> str:
  return (
    f"qa optimize doesn't know whether higher or lower values of {metric} are better. Say it in the objective: "
    f"`{metric}: max` (higher is better) or `{metric}: min`. Or where your code computes it: "
    f"`qaboard.Metric(value, smaller_is_better=...)`."
  )


def no_target(metric: str, loss: str) -> str:
  return (
    f"`objective.{metric}.loss: {loss}` compares {metric} to a target, and {metric} has none. "
    f"Give it one with `objective.{metric}.target`, or compare to a reference batch with `objective.target`."
  )


class Directions:
  """
  Which way is better for each metric of the objective, and its target: what the configuration says, else what the
  code that computes it declared, else the metrics file (outputs.metrics in qaboard.yaml). Code declares metrics when
  it runs: until the first evaluation, the server may not know them.
  """
  def __init__(self, objective: dict[str, dict[str, Any]], code: dict[str, dict[str, Any]] | None = None):
    self.objective = objective
    self.code = code if code is not None else {}

  def refresh(self):
    """Asks the server again, while a direction is unknown"""
    if any(self.smaller_is_better(m) is None for m in self.objective):
      self.code = code_definitions()

  def declared(self, metric: str) -> bool:
    from .config import available_metrics
    return metric in self.code or metric in available_metrics

  def smaller_is_better(self, metric: str) -> bool | None:
    goal = self.objective[metric]['goal']
    if goal is not None:
      return goal == 'min'
    from .gate.command import smaller_is_better
    from .config import available_metrics
    declared = self.code.get(metric)
    return smaller_is_better(metric, available_metrics, {"declared": True, **declared} if declared else None)

  def goals(self) -> dict[str, str | None]:
    """{metric: 'max', 'min' or None}, for the web app"""
    directions = {m: self.smaller_is_better(m) for m in self.objective}
    return {m: None if d is None else ('min' if d else 'max') for m, d in directions.items()}

  def target(self, metric: str) -> float | None:
    from .config import available_metrics
    for target in (
      self.objective[metric]['target'],
      (self.code.get(metric) or {}).get('target'),
      (available_metrics.get(metric) or {}).get('target'),
    ):
      if target is not None:
        return target
    return None


def compares_to_reference(config_objective: dict[str, Any]) -> bool:
  """`objective.target` names a reference batch: losses compare each run to the reference's"""
  reference = config_objective.get('target') or {}
  return 'id' in reference or 'branch' in reference or 'tag' in reference


def check_objective(config_objective: dict[str, Any], directions: Directions):
  """
  Raises if a metric of the objective can't be computed, before running anything. Metrics nothing declared yet may be
  declared by the code when it runs: they are checked after the first evaluation.
  """
  directions.refresh()
  for metric, options in directions.objective.items():
    if directions.smaller_is_better(metric) is None:
      if directions.declared(metric):
        raise ValueError(unknown_direction(metric))
      ui.warning(f"qa optimize will read which way is better for {metric} from your runs, if they declare it.",
                 hint=f"Or say it in the objective: `{metric}: max` (higher is better) or `{metric}: min`")
    compares_to_target = 'shift' in options['loss'] or 'relative' in options['loss']
    if compares_to_target and not compares_to_reference(config_objective) and directions.target(metric) is None and directions.declared(metric):
      raise ValueError(no_target(metric, options['loss']))


relu = lambda x: x if x > 0 else 0

def make_loss(options, smaller_is_better: bool):
  """
  Return a loss function of the form: loss(metric, metric_target)
  """
  loss = options['loss']
  sign_inversion = (1 if smaller_is_better else -1)
  if loss.endswith('identity'):
    loss_inner = lambda x, x_t: x * sign_inversion
  elif loss.endswith('shift'):
    loss_inner = lambda x, x_t: (x - x_t) * sign_inversion
  else:
    loss_inner = lambda x, x_t: (x - x_t) / x_t * sign_inversion

  if 'relu' in loss:
    margin = options['margin']
    loss_relu = lambda x, x_t: relu(loss_inner(x, x_t) + margin)
    if 'square' in loss:
      return lambda x, x_t: loss_relu(x, x_t)**2
    return loss_relu
  if 'square' in loss:
    return lambda x, x_t: loss_inner(x, x_t)**2
  return loss_inner


def make_reduce(options):
  """
  Return a reduce/aggregation function used to aggregate many losses from different tests into a single number.
  We normalize by the number of outputs to make it more easily human-understandable, but for `max`: the worst test's loss.
  """
  reduce_type = options['reduce']
  if reduce_type == 'sum':
    return lambda x: sum(x) / len(x)
  if reduce_type == 'max':
    # losses are minimized: the largest is the worst, whichever way is better for the metric
    return max
  if reduce_type == 'relu':
    return lambda x: relu(sum(x)) / len(x)
  from numpy.linalg import norm
  return lambda x: norm(x, ord=int(reduce_type[1:])) / len(x)

def batch_objective_components(project, commit_id, batch_label, config_objective, directions: Directions):
  """
  The loss of each metric of the objective for a batch, as {metric: weight * reduced loss}.
  The objective is their sum; with `pareto: true` each is optimized on its own.
  """
  metrics = list(directions.objective)
  # the runs may have declared metrics nothing knew before
  directions.refresh()
  smaller_is_better = {metric: directions.smaller_is_better(metric) for metric in metrics}
  for metric, is_smaller_better in smaller_is_better.items():
    if is_smaller_better is None:
      raise ObjectiveError(unknown_direction(metric))
  this_batch_info = batch_info(
    reference=commit_id,
    is_branch=False,
    batch=batch_label,
    project=project,
    metrics=metrics,
  )
  # Compare to a reference's results, or to each metric's target
  use_reference = compares_to_reference(config_objective)
  if use_reference:
    reference = config_objective['target']
    target_batch_info = batch_info(
      reference.get('id', reference.get('branch', reference.get('tag', ''))),
      batch=reference.get('batch', 'default'),
      is_branch='branch' in reference, # for tag we need special care...
      # the working directory changed...
      project=project,
      metrics=metrics,
    )

  components = {}
  for metric, options in directions.objective.items():
    loss_name = options['loss']
    loss = make_loss(options, bool(smaller_is_better[metric]))
    compares_to_target = 'shift' in loss_name or 'relative' in loss_name
    if compares_to_target and not use_reference and directions.target(metric) is None:
      raise ObjectiveError(no_target(metric, loss_name))
    losses = []
    for output in this_batch_info['outputs'].values():
      if not compares_to_target:
        metric_target = None
      elif use_reference:
        output_target = matching_output(RunContext.from_api_output(output), target_batch_info['outputs'].values())
        if not output_target:
          raise ValueError(f"Could not find an output for {output['test_input_path']} in the target batch")
        metric_target = output_target['metrics'][metric]
      else:
        metric_target = directions.target(metric)
      if output['metrics'].get('is_failed'):
        ui.error(f"A run failed: {output['output_dir_url'][2:]}")
      else:
        try:
          losses.append(loss(output['metrics'][metric], metric_target) )
        except Exception:
          ui.error(f"No {metric} in the metrics of {output['output_dir_url'][2:]}")
    if not losses:
      raise ValueError(f"Could not compute the loss of {metric}: no run returned it.")
    partial_objective = make_reduce(options)(losses)
    components[metric] = float(options['weight'] * partial_objective)
  return components
