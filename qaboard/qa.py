#!/usr/bin/env python
"""
CLI tool to runs various tasks related to QA.
"""
import os
import re
import sys
import json
import time
import uuid
import logging
import datetime
import traceback
from shlex import quote
from pathlib import Path

import click

from .lazy import lazy_function, install_rich_traceback_lazily
install_rich_traceback_lazily()
logger = logging.getLogger(__name__)
from . import completion
from .completion import complete_batches, complete_platforms, complete_input_types, complete_configurations, complete_inputs
from .completion import complete_runners, complete_actions_on_existing, complete_actions_on_pending
from .completion import ACTIONS_ON_EXISTING, ACTIONS_ON_PENDING

from .run import RunContext, INPUT_ANNOTATIONS, INPUT_REGION
from . import run_annotations

from .conventions import make_batch_dir, make_batch_conf_dir, RUN_DIR_VARIABLE
from .conventions import serialize_config, deserialize_config, get_settings
from .utils import PathType, load_tuning_search
from .entrypoint import FailingEntrypoint, entrypoint_module
from . import input_previews
from . import bucket_inputs
from .manifests import save_outputs_manifest, total_storage
from .streams import redirect_std_streams, clean_output_dir
from .signals import interrupted_by_sigterm, ignored_signals
from . import attempts, region_use, stopped, storage_quota
from .utils import getenvs
from .compat import url_to_dir
from .payloads import serialize_paths
# qaboard.api imports requests: `qa --help` and shell completion don't need it (tests/test_startup.py)
print_url = lazy_function('.api', 'print_url')
get_outputs = lazy_function('.api', 'get_outputs')
notify_qa_database = lazy_function('.api', 'notify_qa_database')
notify_runs = lazy_function('.api', 'notify_runs')
exit_if_results_refused = lazy_function('.api', 'exit_if_results_refused')
print_auth_error = lazy_function('.api', 'print_auth_error')
from .iterators import iter_inputs, iter_parameters, load_runs_file, iter_runs, rerun_job_options
from .run_command import as_started, pending_run_command, run_command
from .runner_options import batch_job_options, given, lsf_settings, overrides_of_runs, runner_by_default, stop_target
from .payloads import RUN_DATA_FIELDS
from . import disk_full
from .batch_logs import saves_logs, batch_log

# not the project's settings, commit...: commands import them when they run (`current` in qaboard/config.py)
from .config import current, report_config, create_storage, report_missing_storage, storage_needed_by, default_share
from .config import get_default_database, get_default_configuration, default_batch_label, default_platform
from .config import user, is_ci, on_windows  # noqa: F401 (`qa get on_windows`)
from .metrics import METRICS_FILE, normalize, read_metrics_file, resolve_definitions, write_definitions_file, with_default_direction
from .credentials import warn_default_server
from . import analytics
from . import pipelines
from . import __version__
from . import ui



# These read no qaboard.yaml, it may have errors, unless they ask for something of the project themselves:
# - `qa auth`, `runs`, `mcp`, `api`, `agent`, `fetch-artifacts` and `send-batch-log` only talk to the server, e.g. in a
#   pod before it has the commit's qaboard.yaml
# - `qa upload` saves files as a run, also outside a project: it reads --label, --configuration and --platform itself,
#   and says what it misses (qaboard/upload_command.py)
# - `qa project` uses the project's name when there is one
# - `qa collections show other/project:name` and `qa annotations import --project` say their project, else they read this one's
# - `qa sync` sends runs their server didn't get (qaboard/unsent.py), from any folder. `qa sync --input` calls use_project
COMMANDS_WITHOUT_PROJECT = ('annotations', 'auth', 'collections', 'runs', 'mcp', 'api', 'agent', 'fetch-artifacts', 'send-batch-log', 'upload', 'project', 'sync', 'restore', 'completion', 'version')


def log_config(command: str | None) -> None:
  """What qa resolved before it started, for `qa -v`"""
  logger = logging.getLogger('qaboard.config')
  if not logger.isEnabledFor(logging.INFO):
    return
  from .config import project, subproject, commit_id, outputs_commit, artifacts_commit, uploads_files, qatools_config_paths, storage_found
  # not qaboard.api: importing it loads requests, and may exchange a CI token
  from .credentials import default_server
  qaboard_url, qaboard_url_source = default_server()
  logger.info("qa %s: qaboard.yaml %s, project %s%s, commit %s, user %s%s", command,
              ', '.join(str(p) for p in qatools_config_paths) or 'not found', project or '-', f" ({subproject})" if subproject and str(subproject) != '.' else '',
              commit_id or '-', user, ', in CI' if is_ci else '')
  logger.info("server %s (from %s), %s", qaboard_url, qaboard_url_source or 'default',
              'storage: none, runs send their files' if uploads_files else 'storage: shared' if storage_found else 'storage: not found')
  logger.debug("outputs in %s, artifacts in %s", outputs_commit, artifacts_commit)


# Help up to 120 columns, not Click's 80, so commands' summaries aren't cut: narrower terminals still get their width
@click.group(cls=ui.Group, context_settings=dict(max_content_width=120))
@click.pass_context
@click.version_option(__version__, '--version', message='qa, version %(version)s', help="Print qa's version (qa version --json for more).")
@click.option('--platform', default=default_platform, shell_complete=complete_platforms, help="The platform the runs are for, e.g. linux or windows. Default: this computer's.")
@click.option('--configuration', '--config', '-c', 'configurations', multiple=True, shell_complete=complete_configurations, help="A configuration given to run() (context.configs). Repeat it for several.")
@click.option('--label', '-l', default=default_batch_label, help="A name for these results, e.g. a tuning experiment: QA-Board shows them as their own batch.")
@click.option('--tuning', multiple=True, help="Parameters given to run() (context.params), as JSON, e.g. '{\"threshold\": 0.5}'.")
@click.option('--tuning-filepath', type=PathType(), multiple=True, help="A JSON file of parameters, like --tuning.")
@click.option('--annotations', 'annotations_option', help="For `qa run`: its context.annotations, that `qa batch` gives the runs of a batch with `annotations`. JSON, or the path of a JSON file.")
@click.option('--dryrun', is_flag=True, help="Only show what would be done.")
# results are always shared (config.default_share): --share is accepted, for scripts that still give it
@click.option('--share', 'share_flag', is_flag=True, hidden=True)
@click.option('--database', type=PathType(), help="The folder your inputs live in: input paths are relative to it. Default: inputs.database in qaboard.yaml.")
@click.option('--type', 'input_type', shell_complete=complete_input_types, help="The type of the inputs (inputs.types in qaboard.yaml).")
@click.option('--offline', is_flag=True, help="Never contact QA-Board: results stay in output/.")
# Not read from $QA_VERBOSE by Click (auto_envvar_prefix): older scripts set it to anything; qa reads it itself
# (ui.verbose, log_setup). -v: diagnostic logs (qaboard/log_setup.py), what is sent to QA-Board, errors' tracebacks.
@click.option('--verbose', '-v', count=True, allow_from_autoenv=False, help="Say more: -v what qa does, what it sends to QA-Board and errors' tracebacks (like QA_VERBOSE=1), -vv debug logs (each request...), -vvv other libraries' logs too. Or $QA_LOG_LEVEL.")
@click.option('--log-file', type=click.Path(dir_okay=False), help="Also write debug logs to this file. Or $QA_LOG_FILE.")
def qa(ctx, platform, configurations, label, tuning, tuning_filepath, annotations_option, dryrun, share_flag, database, input_type, offline, verbose, log_file):
  """
  Run your code on inputs, and see the results in QA-Board.

  \b
  Examples:
    qa run --input images/a.jpg       # one run
    qa batch my-batch                 # the inputs of a batch, from batches.yaml
    qa --offline batch my-batch       # results stay in output/, not sent to QA-Board
    qa runs <commit page url>         # where a commit's results are
    qa doctor                         # check your setup

  Docs: https://samsung.github.io/qaboard/docs/
  """
  from .log_setup import setup as setup_logs
  setup_logs(verbose, log_file)
  # Click passes `ctx.obj` to downstream commands, we can use it as a scratchpad
  # http://click.pocoo.org/6/complex/
  if not ctx.obj:
    ctx.obj = {}
  if verbose:
    # also for the runs `qa batch` starts
    os.environ['QA_VERBOSE'] = '1'
  # until we know if the command keeps colors in its logs (below): NO_COLOR, FORCE_COLOR, else colors on terminals
  ctx.color = ui.click_color()
  # One usage event per command, sent when it ends (qaboard/analytics.py), never from CI
  analytics.start(ctx.invoked_subcommand, tuning=bool(tuning or tuning_filepath), dryrun=dryrun, offline=offline)
  if ctx.invoked_subcommand not in COMMANDS_WITHOUT_PROJECT:
    use_project(ctx, **ctx.params)


def use_project(ctx, platform, configurations, label, tuning, tuning_filepath, annotations_option, dryrun, database, input_type, offline, **_):
  """
  For the commands that need a project, with the options of `qa` (ctx is its context): reads it (qaboard/config.py),
  stops if something is wrong in it, goes to its folder, and says in ctx.obj what the command works on.
  """
  shows_help = '--help' in sys.argv
  # `qa doctor` says itself what's wrong in qaboard.yaml, and --help always works
  current(lenient=ctx.invoked_subcommand == 'doctor' or shows_help)
  from .config import config, project, project_root, subproject, root_qatools, outputs_commit, artifacts_commit, missing_storage, default_input_type
  log_config(ctx.invoked_subcommand)
  ctx.default_map = {ctx.invoked_subcommand: default_options(ctx.invoked_subcommand)}
  input_type = input_type or default_input_type
  # What's wrong in qaboard.yaml, and the storage's folders. Not for `qa init`, that writes one, nor `qa doctor`, that
  # says it itself and changes nothing. We stop below
  checks_project = ctx.invoked_subcommand not in ('init', 'doctor') and not shows_help
  config_is_wrong = checks_project and report_config()
  if checks_project:
    create_storage()
  # Results always show in QA-Board (config.default_share): only --offline keeps them here, or when qa can't share them
  share, kept_here_because = default_share(offline)
  analytics.note(share=share)
  # said once, not again by the runs `qa batch` starts. A missing storage has its own warning (report_missing_storage)
  if kept_here_because and not missing_storage and ctx.invoked_subcommand in ('run', 'batch', 'optimize') and 'QA_BATCH' not in os.environ and not dryrun and not shows_help:
    ui.warning(f"Results stay in output/, not shown in QA-Board ({kept_here_because}).", hint="`qa --offline` hides this.")
  if share and checks_project:
    warn_default_server()
  # Local runs save their results in output/: only some commands need the storage
  needed_by = storage_needed_by(ctx.invoked_subcommand, share, is_ci)
  if ctx.invoked_subcommand in ('batch', 'optimize'):
    # they check it once they know if they run locally: with --commit, QA-Board starts the batch (see check_storage)
    ctx.obj['storage_needed_by'] = needed_by
    storage_is_missing = False
  else:
    storage_is_missing = report_missing_storage(needed_by)
  # We want all paths to be relative to top-most qaboard.yaml
  # it should be located at the root of the git repository
  if config_is_wrong:
    if not root_qatools:
      # no qaboard.yaml: report_config said it
      sys.exit(1)
    ui.fail("Fix the error(s) above in qaboard.yaml", hint="`qa doctor` checks qaboard.yaml and says how to fix it.")
  if storage_is_missing:
    sys.exit(1)
  if root_qatools and root_qatools != Path().resolve() and not shows_help and ctx.invoked_subcommand != 'init':
    ctx.obj['previous_cwd'] = os.getcwd()
    click.echo(click.style("Working	directory changed to: ", fg='blue') + click.style(str(root_qatools), fg='blue', bold=True), err=True)
    os.chdir(root_qatools)

  # We want open permissions on outputs and artifacts
  # it makes collaboration among multiple users / automated tools so much easier...
  os.umask(0)

  ctx.obj['project'] = project
  ctx.obj['project_root'] = project_root
  ctx.obj['subproject'] = subproject
  ctx.obj['user'] = user
  ctx.obj['dryrun'] = dryrun
  ctx.obj['share'] = share
  ctx.obj['offline'] = offline

  ctx.obj['outputs_commit'] = outputs_commit
  ctx.obj['artifacts_commit'] = artifacts_commit
  ctx.obj['ci_commit_dir'] = artifacts_commit # backward compat for some projects' tests
  ctx.obj['commit_ci_dir'] = artifacts_commit # backward compat for some projects' tests
  # Note: to support multiple databases per project,
  # either use / as database, or somehow we need to hash the db in the output path. 
  ctx.obj['raw_batch_label'] = label
  ctx.obj['batch_label'] = label if (not share or is_ci) else f"@{user}| {label}"
  ctx.obj['platform'] = platform

  ctx.obj['input_type'] = input_type
  # `qa doctor` says when the input type is unknown
  known_type = input_type in ('default', pipelines.PIPELINE_TYPE) or input_type in ((config.get('inputs') or {}).get('types') or {})
  ctx.obj['inputs_settings'] = get_settings(input_type if known_type or ctx.invoked_subcommand != 'doctor' else 'default', config)
  if database:
    # --database s3://bucket/folder: the folder that stands for it on this machine (qaboard/bucket_inputs.py)
    from .bucket_inputs import location as bucket_location
    database = bucket_location(database) or database
  ctx.obj['database'] = database if database else get_default_database(ctx.obj['inputs_settings'])
  # configuration singular is for backward compatibility to a time where there was a single str config
  ctx.obj['configuration'] = ':'.join(configurations) if configurations else get_default_configuration(ctx.obj['inputs_settings'])
  # we should refactor the str configuration away completely, and do a much simpler parsing, like
  #   deserialize_config = lambda configurations: return [maybe_json_loads(c) for c in configurations]
  ctx.obj['configurations'] = deserialize_config(ctx.obj['configuration'])

  # When the tuning contains a field named "_configs", it will be added to the context.configs
  # and not exposed as par of the regular .params mapping used for tuning. Otherwise there is no
  # way to do tuning when we want to tune "str" values
  #   --tuning '"hello"' --tuning '{"key": "value"}' --tuning '["world"]'
  #   => {'_configs': ['hello', 'world'], 'key': 'value'}
  # If the user would want [base,tuning] vs [base], he can try the tuning search
  #   _config: [["base", "tuning"], "base"]
  ctx.obj['extra_parameters'] = {}
  def process_tuning(params_str, origin):
    try:
      params = json.loads(params_str)
    except ValueError as e:
      ui.fail(f"{origin} is not valid JSON: {e}", hint="""Give a JSON object, e.g. --tuning '{"threshold": 0.5}'""")
    if isinstance(params, str):
      if "_configs" not in ctx.obj['extra_parameters']:
        ctx.obj['extra_parameters']["_configs"] = []
      ctx.obj['extra_parameters']["_configs"].append(params)
    elif isinstance(params, list):
      if "_configs" not in ctx.obj['extra_parameters']:
        ctx.obj['extra_parameters']["_configs"] = []
      ctx.obj['extra_parameters']["_configs"].extend(params)
    else:
      from .utils import merge
      merge(params, ctx.obj['extra_parameters'])

  for tp in tuning_filepath:
    process_tuning(tp.read_text(), f"--tuning-filepath {tp}")
  for t in tuning:
    process_tuning(t, f"--tuning {t!r}")

  if annotations_option:
    from .run_annotations import from_option
    try:
      # not in ctx.obj, that is sent to QA-Board: there can be thousands
      ctx.meta['annotations'] = from_option(annotations_option)
    except ValueError as e:
      ui.fail(f"--annotations: {e}")

  # batch runs will override this since batches may have different configurations
  ctx.obj['batch_conf_dir'] = make_batch_conf_dir(outputs_commit, ctx.obj['batch_label'], platform, ctx.obj['configurations'], ctx.obj['extra_parameters'], share)
  ctx.obj['batch_dir'] = make_batch_dir(outputs_commit, ctx.obj['batch_label'], platform, ctx.obj['configurations'], ctx.obj['extra_parameters'], share)

  os.environ.update({
    "QA_LABEL": ctx.obj['raw_batch_label'],
  })

  # For convenience, we allow users to change environment variables using {ENV: {VAR: value}}
  # in configurations or tuning parameters
  environment_variables = {}
  for c in ctx.obj['configurations']:
    if not isinstance(c, dict): continue
    if 'ENV' in c: environment_variables.update(c['ENV'])
  if 'ENV' in ctx.obj['extra_parameters']:
    environment_variables.update(ctx.obj['extra_parameters']['ENV'])
  os.environ.update(environment_variables)

  # colors in log files colors will be interpreted in the UIs
  ctx.obj['color'] = is_ci or share
  # `qa run` saves what it prints in the run's log, that QA-Board shows with its colors: they stay, even piped.
  # Elsewhere, colors only on terminals (and never with NO_COLOR): ui.click_color
  ctx.color = ui.click_color(keeps_log_colors=bool(ctx.obj['color']) and ctx.invoked_subcommand in ('run', 'postprocess'))


def saves_attempts(qa_context, custom_output=None) -> bool:
  """
  Whether a run that is done again is saved in a new directory (qaboard/attempts.py): results saved in the storage
  (CI, --share), unless the project opts out (outputs.reruns: in-place). Local runs, in the working directory's
  output/, and runs with their own --output are done again in place.
  """
  from .config import config, uploads_files
  if uploads_files:
    # their files are in this computer's output/ folder, done again in place; the server replaces what it has
    return False
  return bool(is_ci or qa_context.get('share')) and not custom_output and attempts.reruns_mode(config) != attempts.IN_PLACE



def _run_on_option(f):
  from .on_server import run_on_option
  return run_on_option(f)

@qa.command()
@click.option('-i', '--input', 'input_path', type=PathType(), shell_complete=complete_inputs, help='Path of the input/recording/test we should work on, relative to the database directory.')
@click.option('-o', '--output', 'output_path', type=PathType(), default=None, help='Custom output directory path.')
@click.option('--json', 'as_json', is_flag=True, help="Print the value as JSON, e.g. a string in quotes or a list (paths as strings).")
@click.argument('variable')
@click.pass_context
def get(ctx, input_path, output_path, as_json, variable):
  """Print the value of a variable, e.g. commit_id or output_dir. Mostly for debugging."""
  from .config import config
  # backward compatibility
  if variable == "branch_ci_dir":
    variable = "artifacts_branch_root"
  if variable == "commit_ci_dir":
    variable = "outputs_commit"
  # Not locals().update(): since python 3.13 (PEP 667) it doesn't change the function's variables
  variables = {**globals(), **vars(current()), **locals(), **ctx.obj}
  try:
    run_context = RunContext.from_click_run_context(ctx, config)
    variables.update(run_context.asdict())
  except Exception:
    pass

  if variable in variables:
    if as_json:
      from .json_output import print_json
      print_json(variables[variable])
    else:
      print(variables[variable])
  else:
    ui.fail(f"Unknown variable: {variable}", hint="e.g. `qa get commit_id`, `qa get outputs_commit`, `qa get --input <input> output_dir`.")




# What `qa run` and `qa batch` only use once the project's code ran, maybe hours after they started
USED_AT_THE_END = ('active_run', 'api', 'filters', 'git_hosts', 'heartbeat', 'http_client', 'media', 'notify', 'process_exit',
                   'reporting', 'results', 'series', 'site_config', 'site_hooks', 'system_metrics', 'targets', 'unsent', 'upload')

def load_what_the_end_uses(sends_results: bool) -> None:
  """
  Imports now what we'd import after the project's code ran. When qaboard is upgraded in the meantime (an environment
  people share), the modules of the new version don't work with those we already loaded: the run's results were lost.
  tests/test_cli.py checks that nothing is missing.
  """
  from importlib import import_module
  for name in USED_AT_THE_END:
    import_module(f'.{name}', __package__)
  if sends_results:
    # those modules import it when they send something. Slow: 40 ms
    import requests  # noqa: F401
  # and the site package's, that it calls
  from . import manifests, site_hooks
  manifests.site_manifests()
  site_hooks.after_run_hooks()


@qa.command(context_settings=dict(
    ignore_unknown_options=True,
    allow_interspersed_args=False,
))
@click.pass_context
@click.option('-i', '--input', 'input_path', required=True, type=PathType(), shell_complete=complete_inputs, help='Path of the input/recording/test we should work on, relative to the database directory.')
@click.option('-o', '--output', 'output_path', type=PathType(), default=None, help='Custom output directory path.')
@click.option('--keep-previous', is_flag=True, help="Don't clean previous outputs before the run.")
@click.option('--no-postprocess', is_flag=True, help="Don't do the postprocessing.")
@click.option('--save-manifests-in-database', is_flag=True, help="Save the input and outputs manifests in the database.")
@click.argument('forwarded_args', nargs=-1, type=click.UNPROCESSED)
def run(ctx, input_path, output_path, keep_previous, no_postprocess, forwarded_args, save_manifests_in_database):
    """
    Run your code on one input, and save its outputs and metrics.

    \b
    Examples:
      qa run --input images/a.jpg
      qa run -i images/a.jpg --threshold 0.5    # what follows the input is given to run() (context.forwarded_args)
      qa -c fast --tuning '{"threshold": 0.5}' run -i images/a.jpg
      qa --offline run -i images/a.jpg          # results stay in output/

    It calls the run() function of the entrypoint in qaboard.yaml (project.entrypoint). The last line it prints on
    stdout is the run's metrics, as JSON. Exits with 1 if the run failed.
    """
    from .config import config, project
    load_what_the_end_uses(sends_results=not ctx.obj.get('offline'))
    ctx.params["forwarded_args"] = [
      *ctx.params["forwarded_args"],
      *ctx.obj.get("forwarded_args", []),
    ]
    run_context = RunContext.from_click_run_context(ctx, config)
    if INPUT_ANNOTATIONS in run_context.extra_parameters and 'annotations' not in ctx.meta:
      # it would replace the run that had them
      ui.fail("This run is one of a batch with `annotations`, and its command doesn't have them: its results would be scored against nothing.",
              hint="Start it with `qa batch`, or copy the whole command it prints, with its --annotations.")
    keep_previous = keep_previous or 'QABOARD_RUN_KEEP' in os.environ

    # Results saved in the storage are not replaced in place: a run that is done again gets its own directory,
    # the one `qa batch` reserved if it started us, and the previous attempt's files are removed
    new_attempt = saves_attempts(ctx.obj, custom_output=output_path) and not keep_previous
    if new_attempt:
      run_context.output_dir = attempts.reserve_or_keep(run_context.output_dir)
      ctx.obj["output_directory"] = run_context.output_dir
    # while we clean the previous outputs: start_local_changes waits for it
    begin_local_changes(run_context)

    if run_context.output_dir.exists():
    # Usually we want to remove any files already present in the output directory.
    # It avoids issues with remaining state... This said,
    # In some cases users want to debug long, multi-stepped runs, for which they have their own caching
      if not keep_previous:
        # TODO: check in the database the status of the run?
        if output_path and (other_run := attempts.run_inside(run_context.output_dir)):
          ui.fail(
            f"--output {run_context.output_dir} has other runs' results, like {other_run}: starting a run there would delete them.",
            hint="Give the run a folder of its own, or use --keep-previous to delete nothing.",
          )
        # Keeps the log files runners redirected our output to (e.g. log.lsf.txt with LSF job arrays)
        clean_output_dir(run_context.output_dir)
    run_context.output_dir.mkdir(parents=True, exist_ok=True)
    if new_attempt:
      # the previous attempt's log is kept here, as log.attempt<N>.txt
      attempts.remove_previous(run_context.output_dir)

    with (run_context.output_dir / 'run.json').open('w') as f:
      json.dump({
        # run_context.database is always made absolute, we keep it relative if given so
        # (in a bucket: its URL, like QA-Board is told)
        "database": str(bucket_inputs.name_of(ctx.obj["database"])),
        "input_path": str(run_context.rel_input_path),
        "input_type": run_context.type,
        "configurations": run_context.configurations,
        "extra_parameters": run_context.extra_parameters,
        "platform": run_context.platform,
        **annotations_in_folder(run_context),
      }, f, sort_keys=True, indent=2, separators=(',', ': '))

    # Without this, we can only log runs from `qa batch`, on linux, via LSF
    # this redirect is not 100% perfect, we don't get stdout from C calls
    # if not 'LSB_JOBID' in os.environ: # When using LSF, we usally already have incremental logs
    with redirect_std_streams(run_context.output_dir / 'log.txt', color=ctx.obj['color']):
      # Help reproduce qa runs with something copy-pastable in the logs
      if is_ci:
        click.secho(' '.join(['qa', *map(quote, sys.argv[1:])]), fg='cyan', bold=True)
      click.echo(click.style("Outputs: ", fg='cyan') + click.style(str(run_context.output_dir), fg='cyan', bold=True), err=True)
      print_url(ctx)

      run_context.started_at, run_context.keep_previous = time.time(), keep_previous
      # Interrupted while it starts, e.g. while the server is slow to answer, the run fails like during run()
      with interrupted_by_sigterm():
        try:
          # what the run uses of its machine, sent with heartbeats and its end, plotted from system.series.json
          start_system_metrics(run_context, resume=keep_previous)
          start_local_changes(run_context)
          input_git = input_in_git(ctx.obj["database"], run_context)
          qa_run_data = None
          if not ctx.obj['offline']:
              # the run's public id, ours until QA-Board answers: sent with each of the run's requests (qaboard/payloads.py)
              choose_public_id(ctx, run_context)
              # heartbeat: we say every few minutes that the run still runs, else the server fails it (qaboard/heartbeat.py)
              # The collection of the run's input: `qa batch` says it (or that there's none) when it creates the run
              # (run_context.obj). Runs send nothing about it, not to erase it, whatever the runner forwards.
              qa_run_data = notify_qa_database(**{k: v for k, v in ctx.obj.items() if k not in RUN_DATA_FIELDS}, is_pending=True, is_running=True, keep_previous=keep_previous, heartbeat=True,
                                               data={**attempts.kept_logs_data(run_context.output_dir), **local_changes_data(), **input_git, **saved_artifacts()})
              if qa_run_data:
                run_context.id = qa_run_data["id"]
                run_context.server_started_at = qa_run_data.get("started_at")
                confirm_public_id(ctx, run_context, qa_run_data)
                print_run_url(ctx, run_context)
                run_reporter(run_context).start(run_context.id)
                if input_previews.enabled(config):
                  run_reporter(run_context).send_input_preview(qa_run_data, Path(project).as_posix(), run_context.input_path)
              # in CI, results QA-Board refuses are lost: don't compute them
              exit_if_results_refused()
          save_local_changes(run_context, qa_run_data, offline=ctx.obj['offline'])
        except KeyboardInterrupt:
          mark_aborted(run_context)
          raise

      os.environ[RUN_DIR_VARIABLE] = str(run_context.output_dir)
      # LSF sends SIGINT then SIGTERM when users bkill the job or it uses too much memory, before a SIGKILL:
      # we say the run failed, or QA-Board would show it as running
      with interrupted_by_sigterm():
        try:
          start = time.time()
          cwd = os.getcwd() 

          try:
            if pipelines.is_builtin(run_context.type, config):
              runtime_metrics: dict | None = pipelines.run_pipeline(run_context)
            else:
              # (a collection's member about a region of its input: does run() read which?)
              region_use.watch(run_context)
              runtime_metrics = entrypoint_module(config).run(run_context)
          except Exception as e:
            exc_type, exc_value, exc_traceback = sys.exc_info()
            # the traceback of the project's code: it says where to fix it
            ui.error(f"Your `run` function raised an exception: {e!r}")
            run_context.error = f"{type(e).__name__}: {e}"
            try:
              exc_type, exc_value, exc_traceback = sys.exc_info()
              ui.echo(''.join(traceback.format_exception(exc_type, exc_value, exc_traceback)), fg='red')
            except Exception as e: # debug strange stale file errors, ideally remove this...
              ui.error(str(e))
            runtime_metrics = {'is_failed': True}
          except SystemExit as e:
            # run() exited instead of returning: the run ends here, and we still save what it did
            if e.code not in (None, 0):
              ui.error(f"Your `run` function exited with {e.code}")
            runtime_metrics = {'is_failed': e.code not in (None, 0)}

          if not runtime_metrics:
            runtime_metrics = {"is_failed": False}

          if not isinstance(runtime_metrics, dict):
            ui.error(f"Your `run` function did not return a dict, but {runtime_metrics!r}", hint="Return the run's metrics, e.g. {\"is_failed\": False, \"loss\": 0.1}, or None.")
            runtime_metrics = {'is_failed': True}

          runtime_metrics['compute_time'] = time.time() - start
          # we measure run(): postprocess() comes after, and system.series.json is final when the outputs' manifest is made
          stop_system_metrics()
          # those the project wants as metrics. What run() returns wins
          runtime_metrics = {**measured_metrics(), **runtime_metrics}

          # avoid issues if code in run() changes cwd
          if os.getcwd() != cwd:
            os.chdir(cwd)

          # the project's postprocess() is written for its own runs: pipelines save their metrics themselves (metrics.json)
          skip_postprocess = no_postprocess or runtime_metrics.get('is_failed', False) or pipelines.is_builtin(run_context.type, config)
          metrics = postprocess_(runtime_metrics, run_context, skip=skip_postprocess, save_manifests_in_database=save_manifests_in_database, print_summary=True)
          exit_if_results_refused()
          if metrics['is_failed']:
            sys.exit(1)
          # in CI, results the server doesn't have are lost
          if (files_not_sent() or run_end_not_sent()) and is_ci:
            if run_end_not_sent():
              ui.error("QA-Board doesn't know how the run ended: it shows it as running, then failed.")
            sys.exit(1)
        except KeyboardInterrupt:
          mark_aborted(run_context)
          raise
        except Exception:
          # a bug of qa's, or of the project's metrics: QA-Board must still hear that the run ended
          if not getattr(run_context, 'end_sent', False):
            mark_aborted(run_context, message="qa could not save the run's results: marked as failed.")
          raise


def annotations_in_folder(run_context) -> dict:
  """In the run's run.json: all the annotations it got, that QA-Board keeps in part, and what tells whether they changed (run_annotations.same_as)"""
  from .run_annotations import told
  used = told(run_context.annotation, run_context.annotations, run_context.annotations_at)['annotations_used']
  return {'annotation': run_context.annotation, 'annotations': run_context.annotations, 'annotations_used': used} if used else {}


def choose_public_id(ctx, run_context) -> None:
  """
  `qa run` chooses the run's public id (qaboard/public_ids.py) before QA-Board knows the run: its requests send it
  (ctx.obj is what they send), so that one sent again after a timeout finds the run instead of making another.
  """
  from .public_ids import new_public_id
  run_context.public_id = new_public_id()
  ctx.obj['public_id'] = run_context.public_id


def confirm_public_id(ctx, run_context, answer: dict) -> None:
  """
  The public id QA-Board answered is the run's: ours for a new run, its own for a run it knew (queued by `qa batch`,
  or done again), none from servers older than public ids (links then use the integer id).
  """
  from .public_ids import is_public_id
  public_id = answer.get('public_id')
  run_context.public_id = public_id if is_public_id(public_id) else None
  if ctx is None:
    return
  if run_context.public_id:
    ctx.obj['public_id'] = run_context.public_id
  else:
    ctx.obj.pop('public_id', None)


def print_run_url(ctx, run_context) -> None:
  """The run's own page, once QA-Board said which id it has: in the run's log, and the CI's"""
  from .api import run_url
  url = run_url(ctx.obj, run_context.id, run_context.public_id)
  if url:
    click.echo(click.style("Run: ", fg='cyan') + click.style(url, fg='cyan', underline=True), err=True)


# What the run uses of its machine (qaboard/system_metrics.py). One run per process.
# process-wide: reset for tests by qaboard/_testing.py reset_process_state()
_system_metrics = None


def start_system_metrics(run_context, resume=False):
  """
  Samples what the run uses of its machine, unless the project or $QA_SYSTEM_METRICS turned it off.
  `resume`: after the samples already in its folder (--keep-previous)
  """
  from .config import config
  global _system_metrics
  from . import system_metrics
  if _system_metrics is None and system_metrics.enabled(config):
    try:
      _system_metrics = system_metrics.SystemMetrics(run_context.output_dir, interval=system_metrics.interval(), resume=resume).start()
    except Exception as e:  # e.g. no thread left: the run matters more
      ui.warning(f"Can't measure what the run uses of its machine: {e!r}")
  return _system_metrics


def stop_system_metrics():
  """The last sample: the summary stays the same after"""
  if _system_metrics is not None:
    _system_metrics.stop()


def measured_metrics() -> dict:
  """What qa measured that is a metric of the run: `outputs: {system_metrics: [peak_memory]}`, none by default"""
  if _system_metrics is None:
    return {}
  from . import system_metrics
  from .config import config
  names, unknown = system_metrics.metrics_asked(config)
  if unknown:
    ui.warning(f"outputs.system_metrics in qaboard.yaml: {', '.join(unknown)} can't be a metric. Use: {', '.join(system_metrics.METRICS)}")
  return system_metrics.run_metrics(_system_metrics.summary(), names)


def resources_report() -> dict:
  """What the server keeps as data.resources: with each heartbeat, and with the run's end"""
  return {"resources": _system_metrics.summary()} if _system_metrics is not None else {}


# What the run changed in its repository, compared with its commit (qaboard/local_changes.py). One run per process.
# process-wide: reset for tests by qaboard/_testing.py reset_process_state()
_local_changes = None
# ... while it is captured in the background (a Future), from begin_local_changes
_local_changes_pending = None


def _for_run(output_dir):
  from . import local_changes
  from .config import config, commit_id, repo_root, project_dir, is_in_git_repo
  project_output = project_dir / 'output' if project_dir else None
  return local_changes.ForRun(
    (config.get('outputs') or {}).get('local_changes'),
    repo_root=repo_root if is_in_git_repo else None,
    is_ci=is_ci,
    commit=commit_id,
    ignore=local_changes.inside(repo_root, [project_output, output_dir]),
  )


def begin_local_changes(run_context):
  """Starts capturing the local changes in the background, once the run's folder is known: start_local_changes waits"""
  global _local_changes_pending
  from . import local_changes
  from .config import config, is_in_git_repo
  if _local_changes is not None or _local_changes_pending is not None or not is_in_git_repo:
    return
  # off, e.g. in CI unless $QA_LOCAL_CHANGES says otherwise: no thread, no git
  if local_changes.settings((config.get('outputs') or {}).get('local_changes'), is_ci=is_ci)[0].level == 'off':
    return
  _local_changes_pending = local_changes.in_background(_for_run, run_context.output_dir)


def start_local_changes(run_context):
  """What the run's code differs from its commit by: per run, or what `qa batch` captured when it started"""
  global _local_changes, _local_changes_pending
  if _local_changes is None:
    pending, _local_changes_pending = _local_changes_pending, None
    _local_changes = pending.result() if pending is not None else _for_run(run_context.output_dir)
    for problem in _local_changes.problems:
      ui.warning(problem)
  return _local_changes


def save_local_changes(run_context, answer=None, offline=False):
  """
  Saves the patches in the run's folder, as far as the server allows (its answer when the run started, or later:
  tell_run_started). The runs of a batch say it only when the code changed since the batch said it.
  """
  from . import local_changes
  if _local_changes is None or _local_changes.capture is None:
    return
  state = _local_changes.save(run_context.output_dir, (answer or {}).get('local_changes_level'), unanswered=not offline and answer is None)
  if 'QA_BATCH' in os.environ and not _local_changes.changed_since_batch:
    return
  patch = run_context.output_dir / local_changes.PATCH_FILE
  try:
    saved_in = os.path.relpath(patch) if patch.exists() else None
  except ValueError:  # another drive, on Windows
    saved_in = str(patch)
  # a run in the storage: its absolute path, not ../../../mnt/...
  if saved_in and saved_in.startswith('..'):
    saved_in = str(patch)
  line = local_changes.describe(state, saved_in=saved_in)
  if line:
    click.secho(f"Local changes: {line}", fg='cyan', err=True)


# What `qa batch` captures for its runs, while it lists them (a Future of (capture, where it is shared))
_shared_local_changes = None


def share_local_changes():
  """
  Starts capturing the local changes once for the runs of a batch, unless a batch that started this one did. They
  read it from $QA_LOCAL_CHANGES_STATE, which shared_local_changes_ready() sets before they start. Returns what to
  restore with restore_local_changes.
  """
  global _shared_local_changes
  from . import local_changes
  from .config import config, commit_id, repo_root, project_dir, is_in_git_repo
  # e.g. from an earlier batch of this process that stopped before its runs started
  _shared_local_changes = None
  previous = os.environ.get(local_changes.ENV_STATE)
  if previous is not None or not is_in_git_repo:
    return previous
  settings, _ = local_changes.settings((config.get('outputs') or {}).get('local_changes'), is_ci=is_ci)
  if settings.level == 'off':
    return None
  project_output = project_dir / 'output' if project_dir else None

  def capture_and_share():
    captured = local_changes.capture(repo_root, settings, ignore=local_changes.inside(repo_root, [project_output]))
    if captured is None or (captured.state.get('head') and captured.state['head'] != commit_id):
      return None, None
    return captured, local_changes.share(captured)
  _shared_local_changes = local_changes.in_background(capture_and_share)
  return None


def shared_local_changes_ready():
  """Waits for what share_local_changes() captures, before the batch's runs start"""
  global _shared_local_changes
  from . import local_changes
  pending, _shared_local_changes = _shared_local_changes, None
  if pending is None:
    return
  captured, path = pending.result()
  if captured is None:
    return
  if path is not None:
    os.environ[local_changes.ENV_STATE] = str(path)
  line = local_changes.describe(captured.state, batch=True)
  if line:
    click.secho(f"Local changes: {line}", fg='cyan', err=True)


def restore_local_changes(previous):
  from . import local_changes
  if previous is None:
    os.environ.pop(local_changes.ENV_STATE, None)
  else:
    os.environ[local_changes.ENV_STATE] = previous


def input_in_git(database, run_context) -> dict:
  """
  For inputs in the repository (a relative database): warns when the run's commit doesn't have the input as it is
  (git.input_git_state), and what the server keeps as data.input_git, null when it does (it forgets an older state)
  """
  from .config import is_in_git_repo, repo_root
  from .git import input_git_state, input_git_warning
  if database is None or Path(database).is_absolute() or not is_in_git_repo:
    return {}
  state = input_git_state(Path(run_context.database) / run_context.rel_input_path, repo_root)
  if state:
    ui.warning(input_git_warning(state, run_context.rel_input_path))
  return {"input_git": state}


def saved_artifacts() -> dict:
  """
  What the server keeps as data.artifacts: the hash of the saved artifacts the run runs from (a batch the server
  started, a redo), null from a checkout. They can be saved again for the same commit: runs then differ, and say it.
  """
  from .commit_artifacts import folder_hash
  from .config import current
  try:
    return {"artifacts": folder_hash(current().project_dir)}
  except (OSError, TypeError) as e:
    logger.debug("could not read the artifacts' manifests: %s", e)
    return {}


def local_changes_data() -> dict:
  """What the server keeps as data.local_changes"""
  return _local_changes.data() if _local_changes is not None else {}


# What `qa run` tells the server besides its results (qaboard/reporting.py): every few minutes that the run still
# runs, and without a storage shared with it, the run's files: its log as it goes, everything when it ends. One run per process.
# process-wide: reset for tests by qaboard/_testing.py reset_process_state()
_reporter = None


def sends_files(qa_context) -> bool:
  """Whether the run's files are sent to the server: shared runs, when there is no storage shared with it"""
  from .config import uploads_files
  return bool(uploads_files and (is_ci or qa_context.get('share')) and not qa_context.get('offline') and not qa_context.get('dryrun'))


def run_reporter(run_context):
  """The run's reporter, created the first time"""
  from .config import config
  global _reporter
  if _reporter is None:
    from .api import qaboard_url
    from .reporting import RunReporter
    log = run_context.output_dir / 'log.txt'
    _reporter = RunReporter(qaboard_url, run_context.output_dir, uploads=sends_files(run_context.obj), live=(config.get('outputs') or {}).get('live'),
                            # with what the run printed last, e.g. that it failed
                            before_log=lambda: wait_for_the_log(log), extra=resources_report)
  return _reporter


def files_not_sent() -> bool:
  """Whether the server doesn't have all the run's files, after finish_upload"""
  return _reporter is not None and bool(_reporter.files_missing)


# set by notify_run_ended when the server should have heard how the run ended, and didn't
# process-wide: reset for tests by qaboard/_testing.py reset_process_state()
_run_end_lost = False


def run_end_not_sent() -> bool:
  """Whether the server never got the run's end, after notify_run_ended (refusals: exit_if_results_refused)"""
  from .api import results_refused
  return _run_end_lost and not results_refused


def wait_for_the_log(log: Path, timeout: float = 1.0, quiet: float = 0.1):
  """A thread copies what the run prints to its log (qaboard/fd_tee.py): what was just printed may not be there yet"""
  for stream in (sys.stdout, sys.stderr):
    try:
      stream.flush()
    except (AttributeError, OSError, ValueError):
      pass
  deadline, size = time.monotonic() + timeout, None
  while time.monotonic() < deadline:
    current = log.stat().st_size if log.exists() else 0
    if current == size:
      return
    size = current
    time.sleep(quiet)


def tell_run_started(run_context):
  """
  For runs that end while the server never heard of them, it didn't answer when they started: tells it that the run
  runs. Its answer says how much it takes of the local changes: their patches are saved now, as captured when the run
  started. Returns the run's id, None if the server doesn't take the run.
  """
  # In a shared storage, its files are there already. Else those the server may have are an earlier attempt's, that only
  # runs with --keep-previous continue
  keep_previous = getattr(run_context, 'keep_previous', False) or not sends_files(run_context.obj)
  started = notify_qa_database(**run_context.obj, is_pending=True, is_running=True, keep_previous=keep_previous, heartbeat=True)
  if not started:
    return None
  run_context.id = started["id"]
  run_context.server_started_at = started.get("started_at")
  confirm_public_id(run_context.click_context, run_context, started)
  if _local_changes is not None and _local_changes.withheld:
    save_local_changes(run_context, started)
  return started["id"]


def finish_upload(run_context):
  """Sends the run's files before telling the server that it ended: finished runs' files don't change"""
  if not sends_files(run_context.obj):
    return
  reporter = run_reporter(run_context)
  if reporter.finished:
    return

  # if the server didn't answer when the run started: it has to know the run, as running, to take its files
  if reporter.finish(create=lambda: tell_run_started(run_context)):
    click.secho(f"Sent {reporter.uploader.sent_files} files to QA-Board ({reporter.uploader.sent_bytes / 1e6:.1f} MB)", fg='cyan', err=True)
  elif reporter.uploader is None:
    ui.error(f"QA-Board doesn't have the files of the run: it didn't take the run. They are in {run_context.output_dir}")
    return
  else:
    ui.error("\n".join(["QA-Board doesn't have all the files of the run:", *(f"- {problem}" for problem in reporter.problems())]))
  # what we just printed, in the log the web app shows
  reporter.send_log()


def send_results(run_context, **kwargs):
  """
  The run ended: sends its files, then how it ended. First, saves in its folder what `qa sync` can send later: it goes
  once QA-Board has everything (qaboard/unsent.py)
  """
  from . import unsent
  from .api import as_json, data_to_send, qaboard_url
  obj = run_context.obj

  def keep(reason, sending=False):
    try:
      payload = json.loads(as_json(data_to_send({**obj, **run_end(kwargs)})))
      unsent.save(run_context.output_dir, server=qaboard_url, payload=payload, uploads_files=sends_files(obj), run_id=getattr(run_context, 'id', None),
                  reason=reason, started_at=getattr(run_context, 'started_at', None), server_started_at=getattr(run_context, 'server_started_at', None), sending=sending)
    except Exception as e:  # the run's files are what matters, and they are there
      ui.warning(f"Could not save the run to send it later with `qa sync`: {e!r}")

  # why the run failed, when it was stopped. Not when it's only the sending that was
  if getattr(run_context, 'results', None) is None and (kwargs.get('is_failed') or (kwargs.get('metrics') or {}).get('is_failed')):
    if why := stopped.reason(getattr(run_context, 'started_at', None)):
      kwargs['data'] = {**(kwargs.get('data') or {}), 'stopped': why}
    elif error := getattr(run_context, 'error', None):
      # in a line, for lists of runs: the log has the traceback
      kwargs['data'] = {**(kwargs.get('data') or {}), 'error': error.strip()[:300]}
  # if it's interrupted, mark_aborted ends it with those
  run_context.results = kwargs
  shared = is_ci or obj.get('share')
  if shared:
    keep('it was stopped before QA-Board had everything', sending=True)
  finish_upload(run_context)
  answer = notify_run_ended(run_context, **kwargs)
  if _reporter is not None and _reporter.uploader is not None and _reporter.uploader.refused is None:
    # (when the server took no file, we said why)
    storage_quota.warn(storage_quota.quota_in(answer))
  if not shared:
    return
  if answer is not None and not files_not_sent():
    unsent.discard(run_context.output_dir)
    return
  keep('not all its files were sent' if answer is not None else "QA-Board didn't take how it ended")
  if not is_ci:
    ui.show_hint(f"To send it later: qa sync {quote(str(run_context.output_dir))}")


def run_end(fields) -> dict:
  """What the server is told when the run ends: `fields`, with what qa measured"""
  data = dict(fields.get('data') or {})
  if _reporter is not None and _reporter.uploads:
    # the run's page and `qa batch` can say so. None when it has them all: the server keeps the `data` of an earlier end
    data['files_missing'] = _reporter.files_missing
  if _system_metrics is not None:
    data.update(resources_report())
  data.update(local_changes_data())
  return {**fields, **({'data': data} if data else {}), 'is_pending': False, 'is_running': False}


def notify_run_ended(run_context, **kwargs):
  """
  Tells the server that the run ended (after `finish_upload`), then stops reporting. If it refused that, it still
  has why, in the log
  """
  global _run_end_lost
  if _local_changes is not None and _local_changes.withheld and not sends_files(run_context.obj):
    # in a shared storage, we ask how much the server takes of the local changes before the run's end, which says
    # where their patches are (finish_upload did for the runs that send their files). Not when it refused the run
    from .api import results_refused
    if not results_refused:
      tell_run_started(run_context)
  answer = notify_qa_database(**run_context.obj, **run_end(kwargs))
  run_context.end_sent = True
  obj = run_context.obj
  # runs in a shared storage keep their files: like files not sent, only uploads fail CI for it
  _run_end_lost = answer is None and sends_files(obj)
  if _reporter is not None:
    _reporter.ended(known=answer is not None)
  return answer


def mark_aborted(run_context, message=None):
  """
  Saves that the run failed after it was interrupted, in metrics.json and in QA-Board. If it was only sending its
  results, it ended as they say, without the files that weren't sent.
  """
  from .http_client import stop_waiting
  with ignored_signals():
    # we were asked to stop: QA-Board hears it now, or later with `qa sync`
    stop_waiting()
    if message is None and (results := getattr(run_context, 'results', None)) is not None:
      ui.error("Interrupted while qa was sending the run's results.")
      send_results(run_context, **results)
      stop_system_metrics()
      return
    why = stopped.reason(getattr(run_context, 'started_at', None))
    ui.error(message or f"The run was aborted{f', {why}' if why else ''}: marked as failed.")
    metrics_path = run_context.output_dir / 'metrics.json'
    metrics = {}
    try:
      if metrics_path.exists():
        metrics, _ = read_metrics_file(metrics_path)
    except (OSError, ValueError):
      pass
    metrics['is_failed'] = True
    try:
      with metrics_path.open('w') as f:
        json.dump(metrics, f, sort_keys=True, indent=2, separators=(',', ': '))
    except OSError as e:
      ui.error(f'Could not write {metrics_path}: {e}')
    # e.g. LSF stops jobs that use too much memory, with SIGINT/SIGTERM, and SIGKILL a few seconds later: the server
    # hears first, with what the run used until its last sample
    if not run_context.obj.get('offline') and not run_context.obj.get('dryrun'):
      send_results(run_context, metrics=metrics, is_failed=True)
    stop_system_metrics()


def metric_value(value):
  """`json.dumps`'s `default`: metrics that aren't plain JSON, e.g. numpy's"""
  from .active_run import jsonable
  return jsonable(value)


def print_metrics(metrics: dict, definitions: dict | None = None) -> None:
  """
  The run's metrics, as JSON on one line of stdout, uncolored: the last line `qa run`, `qa postprocess` and
  `qa sync --input` print there, for scripts and agents. Whether the run failed, or misses its targets, is said on
  stderr. `definitions`: those the run declared, over the metrics file's.
  """
  if metrics.get('is_failed'):
    ui.error('The run has failed.')
  else:
    from .config import available_metrics
    from .targets import KEY, as_reasons, describe, misses
    known = {**(available_metrics or {})}
    for key, definition in (definitions or {}).items():
      known[key] = {**(known.get(key) or {}), **definition}
    if as_reasons(metrics.get(KEY)) is None and KEY in metrics and isinstance(metrics[KEY], (bool, list)):
      ui.warning(f"`{KEY}` says why the run misses its targets, it can't be {json.dumps(metric_value(metrics[KEY]))}: return a text, e.g. {{\"{KEY}\": \"no face found\"}}, or a list of them.")
    if missed := misses(metrics, known):
      ui.warning(f"The run misses its targets: {describe(missed, known)}")
  # NaN and infinities as null, as they're sent: strict JSON, that `jq` and `JSON.parse` read
  ui.echo(json.dumps(metric_value(metrics), sort_keys=True), err=False)


def say_region_not_read(run_context) -> None:
  """The run is about a region of its input that its code never read (qaboard/region_use.py): said in its log, and by `qa batch` once for all its runs"""
  region_use.note(run_context.output_dir)
  if 'QA_BATCH' not in os.environ:
    ui.warning(region_use.message(), hint=region_use.how_to_read(run_context))
    return
  try:
    with (run_context.output_dir / 'log.txt').open('a') as log:
      log.write(f"warning: {region_use.message()}\n{region_use.how_to_read(run_context)}\n")
  except OSError:
    pass


def postprocess_(runtime_metrics, run_context, skip=False, save_manifests_in_database=False, print_summary=False):
  """
  Computes computes various success metrics and outputs.
  `print_summary`: print the metrics, and whether the run failed, before the results are sent: runs that send their
  files to the server send their log with them, and a finished run's files don't change.
  """
  from . import site_hooks, system_metrics
  from .config import config, available_metrics
  from .manifests import file_info
  from .compat import windows_to_linux_path

  # whether the project's `postprocess` gave the metrics
  postprocessed = False
  try:
    if not skip:
      try:
        entrypoint_postprocess = entrypoint_module(config).postprocess
      except Exception:
        metrics = runtime_metrics
      else:
        metrics = entrypoint_postprocess(runtime_metrics, run_context)
        postprocessed = True
    else:
      metrics = runtime_metrics
  except Exception:
    exc_type, exc_value, exc_traceback = sys.exc_info()
    # TODO: in case of import error because postprocess was not defined, just ignore it...?
    # TODO: we should provide a default postprocess function, that reads metrics.json and returns {**previous, **runtime_metrics}
    exc_type, exc_value, exc_traceback = sys.exc_info()
    ui.error(f"Your `postprocess` function raised an exception: {exc_value!r}")
    ui.echo(''.join(traceback.format_exception(exc_type, exc_value, exc_traceback)), fg='red')
    metrics = {**runtime_metrics, 'is_failed': True}

  region_not_read = not metrics.get('is_failed') and not run_context.obj.get('dryrun') and region_use.not_read(run_context, entrypoint_module(config))
  if region_not_read:
    say_region_not_read(run_context)

  if 'is_failed' not in metrics:
    # run() may leave it out: it didn't fail
    if postprocessed:
      ui.warning("The result of the `postprocess` function misses a key `is_failed` (bool): the run is taken as successful.")
    metrics['is_failed'] = False

  outputs_config = config.get('outputs') or {}
  # also of runs that failed: their robot's log says why
  if outputs_config.get('recordings') not in (None, False) and (not skip or metrics['is_failed']):
    from .recordings import read_run_recordings
    metrics = {**read_run_recordings(run_context.output_dir, outputs_config, sends_files=sends_files(run_context.obj)), **metrics}

  # The run's metrics are final: save their values, and how to show them, e.g. Metric(12.3, suffix=" ms") or
  # define_metric, only for the metrics the run returned. See qaboard/metrics.py
  metrics, inline_definitions = normalize(metrics)
  definitions_in_file = {}
  metrics_path = run_context.output_dir / METRICS_FILE
  if metrics_path.exists():
    try:
      metrics_in_file, definitions_in_file = read_metrics_file(metrics_path)
      metrics = {**metrics_in_file, **metrics}
    except (OSError, ValueError) as e:
      # e.g. the project's code wrote it half
      ui.warning(f"Could not read {metrics_path}, the run's code wrote it: {e}. It's replaced by the metrics run() returned.")
  # numpy scalars and arrays (np.float32(0.1)), paths... as JSON: else the run would end without telling QA-Board
  # NaN and infinity as null, like what we send: they aren't JSON, other tools couldn't read metrics.json
  from .api import json_ready
  metrics = json_ready(json.loads(json.dumps(metrics, default=metric_value)))
  # written at once: a half-written metrics.json fails the run when `qa batch` reads it
  (run_context.output_dir / 'metrics.json').write_text(json.dumps(metrics, sort_keys=True, indent=2, separators=(',', ': ')))
  metrics_definitions = {}
  try:
    definitions = resolve_definitions(metrics, inline_definitions, run_context.output_dir, definitions_in_file)
    # qa measures it: say how to show it, unless the project did
    if 'compute_time' in metrics and 'compute_time' not in definitions and 'compute_time' not in (available_metrics or {}):
      definitions['compute_time'] = {'label': 'Run time', 'short_label': 'Run time', 'suffix': ' s', 'smaller_is_better': True}
    for key, definition in system_metrics.METRICS.items():
      # only when the project asked for them: else a metric of this name is its own
      if key in metrics and key in system_metrics.metrics_asked(config)[0] and key not in definitions and key not in (available_metrics or {}):
        definitions[key] = dict(definition)
    write_definitions_file(run_context.output_dir, definitions)
    metrics_definitions = with_default_direction(definitions, available_metrics)
  except Exception as e:
    ui.warning(f'Could not save the definitions of the metrics: {e}')

  # To help identify if input files change, we compute and save some metadata.
  manifest_inputs = run_context.obj.get('manifest-inputs', [run_context.input_path])
  input_files = {}
  def manifest_path_str(path):
    return windows_to_linux_path(path).as_posix()
  def update_manifest(path):
    path_str = manifest_path_str(path)
    input_files[path_str] = file_info(path, config=config)
  for manifest_input in manifest_inputs:
    manifest_input = Path(manifest_input)
    if manifest_input.is_dir():
      for idx, path in enumerate(manifest_input.rglob('*')):
        if idx >= 200:
          break
        if not path.is_file():
          continue
        update_manifest(path)
    elif manifest_input.is_file():
      update_manifest(manifest_input)
  try:
    with (run_context.output_dir / 'manifest.inputs.json').open('w') as f:
      json.dump(input_files, f, sort_keys=True, indent=2)
  except Exception as e:
    ui.warning(f'Could not write the input manifest: {e}')

  output_data = {}
  try:
    outputs_manifest = save_outputs_manifest(run_context.output_dir, config=config)
    output_data['storage'] = total_storage(outputs_manifest)
  except Exception as e:
    outputs_manifest = {}
    ui.warning(f'Could not write the output manifest: {e}')
  if 'params' in metrics:
    output_data['params'] = metrics['params']
    del metrics['params']
  # the earlier attempts whose logs are next to the run's (qaboard/attempts.py)
  output_data.update(attempts.kept_logs_data(run_context.output_dir))
  if region_use.is_watched(run_context):
    # None once it reads it: the server keeps the `data` of an earlier end
    output_data['region_not_read'] = region_not_read or None


  if save_manifests_in_database:
    if run_context.input_path.is_file():
      ui.warning(f'--save-manifests-in-database only works for inputs that are folders, not {run_context.input_path}.')
    else:
      from .utils import copy
      copy(run_context.output_dir / 'manifest.inputs.json', run_context.input_path / 'manifest.inputs.json')
      copy(run_context.output_dir / 'manifest.outputs.json', run_context.input_path / 'manifest.outputs.json')

  if print_summary:
    print_metrics(metrics, metrics_definitions)

  global _run_end_lost
  _run_end_lost = False
  if not run_context.obj.get('offline') and not run_context.obj.get('dryrun'):
    send_results(run_context, metrics=metrics, metrics_definitions=metrics_definitions, data=output_data)


  site_hooks.after_run(run_context, input_files, outputs_manifest)

  if os.name == "nt" and not run_context.obj.get('dryrun') and (run_context.obj.get('share') or is_ci):
    from qaboard.compat import fix_linux_permissions
    fix_linux_permissions(run_context.output_dir)

  return metrics



@qa.command(context_settings=dict(
    ignore_unknown_options=True,
))
@click.pass_context
@click.option('-i', '--input', 'input_path', required=True, type=PathType(), shell_complete=complete_inputs, help='Path of the input/recording/test we should work on, relative to the database directory.')
@click.option('-o', '--output', 'output_path', type=PathType(), default=None, help='Custom output directory path.')
@click.argument('forwarded_args', nargs=-1, type=click.UNPROCESSED)
def postprocess(ctx, input_path, output_path, forwarded_args):
  """
  Run only the post-processing, assuming results already exist.

  Prints the metrics as JSON on the last line of stdout. Exits with 1 if the run failed.
  """
  from .config import config
  ctx.params["forwarded_args"] = [
    *ctx.params["forwarded_args"],
    *ctx.obj.get("forwarded_args", []),
  ]
  run_context = RunContext.from_click_run_context(ctx, config)
  run_json = run_context.output_dir / 'run.json'
  try:
    saved = json.loads(run_json.read_text())
    if 'annotations' not in ctx.meta: # by hand: those the run got
      run_context.annotation, run_context.annotations = saved.get('annotation') or run_context.annotation, saved.get('annotations')
      run_context.annotations_at = (saved.get('annotations_used') or {}).get('at')
    elif given := annotations_in_folder(run_context):
      run_json.write_text(json.dumps({**saved, **given}, sort_keys=True, indent=2, separators=(',', ': ')))
  except (OSError, ValueError, AttributeError):
    pass
  with redirect_std_streams(run_context.output_dir / 'log.txt', color=ctx.obj['color']):
    click.echo(click.style("Outputs: ", fg='cyan') + click.style(str(run_context.output_dir), fg='cyan', bold=True), err=True)
    print_url(ctx)
    metrics = postprocess_({}, run_context, print_summary=True)
  if metrics['is_failed']:
    sys.exit(1)



@qa.command(context_settings=dict(
    ignore_unknown_options=True,
))
@click.pass_context
@click.option('-i', '--input', 'input_path', type=PathType(), shell_complete=complete_inputs, help="Instead: send again the metrics.json of the run of this input (its path relative to the database), e.g. after editing it.")
@click.option('-o', '--output', 'output_path', type=PathType(), default=None, help='With --input: custom output directory path.')
@click.option('--server', help="The server to send the runs to. Default: the one they were meant for, else QABOARD_URL or the one you signed in to.")
@click.argument('folders', nargs=-1, type=click.UNPROCESSED)
def sync(ctx, input_path, output_path, server, folders):
  """
  Send the runs QA-Board didn't get: runs from code whose server was away, or refused them.

  \b
  Examples:
    qa sync                         # the runs in output/ the server doesn't have
    qa sync output/ /scratch/runs   # those under these folders, or these run folders
    qa --dryrun sync                # list them, with why they weren't sent
    qa sync --input images/a.jpg    # send a run's metrics.json again, e.g. after editing it

  A run keeps everything in its folder when the server is away, or refuses it, and says how to send it: from any
  machine that has the folder and can reach the server, signed in as you. Also when it is killed while it sends its files.
  If the same run was started again since, QA-Board keeps the newer results.
  Docs: https://samsung.github.io/qaboard/docs/log-from-code#send-later
  """
  if input_path is None:
    from .unsent import find, leave_alone, send, url_of, read, SendError, StillSending
    from .conventions import Reason
    from .results import ResultsError
    dryrun = bool(ctx.find_root().params.get('dryrun'))
    if not folders:
      from .config import project_dir
      folders = tuple(path for path in (Path(project_dir or Path.cwd()) / 'output', Path.cwd() / 'output') if path.is_dir())[:1]
      if not folders:
        ui.fail("No output/ folder here: give the folders of the runs to send, e.g. `qa sync output/`.")
    found = list(find(folders))
    if not found:
      # not "QA-Board has them": runs killed before they ended, or run with --offline, didn't leave anything to send
      click.echo(f"Nothing to send: no run waits to be sent under {', '.join(str(f) for f in folders)}.", err=True)
      return
    failed = 0
    said_before = 0
    for run_dir in found:
      if dryrun:
        try:
          record = read(run_dir)
        except (OSError, ValueError) as e:
          ui.warning(f"{run_dir}: {e}")
          failed += 1
          continue
        destination = server or record.get('server') or 'the default server'
        click.echo(f"{run_dir}\n  would be sent to {destination} ({record.get('left_alone') or record.get('reason') or 'not sent'}, {record.get('saved_at')})")
        url = url_of(server or record.get('server'), record['payload'])
        if url:
          click.echo(f"  at {url}")
        continue
      try:
        url = send(run_dir, server=server)
      except (SendError, ResultsError, OSError, ValueError) as e:
        if isinstance(e, ResultsError) and e.reason == Reason.NEWER_ATTEMPT:
          # not an error: nothing to do about it
          why = str(e.body.get('error') or e)
          if leave_alone(run_dir, why):
            click.echo(f"left alone: {run_dir}\n  {why}")
          else:
            said_before += 1
          continue
        if isinstance(e, StillSending):
          click.echo(f"left alone: {run_dir}\n  {e}")
          continue
        failed += 1
        ui.warning(f"not sent: {run_dir}\n  {e}")
        continue
      click.secho(f"sent: {url or run_dir}", fg='green')
    if said_before:
      click.echo(f"{said_before} run{'s' if said_before > 1 else ''} left alone, like the last time: QA-Board has newer attempts. `qa --dryrun sync` lists them.", err=True)
    if failed:
      ui.fail(f"{failed} of {len(found)} runs were not sent: they are kept to send again with `qa sync`.")
    return
  use_project(ctx.parent, **ctx.parent.params)
  from .config import config, available_metrics
  run_context = RunContext.from_click_run_context(ctx, config)
  if (run_context.output_dir / 'metrics.json').exists():
    # people edit it, with the fields code can give
    metrics, definitions_in_file = read_metrics_file(run_context.output_dir / METRICS_FILE)
    # the server has the run's parameters since it ended: they aren't a metric
    metrics.pop('params', None)
    # the run saved its definitions in metrics_definitions.json, define_metric() calls run when the entrypoint is imported
    entrypoint_module(config)
    metrics_definitions = with_default_direction(resolve_definitions(metrics, {}, run_context.output_dir, definitions_in_file), available_metrics)
    notify_qa_database(**ctx.obj, metrics=metrics, metrics_definitions=metrics_definitions, is_pending=False, is_running=False)
    print_metrics(metrics, metrics_definitions)



@qa.command(context_settings=dict(
    ignore_unknown_options=True,
))
@click.pass_context
@click.option('--output-id', 'output_id', required=True, help="The run's id in QA-Board.")
def wait(ctx, output_id):
  """Wait for a run to end, and exit with 1 if it failed. `qa batch` uses it for runs already pending."""
  from .api import get_output
  first = True
  while True:
    output = get_output(output_id)
    if not output:
      # get_output said why
      ui.fail(f"Could not wait for the run {output_id}.")
    if not output["is_pending"]:
      break
    if first:
      ui.echo("...waiting for previously started pending run. To run directly, use qa batch --action-on-pending=run")
      first = False
    else:
      ui.echo("...waiting")
    time.sleep(5)
  sys.exit(0 if not output["is_failed"] else 1)


def default_options(command: str | None) -> dict:
  """The options of a command whose defaults are in qaboard.yaml: Click's default_map, use_project sets it"""
  from .config import config, default_batches_files
  if command == 'doctor':
    return {'runner': runner_by_default(config)}
  if command in ('optimize', 'check-bit-accuracy', 'check-bit-accuracy-manifest'):
    return {'batches_files': default_batches_files}
  if command != 'batch':
    return {}
  runners_config = config.get('runners') or {}
  local_config = runners_config.get('local') or {}
  lsf_config = lsf_settings(config)
  return {
    'batches_files': default_batches_files,
    'runner': runner_by_default(config),
    'local_concurrency': os.environ.get('QA_BATCH_CONCURRENCY') or local_config.get('concurrency'),
    'local_timeout': float(os.environ.get('QA_BATCH_TIMEOUT', local_config.get('timeout', 0))),
    'lsf_queue': lsf_config.get('queue'),
    'lsf_max_threads': lsf_config.get('max_threads', 0),
    'lsf_max_memory': lsf_config.get('max_memory', lsf_config.get('memory', 0)),
    'lsf_resources': lsf_config.get('resources', None),
    'lsf_priority': lsf_config.get('priority'),
    'lsf_options': lsf_config.get('options'),
    'lsf_concurrency': lsf_config.get('concurrency', 0),
    'dask_concurrency': (runners_config.get('dask') or {}).get('concurrency'),
    'action_on_existing': config.get('outputs', {}).get('action_on_existing', "run"),
    'action_on_pending': config.get('outputs', {}).get('action_on_pending', "wait"),
  }


def describe_params(ctx, kwargs):
  """`qa batch --list-params`: what the entrypoint's params(context) says, per configuration of the batch's tests (params_contract.py)."""
  from .config import config
  from .params_contract import describe, likely_mistakes
  from .conventions import with_extra_batches_files
  for option, value in (('--commit', kwargs.get('on_commit')), ('--runs-file', kwargs.get('runs_file'))):
    if value:
      raise click.UsageError(f"--list-params describes the parameters of batches, with the code here: it doesn't go with {option}.")
  names, _ = split_batch_names(kwargs.get('batch_names') or ())
  batches = [*names, *(kwargs.get('batches') or ())]
  if not batches:
    ui.fail("Give the batch whose parameters to describe.", hint="qa batch BATCH --list-params")
  entrypoint = entrypoint_module(config)
  if isinstance(entrypoint, FailingEntrypoint):
    # not "there is no hook", which QA-Board would remember
    ui.fail("Could not import the project's entrypoint, to read its params().")
  hook = getattr(entrypoint, 'params', None)
  if not callable(hook):
    ui.warning("The project's entrypoint has no params(context): it describes no parameter.")
    return describe([], None)
  batches_files = with_extra_batches_files(kwargs.get('batches_files') or ())
  contexts = iter_inputs(batches, batches_files, ctx.obj['database'], ctx.obj['configurations'], ctx.obj['platform'],
                         {"type": "local"}, config, ctx.obj['inputs_settings'], fail_if_unknown=True)
  described = describe(contexts, hook, ctx.obj['extra_parameters'])
  # (for people: QA-Board and agents read the JSON)
  for c in described["configurations"]:
    name = ' + '.join(part if isinstance(part, str) else json.dumps(part, default=str) for part in c["configs"]) or "no configuration"
    click.echo(f"{c['tests']} test{'s' if c['tests'] != 1 else ''} with {name}: {len(c['params'])} parameters", err=True)
  for warning in [*(c["error"] for c in described["configurations"] if c.get("error")), *described["warnings"], *likely_mistakes(described)]:
    ui.warning(warning)
  return described


def batch_json_output(command):
  """
  `qa batch --json` and `--list-batches`, around the command: it runs as usual with --save-runs, printing on stderr,
  then we print its runs and how it went (documented in website/docs/using-the-qa-cli.mdx).
  """
  import functools
  @functools.wraps(command)
  def wrapper(ctx, *args, as_json=False, list_batches=False, show_params=False, **kwargs):
    from .json_output import stdout_to_stderr, print_json
    if show_params:
      with stdout_to_stderr():
        described = describe_params(ctx, kwargs)
      # (indented, it's twice as big: MAX_ANSWER_BYTES)
      print_json(described, indent=2 if sys.stdout.isatty() else None)
      return
    if list_batches:
      names = completion.batch_names(kwargs.get('batches_files') or [])
      if as_json:
        print_json({"batches": names})
      else:
        for name in names:
          click.echo(name['name'])
      return
    listing = any(kwargs.get(flag) for flag in ('list_contexts', 'list_output_dirs', 'list_inputs'))
    if not as_json or listing:
      return command(ctx, *args, **kwargs)
    from .config import commit_id
    if kwargs.get('on_commit') is not None:
      # QA-Board starts it: on_server.start_on_server prints the JSON, the only thing it prints on stdout
      ctx.meta['qaboard.json'] = True
      try:
        return command(ctx, *args, **kwargs)
      finally:
        ctx.meta.pop('qaboard.json', None)
    import tempfile
    exit_code = 0
    with tempfile.TemporaryDirectory() as folder:
      runs_path = Path(folder) / 'runs.json'
      with stdout_to_stderr():
        try:
          command(ctx, *args, **{**kwargs, 'save_runs': runs_path})
        except SystemExit as e:
          exit_code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
      saved = runs_path.exists()
      runs = json.loads(runs_path.read_text(encoding='utf-8')) if saved else []
    if kwargs.get('save_runs') and saved:
      write_runs(kwargs['save_runs'], runs, ctx)
    shared = bool(ctx.obj.get('share')) and not ctx.obj.get('offline')
    from .api import results_url
    print_json({
      "ok": exit_code == 0,
      "exit_code": exit_code,
      # as saved: `@<user>| <label>` outside CI; `label` is what `qa --label` was given
      "batch_label": ctx.obj.get('batch_label'),
      "label": ctx.obj.get('raw_batch_label'),
      "commit": commit_id,
      "platform": ctx.obj.get('platform'),
      "shared": shared,
      "url": results_url(ctx.obj) if (shared or is_ci) and not ctx.obj.get('dryrun') else None,
      "waited": not kwargs.get('no_wait'),
      "dryrun": bool(ctx.obj.get('dryrun')),
      "counts": {"runs": len(runs), "skipped": sum(1 for run in runs if run.get('skipped')), "missed": sum(1 for run in runs if run.get('missed'))},
      # the storage quota its files nearly filled, null if none (qaboard/storage_quota.py)
      "storage_quota": ctx.meta.get('qaboard.storage_quota'),
      "runs": runs,
    })
    if exit_code:
      sys.exit(exit_code)
  return wrapper


def check_storage(ctx):
  """For `qa batch` and `qa optimize`, when they run locally: exits if the storage they need is missing (see the `qa` group)."""
  if report_missing_storage(ctx.obj.pop('storage_needed_by', None)):
    sys.exit(1)


def print_batch_summary(jobs):
  """How the runs of `qa batch` went, on stderr: one line, then those that failed or miss their targets (a table on terminals)."""
  failed = getattr(jobs, 'failed_jobs', None)
  if failed is None or not len(jobs):
    return
  total = len(jobs)
  plural = lambda n: f"{n} run{'s' if n != 1 else ''}"
  unsent = getattr(jobs, 'unsent_jobs', None) or []
  if unsent:
    # in CI, the batch fails: what the server doesn't have is lost
    say = ui.error if is_ci else ui.warning
    say("\n".join([
      f"QA-Board doesn't have everything from {len(unsent)} of {plural(total)}:",
      *(f"  {job.run_context.rel_input_path}  {serialize_config(job.run_context.configurations)}  {what}".rstrip() for job, what in unsent[:20]),
      *([f"  ... and {len(unsent) - 20} more"] if len(unsent) > 20 else []),
    ]), hint="Each run said why above, or in its log.")
  if not_read := [job for job in jobs if job not in failed and job.region_not_read()]:
    ui.warning(region_use.message(len(not_read), total), hint=region_use.how_to_read(not_read[0].run_context))
  # failures last: they're why it exits with 1
  missed = [(job, missed) for job in jobs if job not in failed and (missed := job.missed())]
  if missed:
    from .targets import describe
    ui.warning(f"{len(missed)} of {plural(total)} {'misses its targets' if len(missed) == 1 else 'miss their targets'}{'' if failed else ', none failed'}")
    print_jobs('misses its targets', [(job, describe(why, job.metrics_definitions())) for job, why in missed], style='yellow')
  if not failed:
    if not missed:
      (ui.echo if unsent else ui.success)(f"{plural(total)} passed")
    return
  ui.error(f"{len(failed)} of {plural(total)} failed")
  # those that didn't say already where their log is
  failed = [job for job in failed if job not in getattr(jobs, 'explained_jobs', [])]
  if failed:
    print_jobs('log', [(job, str(job.run_context.output_dir / 'log.txt')) for job in failed])


def print_jobs(column, jobs, style=None, limit=20):
  """Runs of a batch on stderr, each with what `column` says about it: a table on terminals"""
  if ui.rich_output(sys.stderr):
    ui.print_table(['input', 'configurations', column], [
      [str(job.run_context.rel_input_path), serialize_config(job.run_context.configurations) or '-', text]
      for job, text in jobs[:limit]
    ], stream=sys.stderr, styles=[style] * min(len(jobs), limit))
  else:
    for job, text in jobs[:limit]:
      click.echo(f"  {job.run_context.rel_input_path}  {serialize_config(job.run_context.configurations)}  {text}", err=True)
  if len(jobs) > limit:
    click.echo(f"  ... and {len(jobs) - limit} more", err=True)


def warn_storage_quota(ctx, jobs) -> None:
  """Once the runs of `qa batch` sent their files: the storage quota they nearly filled, if any (also in its --json)"""
  if not jobs.sends_files(ctx.obj):
    return
  # any run QA-Board has tells the project, the storage and the batch
  output = next((job.qaboard_output for job in reversed(jobs.jobs) if job.qaboard_output and job.qaboard_output.get('id') is not None), None)
  if output is None:
    return
  from .api import qaboard_url
  quota = storage_quota.ask(qaboard_url, output['id'])
  ctx.meta['qaboard.storage_quota'] = quota
  if quota:
    ui.warning(quota['message'])


def results_text(jobs) -> str:
  """What a commit's status says on the git host, next to its color: "12 results, 1 failed, 2 miss their targets" """
  from .targets import count_text
  failed = getattr(jobs, 'failed_jobs', None) or []
  missed = sum(1 for job in jobs if job not in failed and job.missed())
  return ', '.join([f"{len(jobs)} results", *([f"{len(failed)} failed"] if failed else []), *([count_text(missed)] if missed else [])])


def split_batch_names(batch_names) -> tuple[list[str], list[str] | None]:
  """`qa batch`'s arguments: (the batch names, the arguments to forward to the code, None if there is no separator)"""
  for i, arg in enumerate(batch_names):
    if arg == "--": # explicit separator → everything after is forwarded args
      return list(batch_names[:i]), list(batch_names[i + 1:])
    # Implicit separator → everything from here is forwarded args
    # We do this for backward compat mostly... not sure batch names should start with "-"!
    elif arg.startswith("-"):
      return list(batch_names[:i]), list(batch_names[i:])
  return list(batch_names), None


def listed_runs(listed) -> list[dict]:
  """The runs of `qa batch --list` and --save-runs: the jobs, where their run was saved (QA-Board knows it once
  they ran: their `qa run` may have used another directory than we reserved), and the runs we skipped."""
  from .runners import Job
  runs = []
  for item in listed:
    if not isinstance(item, Job):
      runs.append(item)
      continue
    run = {**serialize_paths(item.run_context.asdict()), "skipped": False}
    qaboard_output = item.qaboard_output or {}
    if run.get('id') is None and qaboard_output.get('id') is not None:
      run['id'] = qaboard_output['id']
    if run.get('public_id') is None and qaboard_output.get('public_id'):
      run['public_id'] = qaboard_output['public_id']
    local_dir = item.run_context.output_dir
    output_dir_url = qaboard_output.get('output_dir_url')
    if output_dir_url:
      run['output_dir'] = serialize_paths(url_to_dir(output_dir_url))
      # runs without a shared storage are saved here, then send their files: the server keeps them elsewhere
      if local_dir and Path(run['output_dir']) != Path(local_dir):
        run['local_output_dir'] = serialize_paths(local_dir)
    # once the run is done: what it returned
    metrics_file = Path(local_dir) / 'metrics.json' if local_dir else None
    if metrics_file and metrics_file.is_file():
      try:
        metrics = json.loads(metrics_file.read_text(encoding='utf-8'))
        if isinstance(metrics, dict):
          run['is_failed'] = bool(metrics.get('is_failed'))
          run['missed'] = [] if run['is_failed'] else item.missed()
          run['metrics'] = metrics
      except (OSError, ValueError):
        pass
    runs.append(run)
  return runs


def write_runs(path: Path, listed, ctx) -> None:
  """--save-runs: relative to where `qa` was started"""
  if not path.is_absolute():
    path = Path(ctx.obj.get('previous_cwd') or os.getcwd()) / path
  path.parent.mkdir(parents=True, exist_ok=True)
  temporary = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
  temporary.write_text(json.dumps(listed_runs(listed), indent=2), encoding='utf-8')
  os.replace(temporary, path)


def checked_runner(ctx, runner: str, runs_runner: str | None, runs_file) -> str:
  """The runner of the batch. `runs_runner`: the one the runs of the --runs-file were started with, if they keep it"""
  from .runners import runners
  if runs_runner:
    runner = runs_runner
  if runner not in runners:
    if runs_runner:
      where = f" (the runs' job_options in {runs_file})"
    elif not given(ctx, 'runner'):
      where = " (runners.default in qaboard.yaml)"
    else:
      where = ""
    raise click.UsageError(f"Unknown runner: {runner}{where}. The runners are {ui._quoted(runners)}. Site packages can add runners.", ctx)
  return runner


def read_known_runs(obj, action_on_existing) -> dict:
  """The batch's runs that QA-Board has: {id: run}. Exits if it refuses to say, unless all runs are done again anyway."""
  from .api import ResultsUnreadable
  # if the commit does not exist or there are network errors it will return empty data
  try:
    return get_outputs(obj, ignore_errors=True)
  except ResultsUnreadable as e:
    # e.g. the server requires signing in: we can't tell which runs exist or are pending
    print_auth_error(e.response, "QA-Board refused to read the batch's runs")
    if action_on_existing != 'run':
      ui.fail(f"--action-on-existing={action_on_existing} needs the batch's runs, else all the runs would be done again.")
    ui.warning("qa batch can't see which runs are pending: it may start them again.")
    return {}


def mark_batch_environment(ctx, batches_files):
  """
  The runs of the batch inherit our environment: it says they are in a batch, and its files. Returns the function that
  restores it, called anyway when the command ends.
  """
  if 'QA_BATCH_COMMAND_ID' in os.environ:
    # some projects have run() trigger further "qa batch" commands, notably in "pipelines"
    # so if we keep it defined we'll end up with deadlocks as those batch wait for the current batch to end...
    del os.environ['QA_BATCH_COMMAND_ID']

  previous_qa_batch = os.environ.get('QA_BATCH') # set when this batch was started by another
  previous_batches_files = os.environ.get('QA_BATCHES_FILES')
  def restore_batch_environment():
    for name, previous in (('QA_BATCH', previous_qa_batch), ('QA_BATCHES_FILES', previous_batches_files)):
      if previous is None:
        os.environ.pop(name, None)
      else:
        os.environ[name] = previous
  # also on the early returns (--list...), sys.exit and errors: commands run after this one in the same process
  # (tests, `qa` called from Python) aren't taken for runs of a batch
  ctx.call_on_close(restore_batch_environment)
  os.environ['QA_BATCH']= 'true' # triggered runs will be less verbose than with just `qa run`
  os.environ['QA_BATCHES_FILES'] = json.dumps([str(b) for b in batches_files])
  return restore_batch_environment


def describe_command(ctx, runner, runs_job_options, tuning_search, batches, batches_files) -> dict:
  """
  What QA-Board keeps of the `qa batch` command: what it runs, its logs, how to stop it. `tuning_search`: --tuning-search
  and --tuning-search-file. `batches`: the batches it runs, None with --runs-file.
  """
  command_data = {
    "command_created_at_datetime":  datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None).isoformat(),
    "argv": sys.argv,
    "runner": runner,
    **ctx.obj,
  }
  log = batch_log(ctx)
  if log:
    command_data['log'] = log['path'] # relative to the batch directory
  if any(tuning_search):
    command_data['tuning_search'], _ = load_tuning_search(*tuning_search)
  if batches is not None:
    # The batches as they are now, filtered to what runs: to see and run them again after the files change
    snapshot = batches_snapshot(batches, batches_files, when=command_data["command_created_at_datetime"] + 'Z')
    if snapshot:
      command_data['batches_snapshot'] = snapshot
  # so that the backend can stop the batch
  command_data.update(stop_target(runner, runs_job_options))
  job_url = getenvs(('BUILD_URL', 'CI_JOB_URL', 'CIRCLE_BUILD_URL', 'TRAVIS_BUILD_WEB_URL')) # jenkins, gitlabCI, circleCI, travisCI
  if job_url:
    command_data['job_url'] = job_url
  return command_data


def batches_snapshot(batches, batches_files, when: str) -> dict | None:
  from .batch_snapshot import command_snapshot
  from .config import config, project, subproject
  from .conventions import location_from_spec
  return command_snapshot(
    batches,
    [(str(f), location_from_spec(f, {"project": project, "subproject": subproject})) for f in batches_files],
    allow_duplicate_batches=bool((config.get('inputs') or {}).get('allow_duplicate_batches')),
    argv=sys.argv,
    when=when,
  )


def run_output_dir(obj, run_context, tuning_params, tuning_hash, prefix_outputs_path) -> Path:
  """Where the run is saved now, if it was done before: its latest attempt"""
  from .config import config, outputs_commit
  from .conventions import output_dirs_for_input_part
  input_dir = output_dirs_for_input_part(run_context.rel_input_path, run_context.database, config)
  if prefix_outputs_path:
    # FIXME: not 100% correct if there is tuning.. but who uses this flag anyway?
    #        worse case batch and outputs will be in slightly different folders...
    batch_conf_dir = outputs_commit / prefix_outputs_path
    if tuning_params:
      batch_conf_dir = batch_conf_dir / tuning_hash
    return batch_conf_dir / input_dir
  batch_conf_dir = make_batch_conf_dir(
    outputs_commit,
    obj["batch_label"],
    run_context.platform,
    run_context.configurations,
    tuning_params,
    obj['share']
  )
  # a run that was done again is in its latest attempt's directory
  return attempts.latest_dir(batch_conf_dir / input_dir)


def run_parameters(tuning_params: dict, forwarded_args: list[str]) -> dict:
  """The run's parameters, with the arguments given to the user's code, that QA-Board identifies it by too. Not those of `qa run`."""
  run_forwarded_args = [a for a in forwarded_args if not a in ("--keep-previous", "--no-postprocess", "--save-manifests-in-database")]
  return {"forwarded_args": run_forwarded_args, **tuning_params} if run_forwarded_args else tuning_params


def known_run(run_context, existing_outputs: dict) -> dict | None:
  """The run as QA-Board has it, if it does"""
  from .config import uploads_files
  # In the past we could assume a given run had a unique output dir,
  # so we could identify platform+input+config+tuning tuples describing runs by their output dir
  # But now the directory can depend on the username...
  # In most cases we don't care: worse case re-running will lead to some orphan output dirs on disk and wasted compute
  # But when trying to get results from older `qa batch`, we care...
  # We could remove the feature flag, maybe when it's used a bit more and we check there is no noticeable runtime cost..
  # runs that send their files to the server aren't in the folder it says: we match what they ran on
  if not 'QA_BATCH_COMPLEX_MATCHING' in os.environ and not uploads_files:
    matching_existing_outputs = [o for o in existing_outputs.values() if url_to_dir(o['output_dir_url']) == run_context.output_dir]
    return matching_existing_outputs[0] if matching_existing_outputs else None
  from .api import matching_output
  return matching_output(run_context, list(existing_outputs.values()))


def already_succeeded(run_context, known: dict | None, action_on_existing: str) -> bool:
  """Whether the run was done before, successfully: says QA-Board when it has it (`known`), else its folder"""
  if action_on_existing == 'skip' and not run_annotations.same_as(run_context, known):
    return False # someone changed the annotations it uses
  if known is None:
    # is_failed first: it makes NFS look again at the run's folder
    return not run_context.is_failed() and run_context.ran()
  # a run without all its files isn't one to keep: done again, like those that failed
  return not known['is_failed'] and not (known.get('data') or {}).get('files_missing')


def new_run_data(obj, run_context, known: dict | None, root_command_id: str) -> dict:
  """What QA-Board is told of a run before it starts"""
  from .public_ids import new_public_id
  return {
    **obj,
    **run_context.obj, # for now we don't want to worry about backward compatibility, and input_path being abs vs relative...
    "is_pending": True,
    # we choose the public id of the runs we create (qaboard/public_ids.py); a run QA-Board knows keeps its own
    "public_id": (known or {}).get('public_id') or new_public_id(),
    "data": {
      "job_options": run_context.job_options,
      "root_command_id": root_command_id,
    }
  }


def create_runs(to_notify: list) -> None:
  """Tells QA-Board about runs that will start, [(job, new_run_data)]: the jobs get the ids it gives them"""
  from .public_ids import is_public_id
  for (job, _), db_output in zip(to_notify, notify_runs([run for _, run in to_notify], notify=notify_qa_database)):
    if db_output: # Note: the ID is already in the matching job above
      job.id = db_output["id"]
      # the one QA-Board answered: none from servers older than public ids
      job.run_context.public_id = db_output.get('public_id') if is_public_id(db_output.get('public_id')) else None


def set_ci_status(obj, jobs, is_failed: bool) -> None:
  """In CI, a commit status on GitLab/GitHub links to the results"""
  from .config import config, subproject, commit_id
  from .git_hosts import git_host, update_ci_status
  host = git_host() if jobs and is_ci and 'QABOARD_TUNING' not in os.environ else None
  if not host or not host.token:
    return
  name = f"QA {subproject.name}" if subproject else 'QA'
  from .api import qaboard_url
  target_url = f"{qaboard_url}/{config['project']['name']}/commit/{commit_id}"
  label = obj["batch_label"]
  if label != "default":
    name += f" | {label}"
    target_url += f"?batch={label}"
  update_ci_status(
    state='failed' if is_failed else 'success',
    name=name,
    target_url=target_url,
    description=results_text(jobs),
  )


# Defaults that come from qaboard.yaml are in default_options.
# `qa batch --help` lists its options by section: each runner's apart
BATCH_HELP_SECTIONS = [
  ("What to run", ['batches', 'batches_files', 'runs_file', 'tuning_search_dict', 'tuning_search_file', 'on_commit']),
  ("Runs done before", ['action_on_existing', 'action_on_pending', 'prefix_outputs_path']),
  ("Listing instead of running", ['list_batches', 'list_contexts', 'list_output_dirs', 'list_inputs', 'show_params']),
  ("Output", ['as_json', 'save_runs', 'no_wait']),
  ("Runner", ['runner'], "The celery and kubernetes runners take their options from `runners:` in qaboard.yaml."),
  ("Local runner (--runner local)", ['local_concurrency', 'local_timeout'], "Defaults: runners.local in qaboard.yaml."),
  ("LSF runner (--runner lsf)", ['lsf_queue', 'lsf_resources', 'lsf_max_threads', 'lsf_max_memory', 'lsf_priority', 'lsf_concurrency', 'lsf_options'], "Defaults: runners.lsf in qaboard.yaml."),
  ("Dask runner (--runner dask)", ['dask_concurrency'], "Defaults: runners.dask in qaboard.yaml."),
]
@qa.command(cls=ui.SectionedCommand, sections=BATCH_HELP_SECTIONS, context_settings=dict(
    ignore_unknown_options=True,
    allow_interspersed_args=True,
))
@_run_on_option
@click.option('--commit', 'on_commit', help="Have QA-Board start the batch on this pushed commit (id, branch, tag), as from its web app, from the commit's artifacts. Batches come from the commit's inputs.batches, then your shared and private batches in QA-Board, then the --batches-file you send (read last, they win). Needs --label. Prints the batch's page and returns.")
@click.option('--batch', '-b', 'batches', multiple=True, shell_complete=complete_batches, help="A batch to run, like the BATCH_NAMES arguments. Repeat it for several.")
@click.option('--batches-file', 'batches_files', type=PathType(), multiple=True, help="A YAML file of batches (inputs, configurations, database). Repeat it for several. Default: inputs.batches in qaboard.yaml.")
@click.option('--runs-file', type=PathType(), default=None, help='Instead of batches, a JSON file listing the runs to do, e.g. to redo runs: {"runs": [{"input_path", "database", "type", "platform", "configurations", "extra_parameters", "job_options"}]}. Runs are done with the runner and job options they list, unless you give a --runner.')
@click.option('--tuning-search', 'tuning_search_dict', help='The tuning parameters to explore, as JSON.')
@click.option('--tuning-search-file', type=PathType(), default=None, help='A JSON or YAML file of tuning parameters to explore, like --tuning-search.')
@click.option('--no-wait', is_flag=True, help="Return once the runs are started, without waiting for them to end.")
@click.option('--list', 'list_contexts', is_flag=True, help="Print as JSON details about each run we would do, with --action-on-existing: where the runs we would start would be saved, where those we would skip are (\"skipped\": true).")
@click.option('--list-output-dirs', is_flag=True, help="Only print where the results of each run are saved now (their latest attempt).")
@click.option('--save-runs', type=PathType(), default=None, help="Once the runs are started (and done, without --no-wait), write to this JSON file the details of each, as --list prints them: where they were saved, and whether they were skipped. For scripts that read the results next.")
@click.option('--list-inputs', is_flag=True, help="Print to stdout a JSON with a list of the inputs we would call qa run on.")
@click.option('--runner', shell_complete=complete_runners, help="Where runs run: local, lsf, celery, dask, kubernetes, or a runner of your site package. Default: runners.default in qaboard.yaml, else the first runner under runners:, else local.")
@click.option('--local-concurrency', type=int, help="How many runs run at the same time (joblib's n_jobs): 1=one at a time (if not set), 2=2 at a time, -1=one per CPU, -2=all CPUs but one")
@click.option('--local-timeout', type=int, help="Stop local runs after this many seconds. 0=no timeout")
@click.option('--lsf-max-threads', type=int, help="How many threads each job may use. 0=no limit")
@click.option('--lsf-max-memory', type=int, help="How much memory (MB) each job may use. 0=no limit")
@click.option('--lsf-queue', help="LSF queue (-q)")
@click.option('--lsf-resources', help="LSF resource requirements (-R)")
@click.option('--lsf-priority', type=int, help="LSF priority (-sp)")
@click.option('--lsf-options', help="Other bsub options, as one string, e.g. '-W 24:00'. Added after the others.")
@click.option('--lsf-concurrency', type=int, help="How many LSF jobs of this batch run at the same time. 0=no limit")
@click.option('--dask-concurrency', type=int, help="How many runs of this batch run at the same time on dask workers.")
@click.option('--action-on-existing', type=click.Choice(ACTIONS_ON_EXISTING), shell_complete=complete_actions_on_existing, help="When there are already finished successful runs, whether to do run / postprocess (only) / sync (re-read metrics from output dir) / skip / assert-exists")
@click.option('--action-on-pending', type=click.Choice(ACTIONS_ON_PENDING), shell_complete=complete_actions_on_pending, help="When there are already pending runs, whether to do wait (then run) / sync (use those runs' results) / skip (don't run) / run (run as usual, can cause races)")
@click.option('--prefix-outputs-path', type=PathType(), default=None, help='Save the runs under this folder instead: $prefix/$output_path')
@click.option('--list-batches', is_flag=True, help="Print the batches and aliases of the batches files, one per line (with --json: {\"batches\": [{\"name\", \"kind\": batch|alias, \"file\"}]}).")
@click.option('--list-params', 'show_params', is_flag=True, help="Print as JSON the parameters the project describes for the tuning form: the entrypoint's params(context), called once per configuration of the batch's tests. Nothing runs.")
@click.option('--json', 'as_json', is_flag=True, help="Print a summary as JSON on stdout once the batch is done (or started, with --no-wait): its runs as --list describes them, the exit code, the batch's page... What the runs print goes to stderr. --list already prints JSON.")
@click.argument('batch_names', nargs=-1, type=click.UNPROCESSED, shell_complete=complete_batches)
@click.pass_context
@batch_json_output
@saves_logs
def batch(ctx, on_commit, batches, batches_files, runs_file, tuning_search_dict, tuning_search_file, no_wait, list_contexts, list_output_dirs, save_runs, list_inputs, runner, action_on_existing, action_on_pending, prefix_outputs_path, batch_names, **runner_params):
  """
  Run your code on the inputs of batches, with a runner (local, LSF, Celery, Kubernetes...).

  \b
  Examples:
    qa batch my-batch                     # a batch of batches.yaml (inputs.batches in qaboard.yaml)
    qa batch my-batch other-batch
    qa batch my-batch --list              # the runs it would do, as JSON
    qa batch my-batch --runner lsf --no-wait
    qa --label tuning --tuning '{"threshold": 0.5}' batch my-batch
    qa batch --commit main --label nightly my-batch   # QA-Board starts it, on a pushed commit

  Exits with 1 if a run failed. Batches: https://samsung.github.io/qaboard/docs/batches-running-on-multiple-inputs
  """
  from .config import config, subproject, default_input_type, uploads_files
  from .runners import runners, Job, JobGroup
  if 'annotations' in ctx.meta:
    raise click.UsageError("--annotations is for `qa run`. A batch chooses its own, with `annotations: {sets: labels/cars}` in its definition: https://samsung.github.io/qaboard/docs/batches-running-on-multiple-inputs#annotations")
  if on_commit is not None:
    if save_runs:
      raise click.UsageError("--save-runs can't be used with --commit: QA-Board starts the batch, the runs aren't known here.")
    from .on_server import start_on_server
    names, forwarded = split_batch_names(batch_names)
    given_action = given(ctx, 'action_on_existing')
    return start_on_server(ctx, on_commit, [*names, *batches], batches_files,
                           tuning_search=(tuning_search_dict, tuning_search_file),
                           action_on_existing=action_on_existing if given_action else None,
                           forwarded_args=forwarded if forwarded is not None else ctx.obj.get("forwarded_args", []))
  load_what_the_end_uses(sends_results=not ctx.obj.get('offline') and not (list_contexts or list_output_dirs or list_inputs))
  check_storage(ctx)
  from .conventions import with_extra_batches_files
  batches_files = with_extra_batches_files(batches_files)
  if not batches_files and not runs_file:
    ui.warning("No batches are defined: qa batch doesn't know your inputs.",
               hint=["Add to qaboard.yaml:\ninputs:\n  batches: batches.yaml",
                     "How to write batches.yaml: https://samsung.github.io/qaboard/docs/batches-running-on-multiple-inputs"])
    return

  filtered_batch_names, forwarded = split_batch_names(batch_names)
  forwarded_args = forwarded if forwarded is not None else ctx.obj.get("forwarded_args", [])
  batches = list(filtered_batch_names) + list(batches)

  if runs_file and batches:
    raise click.UsageError("Use either batches or --runs-file, not both.")
  if not batches and not runs_file:
    ui.fail("Give the batch to run.", hint=f"`qa batch BATCH`, or several: `qa batch BATCH_1 BATCH_2`. Batches are defined in {', '.join(str(f) for f in batches_files)}.")
  # Those runs are saved in the commit's folder in the storage, even without --share
  if prefix_outputs_path and not prefix_outputs_path.is_absolute():
    if report_missing_storage('`qa batch --prefix-outputs-path` saves results there'):
      sys.exit(1)

  runs = load_runs_file(runs_file) if runs_file else None
  # How the runs were started. Some options are for the whole batch, e.g. the concurrency
  runs_job_options = next((run['job_options'] for run in runs or [] if run.get('job_options')), {})
  # Unless asked otherwise, runs are done again with the runner they were started with
  keeps_runs_runner = runs is not None and runner == runner_by_default(config)
  runner = checked_runner(ctx, runner, runs_job_options.get('type') if keeps_runs_runner else None, runs_file)

  analytics.note(runner=runner, n_batches=len(batches) if batches else None)
  print_url(ctx)
  existing_outputs = read_known_runs(ctx.obj, action_on_existing)
  log = batch_log(ctx)
  command_id = os.environ.get('QA_BATCH_COMMAND_ID', log['command_id'] if log else str(uuid.uuid4())) # unique IDs for triggered runs makes it easier to wait/cancel them 
  # QA-Board knows the batch by it: if we run out of disk space, it emails who started it (disk_full.py)
  disk_full.ready(command_id)
  from .notify import is_nested, inherit_root_command, notify_channel, print_notification
  nested, started_by_qaboard = is_nested(), 'QA_BATCH_COMMAND_ID' in os.environ
  # The runs of `qa batch` commands started by this one (e.g. pipeline steps) count as its runs:
  # QA-Board knows the batch ended when none of them are pending.
  root_command_id = os.environ.get('QA_BATCH_ROOT_COMMAND_ID') or command_id
  inherit_root_command(ctx, root_command_id)
  restore_batch_environment = mark_batch_environment(ctx, batches_files)
  dryrun = ctx.obj['dryrun'] or list_output_dirs or list_inputs or list_contexts
  # The runs record the local changes as they were when the batch started: we capture them once
  previous_local_changes = share_local_changes() if not dryrun else None
  if dryrun:
    analytics.note(dryrun=True)
  should_notify_qa_database = (is_ci or ctx.obj['share']) and not (dryrun or ctx.obj['offline'])
  # An email when the runs end, unless QA_NOTIFY=none
  notify = notify_channel(is_ci, nested, started_by_qaboard) if not dryrun else None
  if notify and not should_notify_qa_database and os.environ.get('QA_NOTIFY'):
    ui.warning("QA_NOTIFY: QA-Board can only email you about runs it knows: these stay here (--offline, or no server).")
  notification = None
  if should_notify_qa_database:
    command_data = describe_command(ctx, runner, runs_job_options, (tuning_search_dict, tuning_search_file), batches if runs is None else None, batches_files)
    if notify:
      command_data['notify'] = {"channel": notify, "batches": list(batches)}
    if not os.environ.get('QA_BATCH_COMMAND_HIDE_LOGS'):
      response = notify_qa_database(object_type='batch', command={command_id: command_data}, **ctx.obj)
      notification = response.get('notification') if isinstance(response, dict) else None
      # in CI, results QA-Board refuses are lost: don't compute them
      exit_if_results_refused()


  tuning_search, filetype = load_tuning_search(tuning_search_dict, tuning_search_file)
  if tuning_search_dict or tuning_search_file:
    analytics.note(tuning=True)
  
  # What a batch's own settings replace, and what replaces them
  base_runner_options, cli_runner_overrides = batch_job_options(ctx, runner, runner_params, command_id)
  # For backward compatibility, combine for JobGroup
  default_runner_options = {**base_runner_options, **cli_runner_overrides}

  if runs is None:
    jobs = JobGroup(job_options=default_runner_options)
    inputs_iter = iter_inputs(batches, batches_files, ctx.obj['database'], ctx.obj['configurations'], ctx.obj['platform'], base_runner_options, config, ctx.obj['inputs_settings'], cli_runner_overrides=cli_runner_overrides, fail_if_unknown=True)
  else:
    explicit_runner_overrides = overrides_of_runs(cli_runner_overrides, keeps_runner=keeps_runs_runner)
    inputs_iter = run_annotations.of_redone(iter_runs(runs, default_input_type, ctx.obj['platform'], default_runner_options, explicit_runner_overrides), config)
    # They start together, with the options of the first run, e.g. its concurrency
    jobs = JobGroup(job_options=rerun_job_options(runs_job_options, default_runner_options, explicit_runner_overrides), split_by_job_options=False)

  def parameters_of(run_context) -> dict:
    """The parameters given to a test of a batch: --tuning's, the region of its input it's about (RunContext.annotation),
    and which annotations its batch asked for"""
    return {**ctx.obj['extra_parameters'], **{key: run_context.extra_parameters[key] for key in (INPUT_REGION, INPUT_ANNOTATIONS) if key in run_context.extra_parameters}}

  # tuning parameters the project describes for some tests only go to those tests (params_contract.TunedParameters)
  tuned_parameters, drawn = None, []
  if runs is None and tuning_search and tuning_search.get('parameter_search'):
    hook = getattr(entrypoint_module(config), 'params', None)
    if callable(hook):
      from .params_contract import TunedParameters
      inputs_iter = list(inputs_iter)
      # (each test of a sampled search draws its own values)
      drawn = [list(iter_parameters(tuning_search, filetype=filetype, extra_parameters=parameters_of(run_context))) for run_context in inputs_iter]
      tuned_parameters = TunedParameters(inputs_iter, hook, (
        (run_context, params) for run_context, combinations in zip(inputs_iter, drawn) for params, _, _ in combinations))

  to_notify: list = []
  # What --list and --save-runs print, in order: the jobs we start, and the runs we skip (as --list prints them)
  listed: list = []
  # (batch, input, parameters) of all the runs of these batches, those we skip too
  in_batches: list = []
  for index, run_context in enumerate(inputs_iter):
    extra_parameters, input_forwarded_args = ctx.obj['extra_parameters'], forwarded_args
    if runs is not None:
      # Each run from --runs-file has its own tuning parameters and forwarded arguments
      extra_parameters = {**ctx.obj['extra_parameters'], **run_context.extra_parameters}
      input_forwarded_args = [*forwarded_args, *extra_parameters.pop('forwarded_args', [])]
    else:
      extra_parameters = parameters_of(run_context)
    # a test without a parameter would run once per value: it runs once
    started_runs: set = set()
    for tuning_params, tuning_str, tuning_hash in drawn[index] if drawn else iter_parameters(tuning_search, filetype=filetype, extra_parameters=extra_parameters):
      if tuned_parameters is not None:
        kept = tuned_parameters.kept(run_context, tuning_params)
        run_key = json.dumps(kept, sort_keys=True, default=str)
        if run_key in started_runs:
          continue
        started_runs.add(run_key)
        if kept != tuning_params:
          from .conventions import pretty_hash
          tuning_params, tuning_str = kept, json.dumps(kept, sort_keys=True)
          tuning_hash = pretty_hash(tuning_str)
      run_context.output_dir = run_output_dir(ctx.obj, run_context, tuning_params, tuning_hash, prefix_outputs_path)
      run_context.extra_parameters = run_parameters(tuning_params, input_forwarded_args)
      in_batches.append((run_context.batch, run_context.rel_input_path.as_posix(), run_context.extra_parameters))

      if list_inputs:
        print(run_context.input_path)
        break

      matching_existing_output = known_run(run_context, existing_outputs)
      if action_on_existing=='assert-exists':
        if not matching_existing_output:
          ui.fail(f"--action-on-existing=assert-exists: QA-Board has no run of {run_context.rel_input_path} {run_context.configurations or ''} in this batch.",
                  hint="Run the batch first, or use another --action-on-existing (run, skip...).")
        run_context.output_dir = RunContext.from_api_output(matching_existing_output).output_dir

      if list_output_dirs:
        print(run_context.output_dir)
        break

      is_pending = matching_existing_output['is_pending'] if matching_existing_output else False
      succeeded = already_succeeded(run_context, matching_existing_output, action_on_existing)
      should_run = not is_pending and (action_on_existing=='run' or not succeeded)
      # With assert-exists, like skip, we don't do anything with the runs that succeeded
      if (not should_run and action_on_existing in ('skip', 'assert-exists') and not is_pending) or (is_pending and action_on_pending == 'skip'):
        listed.append({**serialize_paths(run_context.asdict()), "skipped": True})
        continue

      # The runs we start get a directory of their own when they were done before (qaboard/attempts.py). We reserve
      # it, to tell QA-Board and the runners where the run will be: the job's `qa run` then reserves the same one.
      # Not for pending runs: we may only wait for them, and if they have to run, their `qa run` reserves it.
      # (there is no `qa skip` or `qa assert-exists`: here those runs are pending, see --action-on-pending)
      starts_run = should_run or action_on_existing in ('skip', 'assert-exists')
      keeps_previous = 'QABOARD_RUN_KEEP' in os.environ or '--keep-previous' in (input_forwarded_args or [])
      if starts_run and not is_pending and not keeps_previous and saves_attempts(ctx.obj, custom_output=prefix_outputs_path):
        # dry runs (--list...) say where the run would be, without reserving it
        first_dir = attempts.split(run_context.output_dir)[0]
        run_context.output_dir = attempts.next_dir(first_dir) if dryrun else attempts.reserve_or_keep(run_context.output_dir)

      Runner = runners[run_context.job_options['type']]
      if getattr(Runner, "platform", default_platform) != default_platform:
        run_context.platform = getattr(Runner, "platform")
      command = run_command(ctx.obj, run_context, 'run' if starts_run else action_on_existing, tuning_str if tuning_params else None,
                            input_forwarded_args, gives_output=bool(prefix_outputs_path),
                            annotations=run_annotations.as_option(run_context, Path(ctx.obj['batch_dir']), shares_folder=not (uploads_files and run_context.job_options['type'] == 'kubernetes'), dryrun=dryrun))
      if "QA_BATCH_QUIET" not in os.environ:
        click.secho(command, fg='cyan', err=True)
        click.secho(f"   {run_context.output_dir if run_context.output_dir.is_absolute else run_context.output_dir.relative_to(subproject)}", fg='blue', err=True)
      command = as_started(command)
      run_context.command = command
      run_context.job_options['command_id'] = command_id
      job = Job(run_context)

      if should_notify_qa_database and not is_pending:
        if len(to_notify) >= 1_000 and not os.environ.get("QA_BATCH_ALLOW_MANY_RUNS"):
          raise ValueError("Sorry you are sending too many runs at once. Consider using --offline or get an approval.")
        # sent after the loop, several at a time (notify_runs)
        told = new_run_data(ctx.obj, run_context, matching_existing_output, root_command_id)
        if not starts_run and action_on_existing == 'sync':
          # its metrics are still about the annotations it had
          told = {key: value for key, value in told.items() if key not in ('annotations', 'annotations_used')}
        to_notify.append((job, told))
      if is_pending and matching_existing_output:
        # we find the run's results by its id: if it has to run again, it will be in another directory
        job.id = matching_existing_output['id']
        job.run_context.command = pending_run_command(command, job.id, action_on_pending, action_on_existing)
      jobs.append(job)
      listed.append(job)

  # QA-Board knows the runs before they start
  create_runs(to_notify)

  if runs is None and 'QA_BATCH_ONLY' not in os.environ and (gone := run_annotations.of_gone_annotations(in_batches, existing_outputs.values())):
    from .words import plural
    ui.warning(f"{plural(len(gone), 'run')} of before {'are' if len(gone) > 1 else 'is'} about annotations that were moved or deleted since, and still count in the results: {', '.join(gone[:5])}{'…' if len(gone) > 5 else ''}.",
               hint="Use another --label to have only the runs of now.")
  if runs is None and 'QA_BATCH_ONLY' not in os.environ and (others := run_annotations.of_other_questions(in_batches, existing_outputs.values())):
    from .words import plural
    ui.warning(f"{plural(others, 'run')} of before got the annotations of other sets, dates or labels, and still {'count' if others > 1 else 'counts'} in the results of the batch.",
               hint="Use another --label to have only the runs of now.")

  if list_contexts:
    print(json.dumps(listed_runs(listed), indent=2))
    if save_runs:
      write_runs(save_runs, listed, ctx)
    return

  if not dryrun:
    exit_if_results_refused()
    if to_notify:
      print_notification(notification)
    shared_local_changes_ready()
    is_failed = jobs.start(
      blocking=not no_wait,
      qa_context=ctx.obj,
    )
    if not no_wait:
      print_batch_summary(jobs)
      if not nested:  # the first `qa batch` says it for those its runs start
        warn_storage_quota(ctx, jobs)
    if save_runs:
      write_runs(save_runs, listed, ctx)

    set_ci_status(ctx.obj, jobs, is_failed)

    exit_if_results_refused()
    restore_local_changes(previous_local_changes)
    # restore verbosity: print_url is quiet in runs started by `qa batch`, but this one ends (unless it's nested)
    restore_batch_environment()
    if is_failed and not no_wait:
      if should_notify_qa_database:
        print_url(ctx, status="failure")
      sys.exit(1)
    elif should_notify_qa_database:
      print_url(ctx)


@qa.command()
@click.option('--file', '-f', 'files', multiple=True, help="Save specific files instead of artifacts indicated by yaml file. Supports python-glob-style wildcards - if calling from a shell wrap with single quotes.")
@click.option('--exclude', 'excluded_groups', multiple=True, help="Exclude specific artifact groups")
# Do we use this? yes in the API, but let's deprecate and remove for other uses...
@click.option('--out', '-o', 'artifacts_path', default='', help="Path to save artifacts in case of specified files")
@click.argument('groups', nargs=-1, type=click.UNPROCESSED, default=None)
@click.pass_context
def save_artifacts(ctx, files, excluded_groups, artifacts_path, groups):
  """
  Save what runs QA-Board starts itself (tuning, runs done again) need: qaboard.yaml, the batch files, and the
  `artifacts` of qaboard.yaml, e.g. binaries. In the commit's folder of the storage, or, without a storage shared with
  the server (`storage: upload`), on the server.
  """
  import filecmp
  from .config import config, root_qatools, subproject, artifacts_commit, artifacts_commit_root, uploads_files, default_batches_files, is_in_git_repo, qatools_config_paths
  from .utils import copy
  from .manifests import file_info

  # Without a storage shared with the server, they are sent to it, unless --out says where (the server restoring them)
  sends = uploads_files and not artifacts_path
  click.secho("Sending the artifacts to QA-Board" if sends else f"Saving artifacts in: {artifacts_commit if not artifacts_path else artifacts_path}", bold=True, underline=True)

  artifacts = {}

  if files:
    artifacts = {f"__{f}": {"glob": f} for f in files}
  else:
    if 'artifacts' not in config:
      config['artifacts'] = {}
    # We support both qaboard.yaml and qaboard.yaml for backward compatibility
    # Default artifacts
    config['artifacts']['__qaboard.yaml'] = {"glob": ['qaboard.yaml', 'qatools.yaml']}
    config['artifacts']['__qatools'] = {"glob": ['qatools/*', 'qa/*']}
    # Handle sub-projects
    # Without its qaboard.yaml, runs started from a subproject's artifacts would use the parent project's config
    config['artifacts']['__sub-qaboard.yaml'] = {"glob": [str(p.relative_to(root_qatools).parent / name) for p in qatools_config_paths for name in ('qaboard.yaml', 'qatools.yaml')]}
    config['artifacts']['__metrics.yaml'] = {"glob": config.get('outputs', {}).get('metrics')}
    config['artifacts']['__batches.yaml'] = {"glob": [str(p) for p in default_batches_files]}
    config['artifacts']['__envrc'] = {"glob": ['.envrc', '*/.envrc']} # we don't use ** since it's so slow...
    if groups:
      if excluded_groups:
        groups = [g for g in groups if g not in excluded_groups]
      artifacts = {g: config['artifacts'][g] for g in groups if g in config['artifacts'].keys()}
    else:
      artifacts = config['artifacts']
  logger.debug("artifacts: %s", artifacts)
  if not is_in_git_repo:
      ui.fail(f"{Path().resolve()} is not in a git repository (maybe in an artifacts folder): qa save-artifacts saves the artifacts of git commits.",
              hint="Run it in your project's git repository, after the build.")

  if sends:
    send_artifacts(ctx, {name: artifact_globs(artifact_config) for name, artifact_config in artifacts.items()})
    return

  # the manifests say which files are the commit's own: people see what the build made
  from .git import files_in_git
  in_git = files_in_git()
  for artifact_name, artifact_config in artifacts.items():
    click.secho(f'Saving artifacts: {artifact_name}', bold=True)
    # without a storage, the commit's folder is --out's
    manifests_dir = (artifacts_commit_root / artifacts_path / subproject) if uploads_files else artifacts_commit
    manifest_path = manifests_dir / 'manifests' / f'{artifact_name}.json'
    try:
      manifest_path.parent.mkdir(parents=True, exist_ok=True)
    except Exception as e:
      from .site_config import site_config
      ui.fail(f"Could not create {manifest_path.parent}, to save the artifacts: {e}",
              hint=["The disk may be full, or your quota reached.", site_config('QABOARD_STORAGE_HELP')])
    if manifest_path.exists():
      with manifest_path.open() as f:
        try:
          manifest = json.load(f)
        except Exception: 
          manifest = {}
    else:
      manifest = {} 

    nb_files = 0
    for path in artifact_paths(artifact_globs(artifact_config)):
        if artifacts_path:
          destination = artifacts_commit_root / artifacts_path / path
        else:
          destination = artifacts_commit_root / path
        logger.debug("%s -> %s", path, destination)
        if destination.exists() and filecmp.cmp(str(path), str(destination), shallow=True):
          # when working on subprojects, the artifact might be copied already,
          # but manifests are saved per-subproject
          if path.as_posix() not in manifest:
            manifest[path.as_posix()] = file_info(path, config=config)
          if in_git is not None:
            manifest[path.as_posix()]['in_git'] = path.as_posix() in in_git
          continue
        if ctx.obj['dryrun']:
          click.secho(str(path), dim=True)
        else:
          logger.info("copying %s", path)
        if not ctx.obj['dryrun']:
          copy(path, destination)
          manifest[path.as_posix()] = file_info(path, config=config)
          if in_git is not None:
            manifest[path.as_posix()]['in_git'] = path.as_posix() in in_git
        nb_files += 1

    if not ctx.obj['dryrun']:
      with manifest_path.open('w') as f:
        json.dump(manifest, f)
    if nb_files > 0:
      click.secho(f"{nb_files} files copied")

  if os.name == "nt" and not ctx.obj['dryrun']:
    from qaboard.compat import fix_linux_permissions
    fix_linux_permissions(artifacts_commit)

  # if the commit was deleted, this notification will mark it as good again 
  notify_qa_database(object_type='commit', **ctx.obj)
  exit_if_results_refused()


def artifact_globs(artifact_config) -> list[str]:
  """The patterns of an artifact group of qaboard.yaml, e.g. {glob: "build/*.so"}"""
  globs = artifact_config.get('globs', artifact_config.get('glob', [])) if isinstance(artifact_config, dict) else []
  return [g for g in (globs if isinstance(globs, list) else [globs]) if g]


def artifact_paths(globs: list[str]) -> list[Path]:
  """The files that match the patterns, relative to the current folder: the repository's root, as `qa` sees it"""
  from .compat import cased_path
  paths: dict[Path, None] = {}  # in order, once
  for g in globs:
    for path in Path('.').glob(g):
      path = cased_path(path)
      if path.is_file():
        paths[path] = None
  return list(paths)


def send_artifacts(ctx, groups):
  """`qa save-artifacts` without a storage shared with the server: sends the commit's artifacts to it (qaboard/commit_artifacts.py)"""
  from .config import project, subproject, commit_id
  from .api import qaboard_url
  from .commit_artifacts import listing, send, ArtifactsError, ServerTooOld
  files = {name: (subproject / 'manifests' / f'{name}.json', [p.as_posix() for p in artifact_paths(globs)]) for name, globs in groups.items()}
  # the groups of qaboard.yaml (qa's own start with __): one that matches nothing is likely saved before the build
  for name, (_, paths) in files.items():
    if not paths and not name.startswith('__'):
      ui.warning(f"The artifacts `{name}` match no files ({', '.join(groups[name])}).", hint="Run `qa save-artifacts` after the build.")
  if ctx.obj['dryrun']:
    for path in sorted({path for _, paths in files.values() for path in paths}):
      click.secho(path, dim=True)
    return
  if not commit_id or not re.fullmatch(r'[0-9a-f]{40}', str(commit_id)):
    ui.fail(f"QA-Board keeps artifacts for git commits, not for {commit_id}.", hint="Run `qa save-artifacts` in a git repository.")
  try:
    known = listing(qaboard_url, project.as_posix(), str(commit_id))
  except ServerTooOld as e:
    # so that CI jobs keep working with the servers that didn't take artifacts
    ui.warning(f"{e} The artifacts were not sent: runs can't be started from QA-Board.")
    return
  except ArtifactsError as e:
    ui.fail(f"{e} The artifacts were not sent.")
  # The server keeps artifacts for commits it knows: we send the commit first, also outside CI
  if notify_qa_database(object_type='commit', **{**ctx.obj, 'share': True}) is None:
    exit_if_results_refused()
    ui.fail("QA-Board didn't save the commit (see above): the artifacts were not sent.")
  try:
    from .git import files_in_git
    sent = send(qaboard_url, project.as_posix(), str(commit_id), files, known, in_git=files_in_git())
  except ArtifactsError as e:
    ui.fail(str(e))
  plural = lambda n: f"{n} file{'s' if n != 1 else ''}"
  already = f", {plural(sent['skipped'])} already there" if sent['skipped'] else ""
  if sent.get('to_bucket'):
    already = f", {sent['to_bucket']} of them to the project's bucket{already}"
  click.secho(f"Sent {plural(sent['sent'])} ({sent['bytes'] / 1024**2:.1f} MB){already}. Runs started from QA-Board use them: "
              f"{qaboard_url}/{project.as_posix()}/commit/{commit_id}", fg='green')
  # if the commit's artifacts were deleted, this marks them as good again
  notify_qa_database(object_type='commit', **{**ctx.obj, 'share': True})
  exit_if_results_refused()


# The commands of other modules are imported when they're used: importing them all took a third of the time `qa` needs to
# start. Here is what `qa --help` and completion say about them: the first sentence of their help, tests/test_startup.py checks it
for _name, _target, _help in (
  ('agent', '.agent:agent', "Run the batches people start from QA-Board, and write their exports, on your machines."),
  ('annotations', '.annotations:annotations', "The regions people and tools marked on inputs, in QA-Board."),
  ('api', '.api_command:api', "Call QA-Board's HTTP API with your sign-in, and print its answer."),
  ('auth', '.auth:auth', "Sign in to QA-Board, so that runs you send are signed as yours."),
  ('check-bit-accuracy', '.bit_accuracy:check_bit_accuracy', "Check that the runs of this commit have the same files as the reference's, bit for bit."),
  ('check-bit-accuracy-manifest', '.bit_accuracy:check_bit_accuracy_manifest', "Check that the runs of this commit match the manifests saved next to their inputs, file by file."),
  ('collections', '.input_collections:collections', "Collections of inputs saved in QA-Board."),
  ('fetch-artifacts', '.commit_artifacts:fetch_artifacts', "Download a commit's artifacts from QA-Board, once, and print their folder: cd \"$(qa fetch-artifacts --project P --commit C)\"."),
  ('gate', '.gate.command:gate', "Fail when quality regresses vs a reference (experimental)."),
  ('inputs', '.inputs:inputs', "Inputs in QA-Board, before any run uses them."),
  ('mcp', '.mcp_server:mcp_command', "Serve QA-Board to coding agents and chat clients, over MCP (stdio)."),
  ('optimize', '.optimize:optimize', "Search for the parameters that optimize your metrics."),
  ('project', '.projects_command:project', "Create projects on QA-Board before their first results, and archive them."),
  ('restore', '.restore:restore', "Make a branch with the code a local run ran: its commit, and its uncommitted changes."),
  ('upload', '.upload_command:upload', "Save files as a run in QA-Board, without a run() function: test reports, benchmark files, profiles, any file."),
):
  qa.add_lazy_command(_name, _target, _help)
# started by the server's scripts
qa.add_lazy_command('send-batch-log', '.batch_log:send_batch_log', "Copy stdin to stdout, and append it to the log of the batch QA-Board started (`command_id`), on the server.", hidden=True)


@qa.command(name='runs')
@click.argument('url', required=False)
@click.option('--project', help="The project, when not giving a URL, e.g. group/repo")
@click.option('--commit', help="A commit id, branch or tag. Default: the latest commit with results, or what the URL says.")
@click.option('--batch', help="The batch of runs. Default: what the URL says, or 'default'.")
@click.option('--filter', 'filter_', help="Keep the runs matching a filter, like the web app's filter box.")
@click.option('--side', type=click.Choice(['new', 'reference']), default='new', show_default=True, help="Which runs of the URL: the compared ones (new), or those of the reference bar (?reference=&batch_ref=).")
@click.option('--server', help="The QA-Board server, when the URL doesn't say (e.g. served under a path prefix).")
@click.option('--json', 'as_json', is_flag=True, help="Print the runs as JSON: input, configs, params, metrics, output_dir...")
@click.option('--include-deleted', is_flag=True, help="Also list runs whose files were deleted.")
@click.option('--include-hidden', is_flag=True, help="Also list runs the web app doesn't show with the batch, like qa optimize's iterations.")
@click.option('--experiment', help="Runs across commits, like the Runs page: this experiment's and those under it, e.g. backbone/lr-sweep.")
@click.option('--since', type=click.IntRange(min=1), help="Runs across commits, from the last days (default: 30).")
@click.option('--mine', is_flag=True, help="Runs across commits: only yours.")
def runs_command(url, project, commit, batch, filter_, side, server, as_json, include_deleted, include_hidden, experiment, since, mine):
  """
  List the runs a web app page shows, from its URL: their folders, one per line, or everything with --json.

      qa runs "https://qaboard/my/project/commit/abc123?batch=ci&filter=night"
      qa runs "https://qaboard/my/project/runs/backbone/lr-sweep"
      qa runs --project my/project --experiment backbone/lr-sweep --since 7 --json

  It doesn't run anything, and works outside a project (give `runs` first: `qa runs ...`).
  From Python: `qaboard.runs(url)`.
  """
  from .results import runs, ResultsError
  if not url and not project:
    raise click.UsageError("Give the address of a page of the web app, or --project (and --commit, --batch, or --experiment).")
  try:
    found = runs(url, project=project, commit=commit, batch=batch, filter=filter_, side=side, server=server,
                 include_deleted=include_deleted, include_hidden=include_hidden,
                 experiment=experiment, since=since, scope='mine' if mine else None)
  except (ResultsError, ValueError) as e:
    from .credentials import fix_for
    body = getattr(e, 'body', None)
    refused = body if isinstance(body, dict) and body.get('reason') else None
    unreachable = isinstance(e, ResultsError) and e.status is None
    ui.fail(str(e), hint=fix_for(refused, ci=is_ci) if refused else "Check the URL, or --server and QABOARD_URL. `qa doctor` checks the connection." if unreachable else None)
  if as_json:
    print(json.dumps([r.to_dict() for r in found], indent=2))
  else:
    if not found:
      # runs across commits (--experiment, a Runs page's address) have no side
      if found.side:
        ui.warning(f"No run matches ({found.side.project}, commit {found.commit or found.side.commit or found.side.branch}, batch {found.side.batch!r}, filter {found.side.filter!r}).")
      else:
        ui.warning("No run matches.")
    if found and ui.rich_output(sys.stdout):
      # on terminals, a table. Piped, the folders, one per line, for scripts
      from .targets import describe
      some_missed = any(run.status == 'missed' for run in found)
      ui.print_table(['input', 'configurations', 'status', *(['misses its targets'] if some_missed else []), 'folder'], [
        [run.input, serialize_config(list(run.configs)) or '-', 'ok' if run.status == 'finished' else run.status,
         *([describe(run.missed) if run.status == 'missed' else ''] if some_missed else []),
         str(run.output_dir) if run.output_dir else '(no folder)']
        for run in found
      ], styles=[{'failed': 'red', 'missed': 'yellow'}.get(run.status) for run in found])
      return
    for run in found:
      if run.output_dir:
        print(run.output_dir)
      else:
        ui.warning(f"No folder for {run}")


@qa.command()
@click.pass_context
def init(ctx):
  """
  Start a project: write a sample qaboard.yaml, an entrypoint and batches.

  \b
  Examples:
    qa init
    qa --dryrun init      # show what it would write
  """
  from .init import qa_init
  qa_init(ctx)


@qa.command()
@click.option('--runner', show_default=True, shell_complete=complete_runners, help="The runner to check: local, lsf, celery, dask... By default, the one `qa batch` uses.")
@click.option('--test-job', is_flag=True, help="Also start a small job with the runner, to check that it runs, where, as who, and what it can access. It can take a few minutes, e.g. waiting for a slot.")
@click.option('--json', 'as_json', is_flag=True, help="Print the checks as JSON on stdout (ok, exit_code, errors, warnings, next_step, checks: section, name, status, message, fix); only the summary line goes to stderr.")
@click.pass_context
def doctor(ctx, runner, test_job, as_json):
  """
  Check that you can run batches, and say how to fix what's wrong.

  \b
  It checks, and says what to do about each problem:
  - qa and qaboard.yaml: version, configuration, entrypoint, batches, git
  - the QA-Board server: reachable, signed in, your role in the project
  - the storage: the results' folder is writable and the server sees it, the inputs are there
  - the runner: e.g. for LSF that bsub works and the queue exists, for Celery that workers answer

  \b
  It checks what runs whose results show in QA-Board need, like `qa batch`.
  With `qa --offline doctor`, only what local runs need. Exits with 1 if something must be fixed.

  \b
  Examples:
    qa doctor
    qa doctor --runner lsf --test-job
  """
  from .doctor import run_doctor, Report
  if not given(ctx, 'runner'):
    # like `qa batch --runner`
    runner = os.environ.get('QA_BATCH_RUNNER') or runner
  if not as_json:
    sys.exit(run_doctor(ctx.obj, runner=runner, test_job=test_job))
  from .json_output import stdout_to_stderr, print_json
  # the JSON has every check: stderr only gets the summary, agents don't read the report twice
  lines: list[str] = []
  report = Report(echo=lambda message='': lines.append(str(message)))
  with stdout_to_stderr():
    exit_code = run_doctor(ctx.obj, runner=runner, test_job=test_job, echo=report.echo, report=report)
  summary = next((line for line in reversed(lines) if line.strip()), None)
  if summary:
    click.echo(summary, err=True)
  print_json({"runner": runner, "offline": bool(ctx.obj.get('offline')), **report.as_json()})
  sys.exit(exit_code)



@qa.group(name='completion')
def completion_command():
  """
  Shell completion: complete qa's commands, options, batch names, --input paths, --platform...

  \b
  Completion reads qaboard.yaml and the batches files, never QA-Board: it works offline.
  It needs the shell to find `qa` (in your PATH).

  \b
  Examples:
    qa completion install          # for your shell ($SHELL), then open a new shell
    qa completion install zsh
    qa completion bash > ~/.qa-completion.bash   # the script, to load it yourself
  """


def shell_argument(command):
  return click.argument('shell', required=False, type=click.Choice(completion.SHELLS))(command)


@completion_command.command(name='install')
@shell_argument
@click.option('--json', 'as_json', is_flag=True, help="Print what was installed as JSON: shell, script, startup_file, startup_file_changed.")
def completion_install(shell, as_json):
  """
  Install completion for your shell (bash, zsh, fish, powershell). Default: $SHELL's.

  \b
  It writes the script in qa's configuration folder (fish: ~/.config/fish/completions/qa.fish),
  and loads it from ~/.bashrc, ~/.zshrc or your PowerShell $PROFILE, once. Doing it again updates the script.
  """
  shell = shell or completion.detect_shell()
  if not shell:
    raise click.UsageError(f"Could not tell your shell from $SHELL: give it, one of {', '.join(completion.SHELLS)}")
  installed = completion.install(shell)
  if as_json:
    click.echo(json.dumps(installed, indent=2))
    return
  click.secho(f"Installed completion for {shell}: {installed['script']}", fg='green', err=True)
  if installed['startup_file_changed']:
    click.echo(f"Loaded from {installed['startup_file']}. Open a new shell to use it.", err=True)
  elif installed['startup_file']:
    click.echo(f"{installed['startup_file']} already loads it. Open a new shell to use the update.", err=True)
  else:
    click.echo("Open a new shell to use it.", err=True)


def _script_command(shell):
  def print_script():
    click.echo(completion.source(shell))
  print_script.__name__ = f"completion_{shell}"
  return completion_command.command(name=shell, help=f"Print the {shell} completion script, to load it yourself.")(print_script)

for _shell in completion.SHELLS:
  _script_command(_shell)


@qa.command(name='version')
@click.option('--json', 'as_json', is_flag=True, help="Print as JSON: qaboard, python, click, platform, executable, package.")
def version_command(as_json):
  """Print qa's version (also: qa --version)."""
  from . import __version__
  if not as_json:
    click.echo(f"qa, version {__version__}")
    return
  import platform
  from importlib.metadata import version
  click.echo(json.dumps({
    "qaboard": __version__,
    "python": platform.python_version(),
    "click": version('click'),
    "platform": sys.platform,
    "executable": sys.executable,
    "package": str(Path(__file__).resolve().parent),
  }, indent=2))


# We want to allow both
# 1. Late "--list" args like "qa batch my-batch --list", which requires allow_interspersed_args=True
# 2. "--" to specifcy args to be forwarded in "qa batch", which would require allow_interspersed_args=False
# So the only good way to solve it is to handle -- before click even runs...
def split_dashdash():
  if '--' in sys.argv:
      idx = sys.argv.index('--')
      pre = sys.argv[:idx]
      post = sys.argv[idx + 1:]
      sys.argv = pre  # Click will see only "before"
      return post
  return []

def init_sentry():
  """
  In CI, report errors to the Sentry project set by the site (QABOARD_SENTRY_DSN), if any.
  The CA bundle that signed the Sentry server's certificate can be set with SENTRY_CA_CERTS or QABOARD_SENTRY_VERIFY
  (a path, "system", or "false" to not check it), see qaboard/sentry_utils.py.
  """
  from .site_config import site_config
  dsn = site_config("QABOARD_SENTRY_DSN")
  if not os.environ.get("CI") or not dsn:
    return
  import sentry_sdk
  from . import __version__
  from .sentry_utils import sentry_options
  ca_setting = site_config("SENTRY_CA_CERTS") or site_config("QABOARD_SENTRY_VERIFY")
  sentry_sdk.init(**sentry_options(
    dsn,
    release=f"qaboard@{__version__}",
    environment="ci",
    traces_rate=1.0,
    # `qa` runs are short
    profile_session_rate=0,
    ca_setting=ca_setting,
  ))


def main():
  if completion.is_completing():
    # fast, quiet and offline: no update check, no Sentry, no usage event (the `qa` group's callback doesn't run)
    completion.register_shells()
    qa(obj={"forwarded_args": []}, auto_envvar_prefix='QA', complete_var=completion.COMPLETE_VAR)
    return
  # not on `import qaboard`: scripts using the package shouldn't wait for PyPI
  from .check_for_updates import check_for_updates
  check_for_updates()
  init_sentry()
  from .compat import ensure_cli_backward_compatibility
  ensure_cli_backward_compatibility()
  forwarded_args = split_dashdash()
  # click exits with SystemExit: we read the exit code for the usage event, then exit the same way
  exit_code = 0
  try:
    qa(
      obj={"forwarded_args": forwarded_args},
      auto_envvar_prefix='QA',
    )
  except SystemExit as e:
    exit_code = e.code if isinstance(e.code, int) else (0 if e.code is None else 1)
    raise
  except BaseException as e:
    exit_code = 1
    # a qaboard.yaml we can't read is not a bug of qa. Code that imports qaboard gets the exception
    from yaml import YAMLError
    if isinstance(e, YAMLError) and not ui.verbose():
      ui.error(f"{getattr(getattr(e, 'problem_mark', None), 'name', None) or 'qaboard.yaml'} is not valid YAML: {ui.yaml_problem(e)}",
               hint="Fix the YAML syntax at that line. `qa doctor` checks qaboard.yaml.")
      raise SystemExit(1)
    # nor is a server we can't reach: what went wrong, without the traceback (with --verbose)
    if isinstance(e, Exception) and ui.is_connection_error(e) and not ui.verbose():
      from .api import qaboard_url
      ui.error(f"Could not reach QA-Board at {qaboard_url}: {ui.request_problem(e)}.",
               hint="Check that the server is up and that QABOARD_URL is right, or use `qa --offline`. `qa --verbose` shows the traceback.")
      raise SystemExit(1)
    raise
  finally:
    analytics.finish(exit_code)

if __name__ == '__main__':
  main()
