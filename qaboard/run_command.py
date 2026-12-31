"""The commands of the runs that `qa batch` gives its runner: `qa --label ... run --input ...`"""
import os
import re
from shlex import quote
from typing import Any

from . import bucket_inputs
from .config import get_default_database, get_default_configuration, default_batch_label, default_platform, on_windows
from .conventions import serialize_config
from .run import RunContext


def shell_value(value) -> str:
  """
  A value in the runs' commands, that runners give to a POSIX shell (a site's runner may translate them, e.g. to
  PowerShell). Labels, inputs and databases come from batch files, from the web app, or from the server when an agent
  runs us: they stay values.
  """
  if not on_windows:
    return quote(str(value))
  from .compat import escaped_for_cli
  return escaped_for_cli(str(value))


def run_command(obj: dict[str, Any], run_context: RunContext, action: str, tuning_str: str | None, forwarded_args: list[str], gives_output: bool, annotations: str | None = None) -> str:
  """
  The command of a run, as people would type it: it says only what isn't the default.
  `obj`: the options of `qa` (ctx.obj). `action`: run, sync or postprocess. `tuning_str`: its parameters, as JSON, if any.
  `annotations`: those it gets (run_annotations.as_option).
  """
  from .config import default_input_type
  # We could serialize properly the run_context/runner_options, and e.g. call "qa --pickled-cli" and use the CLI command below just for logs...
  configuration_str = serialize_config(run_context.configurations)
  args = [
    "qa",
    # runs share like their batch: those of a batch that can't share stay local too (config.default_share)
    '--offline' if obj['offline'] or not obj['share'] else None,
    f'--label {shell_value(obj["raw_batch_label"])}' if obj["raw_batch_label"] != default_batch_label else None,
    f'--platform {shell_value(run_context.platform)}' if run_context.platform != default_platform else None,
    f'--type {shell_value(run_context.type)}' if run_context.type != default_input_type else None,
    # (in a bucket: its URL, the machine that runs has its own cache or mount)
    f'--database {shell_value(bucket_inputs.url_of(run_context.database) or run_context.database.as_posix())}' if run_context.database != get_default_database(obj['inputs_settings']) else None,
    # We can't use --config, or "-c A -c B" until we ensure all clients updated a version supporting it
    f'--configuration {shell_value(configuration_str)}' if configuration_str != get_default_configuration(obj['inputs_settings']) else None,
    f'--tuning {shell_value(tuning_str)}' if tuning_str else None,
    f'--annotations {shell_value(annotations)}' if annotations else None,
    action,
    f'--input {shell_value(run_context.rel_input_path)}',
    f'--output {shell_value(run_context.output_dir)}' if gives_output else None,
    # we can't use "--" here directly since we want to allow "qa batch mybatch --some-flag-for-qa-run-like --save-manifests-in-database"
    # we would need to be a little bit accurate in how we handle this...
    ' '.join(shell_value(a) for a in forwarded_args) or None,
  ]
  return ' '.join(arg for arg in args if arg is not None)


def as_started(command: str) -> str:
  """The run's command as runners start it, from the repository's root"""
  from .config import subproject
  if 'QA_TESTING' in os.environ:
    # we want to make sure we test the current code
    command = re.sub('^qa', 'python -m qaboard', command)
  if str(subproject) != '.':
    command = f"cd {shell_value(subproject)} && {command}"
  return command


def pending_run_command(command: str, output_id, action_on_pending: str, action_on_existing: str) -> str:
  """The command for a run that is pending already, as asked with --action-on-pending. `command` does it again."""
  wait_command = f"qa wait --output-id {output_id}"
  if action_on_pending == "sync":
    return wait_command
  if action_on_pending == "wait":
    return wait_command if action_on_existing in ("skip", "assert-exists") else f"{wait_command} || {command}"
  assert action_on_pending == "run"
  return command
