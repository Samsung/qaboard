"""
Sample implementation of a CLI wrapper with QA-Board.
"""
import sys
import subprocess

import click
from qaboard import Metric


def run(context):
  """
  Runs your code, creates files under context.output_dir, and returns metrics.
  """
  click.secho("Edit qa/main.py to run *your* code using the context", fg='blue', bold=True)
  useful_context_keys = (
    'output_dir',         # Where you're expected to save results
    'input_path',         # .database / .rel_input_path
    # 'type',             # Useful if you need to handle different input types.. Read the docs!
    # 'input_metadata',   # Read the docs to enable this!
    # 'annotation',       # The annotation to run on, with its region {x, y, w, h} or {start, end}, in batches with `one_run_per: annotation` or a collection of regions. Else None
    # 'annotations',      # Those of the input, in batches with `annotations`: e.g. the ground truth
    'configs',          # List of configurations, the meaning is 100% on your side!
    'params',             # Merge of all the dicts in `configurations` and extra_parameters
    'platform',
    'forwarded_args',     # Extra list of CLI args, eg `qa batch --my-custom-extra-flag`
  )
  cli_formatter = {}
  for key in useful_context_keys:
    value = getattr(context, key)
    cli_formatter[key] = value
    click.secho(f"  .{key}:  {value}", fg='blue')
  # A common thing to do is running an executable (your compiled code, a script...),
  # or importing your Python code and calling it.

  # To get started with minimal effort and as example,
  # we run the extra CLI flags passed by the user.
  arg_format = lambda a: a.format(**cli_formatter)
  command = " ".join([arg_format(a) for a in context.forwarded_args])

  if command:
    click.secho("Below we run the CLI flags you gave qa:", fg='blue', bold=True)
    click.secho(f"> {command}", fg='blue')
  else:
    click.secho(f"Try to run something! eg:  qa {' '.join(sys.argv[1:])}"+ " 'echo {input_path} => {output_dir}'", fg='blue', bold=True)
    return {"is_failed": False}

  if context.dryrun:
    return {"is_failed": False}

  before = set(context.output_dir.rglob('*'))
  # What the command prints is saved in the run's log.txt (on Windows, only what Python prints:
  # pass stdout=subprocess.PIPE and print its output)
  returncode = subprocess.run(command, shell=True, cwd=context.output_dir).returncode
  if returncode != 0:
    return {"is_failed": True, "returncode": returncode}
  created = [path for path in set(context.output_dir.rglob('*')) - before if path.is_file()]
  return {"is_failed": False, **measure(created)}


def measure(created):
  """
  The metrics: the few numbers that say how good a run is. QA-Board compares them with the reference's.
  `smaller_is_better` says which changes are improvements, in green, and which are regressions, in red.
  All the options: https://samsung.github.io/qaboard/docs/computing-quantitative-metrics
  """
  # qa writes system.series.json during the run, and a temporary .system.series.json.* to replace it
  size = sum(path.stat().st_size for path in created if 'system.series.json' not in path.name)
  return {
    # Replace it with your own metrics, e.g.
    #   "psnr": Metric(psnr, label="PSNR", suffix=" dB", smaller_is_better=False, target=30),
    #   "error_rate": Metric(errors / total, label="Error rate", suffix="%", scale=100, smaller_is_better=True),
    "output_size": Metric(size / 1e6, label="Output size", suffix=" MB", smaller_is_better=True),
  }


# Optional: a function that computes metrics and plots from what run() wrote. `qa postprocess` calls it again without
# doing the run again, e.g. to add a metric to runs that took hours.
# def postprocess(runtime_metrics, context):
#   return {**runtime_metrics, **my_metrics(context.output_dir / 'my-output.txt')}
