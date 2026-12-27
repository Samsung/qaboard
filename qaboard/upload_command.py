"""
`qa upload`: saves files as a run, without a `run()` function to write. For what other tools already produced: test
reports, benchmark files, profiles, coverage, logs.

    pytest --junitxml=junit.xml --benchmark-json=pytest.benchmarks.json
    qa upload junit.xml pytest.benchmarks.json
    qa upload allure-results/          # Allure's folder: its results also go in one file, allure-results.json
    qa upload --each-row results.csv --input-from scene    # a table: a run per row (qaboard/result_tables.py)
    qa upload results.json             # what `promptfoo eval -o results.json` writes: a run per test (qaboard/promptfoo.py)

It is `qaboard.start_run()` from the shell (qaboard/active_run.py): the run has the same identity as any run (project,
commit, batch, input, configurations), so the web app compares it with the reference's. The files are saved in the
storage shared with the server, or sent to it without one (qaboard/upload.py). Test reports and benchmark files
give the run its metrics (qaboard/junit.py, qaboard/benchmarks.py), read like the web app's viewers read them. Robots' recordings
(.mcap, .bag, .db3) give the events in their logs, plots and metrics (qaboard/recordings.py).
"""
import functools
import glob
from importlib import import_module
import json
import os
import posixpath
import shlex
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any, NamedTuple, NoReturn

import click

from .conventions import ci_project
from .metrics import Metric


class RunToSend(NamedTuple):
  name: str
  files: dict[str, Path]
  metrics: dict[str, Any]
  # a run per test of a file: what tells them apart, what describes the test, why it couldn't run
  configurations: list[Any] = []
  metadata: dict[str, Any] = {}
  error: str | None = None


def trends_url(run: Any, metrics: dict[str, Any] | None) -> str | None:
  """The branch's Trends page in the web app, when the run was sent and its metrics say how they group (tests, benchmarks)"""
  from urllib.parse import quote
  from .metrics import normalize
  grouped = any(definition.get('group') for definition in normalize(metrics or {})[1].values())
  branch = run._setup.commit_data.get('commit_branch') if hasattr(run, '_setup') else None
  server = getattr(run, 'server', None)
  # (runs outside git have no branch: their placeholder, "<local:alice>", isn't one)
  if not (grouped and getattr(run, 'sent', False) and server and run.project and branch) or branch.startswith('<'):
    return None
  return f"{server}/{quote(run.project)}/trends/{quote(branch)}"


def expand(paths: tuple[str, ...]) -> list[Path]:
  """The files and folders to upload: those given, and those matching the patterns the shell didn't expand"""
  found: list[Path] = []
  for path in paths:
    if Path(path).exists():
      found.append(Path(path))
      continue
    matches = sorted(glob.glob(path, recursive=True)) if glob.has_magic(path) else []
    if not matches:
      raise click.UsageError(f"{path}: no such file or folder")
    found.extend(Path(match) for match in matches)
  return found


# What every run's folder has, written by QA-Board: uploaded files can't take their names
RESERVED_FILES = ('run.json', 'metrics.json', 'metrics_definitions.json', 'manifest.outputs.json', 'manifest.inputs.json', 'series.json', 'series.jsonl')


def files_in(folder: Path, skipped: Path) -> list[Path]:
  """The files of a folder, without hidden folders (.git, .venv...) nor `skipped`: where runs are saved on this computer"""
  from .upload import is_outside_link, warn_outside_links
  found: list[Path] = []
  for root, dirs, names in os.walk(folder):
    dirs[:] = sorted(d for d in dirs if not d.startswith('.') and (Path(root) / d).resolve() != skipped)
    found.extend(Path(root) / name for name in sorted(names))
  # links to files elsewhere, e.g. ~/.ssh, aren't sent: links inside the folder are
  outside = [file for file in found if is_outside_link(file, folder)]
  if outside:
    warn_outside_links([file.relative_to(folder).as_posix() for file in outside])
  return [file for file in found if file.is_file() and file not in outside]


def files_of(paths: list[Path], rename: str | None = None, skipped: Path | None = None) -> dict[str, Path]:
  """
  {path in the run's folder: file}. A file keeps its name, a folder its name and what is in it.
  - rename: another name for the only file, or folder, given.
  - skipped: a folder left out of the folders given: this computer's copy of the runs, which is inside "." in a project.
  """
  if rename is not None and len(paths) != 1:
    raise click.UsageError("--as names one file or folder: give only one, or use --each.")
  if rename is not None and (Path(rename).is_absolute() or '..' in Path(rename).parts or not Path(rename).name):
    raise click.UsageError(f"--as {rename}: give a name in the run's folder, like junit.xml or reports/junit.xml")
  files: dict[str, Path] = {}
  def add(name: str, file: Path) -> None:
    if name in files and files[name].resolve() != file.resolve():
      raise click.UsageError(f"{files[name]} and {file} would both be saved as {name} in the run: upload their folder instead, or one run each with --each.")
    if name in RESERVED_FILES:
      hint = " Give its metrics with --metrics metrics.json." if name == 'metrics.json' else ''
      raise click.UsageError(f"{file}: every run has a {name} that QA-Board writes. Save yours under another name, with --as or in a folder.{hint}")
    files[name] = file
  for path in paths:
    name = rename if rename is not None else path.resolve().name
    if path.is_dir():
      for file in files_in(path, skipped or Path(os.devnull)):
        add((Path(name) / file.relative_to(path)).as_posix(), file)
    else:
      add(Path(name).as_posix(), path)
  if not files:
    raise click.UsageError(f"Nothing to upload: {', '.join(str(p) for p in paths)} {'has' if len(paths) == 1 else 'have'} no files.")
  return files


def with_allure_results(files: dict[str, Path], folder: Path) -> dict[str, Path]:
  """
  `files`, and for each folder of Allure results among them (allure-results/<uuid>-result.json, one per test and
  retry), the same results in one file next to it (written in `folder`): allure-results.json for allure-results/,
  else <folder>.allure-results.json. The test viewer, the comparison with the reference, Trends and the tests' metrics
  read that file like any test report; the folder is saved as it is, attachments included.
  """
  from .test_reports import combine_allure_results, is_allure_result
  parents = sorted({posixpath.dirname(name) for name in files if is_allure_result(name)})
  added = dict(files)
  for parent in parents:
    if not parent:
      name = 'allure-results.json'
    elif posixpath.basename(parent).lower().endswith('allure-results'):
      name = f"{parent}.json"
    else:
      name = f"{parent}.allure-results.json"
    if name in added:
      continue  # theirs
    results = [file for file_name, file in files.items() if is_allure_result(file_name) and posixpath.dirname(file_name) == parent]
    try:
      combined = combine_allure_results(results)
    except ValueError:
      continue  # none is valid
    path = folder / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(combined)
    click.secho(f"qaboard: {parent or '.'}/ has {len(results)} Allure results: saved together as {name}, that the test viewer opens", dim=True, err=True)
    added[name] = path
  return added


def read_metrics(files: dict[str, Path]) -> dict[str, Any]:
  """The metrics of the test reports and benchmark files among `files`, recognized by their names like the web app does"""
  from .junit import junit_metrics, merge_reports
  from .test_reports import is_test_report, read_test_report
  from .benchmarks import is_benchmarks, benchmark_metrics, read_benchmarks
  metrics: dict[str, Any] = {}
  reports: list[list[dict[str, Any]]] = []
  has_reports = False
  benchmark_files = [name for name in files if is_benchmarks(name)]
  for name, file in files.items():
    try:
      if is_test_report(name):
        # several reports are one suite in pieces (Maven and Gradle write a file per class): their tests add up.
        # A test in several of them (junit.xml and the re-run of its failures, rerun.junit.xml) counts once
        reports.append(read_test_report(file))
        has_reports = True
      elif name in benchmark_files:
        benchmarks = read_benchmarks(file)
        # several benchmark files: their file's name tells apart benchmarks with the same name, and their charts. Not
        # BenchmarkDotNet's, a file per class: the class is in the benchmarks' names
        stem = Path(name).name.split('.')[0]
        several = len(benchmark_files) > 1 and benchmarks.source != 'benchmarkdotnet'
        metrics.update(benchmark_metrics(benchmarks, prefix=f"{stem}_" if several else '', group=f"Benchmarks/{stem}" if several else 'Benchmarks'))
    except Exception as e:
      from .ui import warning
      warning(f"No metrics read from {file}: {e}")
  if has_reports:
    metrics.update(junit_metrics(merge_reports(reports)))
  for name, file in files.items():
    # a test report under another name is only a file: say how to make it more
    suggested = unnamed_report(name, file)
    if suggested:
      click.secho(f"NOTE: {file} looks like a test report, but isn't named like one (junit.xml, *.junit.xml, TEST-*.xml, go-test.json, "
                  f"*.trx, ctrf-report.json, *.tap, allure-results/): it is saved as any file. For the test viewer and the tests' metrics, save it with --as {suggested}.", fg='yellow', err=True)
  return metrics


# The name to give a test report of each format with --as
REPORT_NAMES = {'junit': 'junit.xml', 'go': 'go-test.json', 'ctrf': 'ctrf-report.json'}


def unnamed_report(name: str, file: Path) -> str | None:
  """The name to give `file`, a test report under a name that isn't one, else None"""
  from .test_reports import detect_format, is_allure_result, is_test_report, read_test_report
  if is_test_report(name) or is_allure_result(name) or not name.lower().endswith(('.xml', '.json', '.jsonl', '.ndjson')) or file.stat().st_size >= 50e6:
    return None
  try:
    with file.open('rb') as f:
      format = detect_format(f.read(2048))
    if format not in REPORT_NAMES:
      return None
    # benchmarks.json, metrics.json...: only what reads as tests
    return REPORT_NAMES[format] if read_test_report(file) else None
  except Exception:
    return None


def given_metrics(pairs: tuple[str, ...], metrics_file: str | None) -> tuple[dict[str, Any], bool]:
  """
  The metrics of --metrics FILE, then of -m key=value: numbers, true/false, else texts. And whether the file says that
  the run failed. FILE is like the metrics.json that `qa run` reads and writes (qaboard/metrics.py). They're checked
  here, before anything is sent, and given back as such a file says them: a value, or {"value": 31.2, "suffix": " dB"}.
  """
  from .active_run import checked_metrics
  from .metrics import normalize, read_metrics_file
  from .targets import split_reasons
  values: dict[str, Any] = {}
  definitions: dict[str, dict[str, Any]] = {}
  is_failed = False
  if metrics_file:
    try:
      values, definitions = read_metrics_file(Path(metrics_file), lambda message: click.secho(f"WARNING: {message}", fg='yellow', err=True))
    except (OSError, ValueError) as e:
      raise click.UsageError(f"--metrics {metrics_file}: {e}")
    # the file of a `qa run`: whether it failed, and how long it took. Uploading takes another time
    is_failed = values.pop('is_failed', None) is True
    values.pop('compute_time', None)
  pair_values = named_values(pairs, '-m', 'metrics as name=value, like -m accuracy=0.93')
  if 'is_failed' in pair_values:
    raise click.UsageError("-m is_failed: use --failed to say that the run failed")
  from_pairs = normalize(pair_values, lambda message: click.secho(f"WARNING: {message}", fg='yellow', err=True))
  values.update(from_pairs[0])
  definitions.update(from_pairs[1])
  try:
    checked_metrics({key: value for key, value in split_reasons(values)[0].items() if not (key == 'params' and isinstance(value, dict))})
  except (TypeError, ValueError) as e:
    raise click.UsageError(f"{f'--metrics {metrics_file}: ' if metrics_file else ''}{str(e).removeprefix('run.log_metrics(): ')}")
  return {key: {'value': value, **definitions[key]} if key in definitions else value for key, value in values.items()}, is_failed


def named_values(pairs: tuple[str, ...], option: str, expected: str) -> dict[str, Any]:
  """NAME=VALUE options as a mapping: values are JSON (numbers, true/false, lists), else texts"""
  values: dict[str, Any] = {}
  for pair in pairs:
    key, separator, value = pair.partition('=')
    if not separator or not key.strip():
      raise click.UsageError(f"{option} {pair}: give {expected}")
    try:
      values[key.strip()] = json.loads(value)
    except ValueError:
      values[key.strip()] = value
  return values


SAME_UNITS = {'sec': 's', 'secs': 's', 'second': 's', 'seconds': 's', 'msec': 'ms', 'msecs': 'ms', 'milliseconds': 'ms', 'us': 'µs', 'μs': 'µs'}


@functools.cache
def warn_about_unit(key: str, unit: str, declared: str) -> None:
  """Once per metric, however many runs have it"""
  click.secho(f"WARNING: {key} is in {unit} in the files, and in {declared} in the project's metrics file: its values will read as {declared}, without being converted.", fg='yellow', err=True)


def as_the_project_says(metrics: dict[str, Any], available_metrics: dict[str, Any] | None) -> dict[str, Any]:
  """
  The metrics read from files, with only the fields of their definitions that the project's metrics file doesn't have.
  What we send wins over the metrics file, for all the runs of the commit: a file's `latency` in seconds isn't the
  project's, in ms.
  """
  shown: dict[str, Any] = {}
  for key, value in metrics.items():
    declared = (available_metrics or {}).get(key)
    if isinstance(value, Metric) and isinstance(declared, dict):
      unit, declared_unit = (str(definition.get('suffix') or '').strip() for definition in (value.definition, declared))
      unit, declared_unit = SAME_UNITS.get(unit, unit), SAME_UNITS.get(declared_unit, declared_unit)
      # with a scale, the project says how to convert them
      if unit and declared_unit and unit != declared_unit and 'scale' not in declared:
        warn_about_unit(key, unit, declared_unit)
      value = Metric(float(value), **{field: v for field, v in value.definition.items() if field not in declared})
    shown[key] = value
  return shown


def default_input(paths: list[Path]) -> str:
  """
  The run's name when --input doesn't give it. In a CI job: the job's name, then the only path's name without its
  extension, so that two jobs that upload a junit.xml, and one job that uploads two files in turn, make different
  runs. Elsewhere: the only path's name.
  """
  job = os.environ.get('GITHUB_JOB') or os.environ.get('CI_JOB_NAME')
  name = (paths[0].resolve().stem or paths[0].resolve().name) if len(paths) == 1 else None
  if job:
    if os.environ.get('GITHUB_JOB'):
      # GitLab's job names include the matrix's values, GitHub's don't
      click.secho(f"NOTE: the run is named after the job, {job}: in a matrix, give each job's runs their own name, e.g. --input {job}-${{{{ matrix.os }}}}", dim=True, err=True)
    return f"{job}/{name}" if name else job
  if name:
    return name
  raise click.UsageError("Name the run with --input, e.g. --input unit-tests: with several paths, outside a CI job, qa can't name it for you. Or use --each for a run per path.")


@click.command(name='upload')
@click.argument('paths', nargs=-1, required=True)
@click.option('-i', '--input', 'input_name', help="The run's name: what it tested. Default: the path's name without its extension; in a CI job, the job's name first (unit-tests/junit), or alone with several paths.")
@click.option('--each', is_flag=True, help="One run per path, named after it, instead of one run with everything.")
@click.option('--each-row', is_flag=True, help="One run per row of the table given, a CSV or TSV file with a header: its number columns are the run's metrics.")
@click.option('--input-from', multiple=True, metavar='COLUMNS', help="With --each-row: the columns that name each run's input, like scene or Subset,Type (joined with /).")
@click.option('--config-from', multiple=True, metavar='COLUMNS', help="With --each-row: the columns that are each run's configuration, like lr,seed.")
@click.option('--metadata-from', multiple=True, metavar='COLUMNS', help="With --each-row: number columns that describe the input rather than measure it, like age. Text columns do by default.")
@click.option('--where', multiple=True, metavar='COLUMN=VALUE', help="With --each-row: keep the rows with this value. Repeat it for more columns, or for other values of a column.")
@click.option('--as', 'rename', metavar='NAME', help="Save the only file (or folder) given under this name in the run, e.g. --as junit.xml so that the test viewer opens it.")
@click.option('--batch', 'batch_name', help="A group name shown on the run's card, e.g. unit-tests, like `qa batch <batch>`. Not the web app's batch: that is `qa --label <label> upload`.")
@click.option('-m', '--metric', 'metric_pairs', multiple=True, metavar='NAME=VALUE', help="A metric of the run. Repeat it for more.")
@click.option('--metrics', 'metrics_file', type=click.Path(exists=True, dir_okay=False), help="A JSON file with metrics of the run, like {\"accuracy\": 0.93}, or the metrics.json of a `qa run`.")
@click.option('--metadata', 'metadata_pairs', multiple=True, metavar='NAME=VALUE', help="What describes the input, e.g. --metadata device=watch-6, to group runs in the web app. Repeat it for more. It doesn't identify the run: all the runs of the input show it.")
@click.option('--no-read', is_flag=True, help="Save the files as they are: don't read metrics from test reports and benchmark files, nor events from recordings.")
@click.option('--failed', is_flag=True, help="The run failed: what made these files couldn't finish.")
@click.option('--project', help="The project, like group/repo. Default: the qaboard.yaml's, or in CI the repository's.")
@click.option('--commit', help="The commit the files are about. Default: the git HEAD, or the CI's commit.")
@click.pass_context
def upload(ctx, paths, input_name, each, each_row, input_from, config_from, metadata_from, where, rename, batch_name, metric_pairs, metrics_file, metadata_pairs, no_read, failed, project, commit):
  """
  Save files as a run in QA-Board, without a run() function: test reports, benchmark files, profiles, any file.

  \b
      qa upload junit.xml
      qa --label nightly upload --input unit-tests junit.xml pytest.benchmarks.json coverage/
      qa upload --each 'build/test-results/*.xml'
      qa -c O3 upload --input codec cpu.folded -m throughput_mbps=812.5
      qa upload --each-row results.csv --input-from scene

  A file keeps its name in the run, a folder its name and content. The web app opens files with the viewer their
  name picks, next to the reference run's: junit.xml, *.trx, go-test.json, ctrf-report.json and *.tap are test reports, *.benchmarks.json benchmark
  files, *.folded flame graphs... Test reports and benchmark files also give the run its metrics. Allure's
  allure-results/ folder is saved with its results in one file too, allure-results.json, that the test viewer opens.
  Robots' recordings (.mcap, .bag, .db3) give the errors and warnings in their logs.
  promptfoo's results (`promptfoo eval -o results.json`) become a run per test, with its conversation.

  The run is identified like those of `qa run`: the project, the commit, the batch (`qa --label`), its input (--input)
  and configurations (`qa --configuration`). Uploading the same again replaces it.

  Files need a token: `qa auth login --server <url>` once on your machine (it also says which server), QABOARD_URL
  and QABOARD_TOKEN or the CI's ID token in CI. The server must accept files, else the project needs a storage shared
  with it (`storage` in qaboard.yaml). Outside a project, `qa upload` writes nothing in the current folder.
  `qa --dryrun upload` says what it would send, without a server.
  """
  from . import storage_quota
  from .active_run import plan_run, start_run, uploads_cache, RunArgumentError, RunRefused
  from .ui import fail
  from .credentials import default_server, which_server
  from .promptfoo import is_promptfoo, read_runs
  from .recordings import read_recordings
  # (not `from . import config`: the package has the project's configuration under that name)
  config = import_module('qaboard.config')
  # the options of the `qa` group (qa.py): --label, --configuration and --platform mean what they mean for `qa run`
  group = ctx.parent.params if ctx.parent is not None else {}
  if group.get('offline'):
    raise click.UsageError("`qa upload` sends the run to QA-Board: it can't be --offline. `qa --dryrun upload` says what it would send.")
  if each and (input_name or rename):
    raise click.UsageError("--each names each run after its path: it can't be used with --input or --as.")
  table_options = {'--input-from': input_from, '--config-from': config_from, '--metadata-from': metadata_from, '--where': where}
  if each_row and (each or rename or no_read or (input_name and input_from)):
    raise click.UsageError("--each-row makes a run of each row of a table: it can't be used with --each, --as or --no-read, nor --input with --input-from.")
  if not each_row and any(table_options.values()):
    raise click.UsageError(f"{next(name for name, value in table_options.items() if value)} is about the columns of a table: give --each-row too.")
  dryrun = bool(group.get('dryrun'))
  server, server_source = default_server()
  if server_source is None and not dryrun:
    message, hints = which_server(ci=config.is_ci)
    fail(message, hint=hints)
  if config.project is None and not project and not ci_project():
    raise click.UsageError("Which project? Give --project group/repo, or run `qa upload` in a project (a folder with a qaboard.yaml).")
  found = expand(paths)
  # shared runs are copied in the project's output/ folder before they are sent (or in the storage): not to upload again
  local_runs = ((config.project_dir or Path.cwd()) / 'output').resolve()
  metrics, file_says_failed = given_metrics(metric_pairs, metrics_file)
  metadata = named_values(metadata_pairs, '--metadata', 'metadata as name=value, like --metadata device=watch-6')
  # a JSON configuration is a mapping of parameters, like `qa -c '{"lr": 0.1}'`
  configurations = []
  for configuration in group.get('configurations') or ():
    try:
      parsed = json.loads(configuration)
    except ValueError:
      parsed = configuration
    configurations.append(parsed if isinstance(parsed, dict) else configuration)

  # what identifies the runs and where they go: the same for --dryrun's plan_run() and start_run()
  arguments: dict[str, Any] = dict(
    label=group.get('label'), batch=batch_name, project=project, commit=commit,
    platform=group.get('platform'), share=True,
    # a project that keeps its storage: from where it isn't mounted (a GitHub runner...), over HTTP
    _from_upload=True,
  )
  if each_row:
    name = input_name if input_name or input_from else default_input(found)
    return upload_rows(found, name, {**arguments, 'configs': configurations}, metrics, metadata, failed=failed, dryrun=dryrun, input_from=input_from, config_from=config_from, metadata_from=metadata_from, where=where)

  # everything is checked before anything is sent
  runs: list[RunToSend] = []
  # what we said of each run's recordings, for its log
  said: dict[str, list[str]] = {}
  # Allure's results in one file, and what we read from recordings, until the runs are sent
  combined = Path(ctx.with_resource(tempfile.TemporaryDirectory(prefix='qa-upload-')))
  for index, run_paths in enumerate([[path] for path in found] if each else [found]):
    # promptfoo's results: a run per test, unless they are to be saved as a file
    if len(run_paths) == 1 and not rename and not no_read and is_promptfoo(run_paths[0]):
      evals = read_runs(run_paths[0])
      click.secho(f"qaboard: {run_paths[0]} has promptfoo's results: {len(evals)} runs, one per test. --no-read saves it as a file of one run instead.", dim=True, err=True)
      for i, test in enumerate(evals):
        transcript = combined / str(index) / str(i) / 'transcript.json'
        transcript.parent.mkdir(parents=True)
        transcript.write_text(json.dumps(test.transcript, ensure_ascii=False), encoding='utf-8')
        name = f"{input_name}/{test.name}" if input_name else test.name
        runs.append(RunToSend(name, {'transcript.json': transcript}, {**as_the_project_says(test.metrics, config.available_metrics), **metrics}, [test.configuration] if test.configuration else [], test.metadata, test.error))
      continue
    files = with_allure_results(files_of(run_paths, rename, skipped=local_runs), combined / str(index))
    name, read = input_name or default_input(run_paths), {}
    if not no_read:
      files, read, said[name] = read_recordings(files, combined / str(index), ((config.config or {}).get('outputs') or {}).get('recordings'))
      read = as_the_project_says({**read_metrics(files), **read}, config.available_metrics)
    runs.append(RunToSend(name, files, {**read, **metrics}))
  if len({(run.name, json.dumps(run.configurations)) for run in runs}) != len(runs):
    raise click.UsageError("--each names each run after its path, without its extension: some of these paths would be the same run. Upload them one by one, with --input.")
  if dryrun:
    from .metrics import normalize
    # what start_run() would do: the project, the commit, the batch, where the files go
    try:
      plans = [plan_run(run.name, configs=[*configurations, *run.configurations], **arguments) for run in runs]
    except RunArgumentError as e:
      raise click.UsageError(e.cli)
    plan = plans[0]
    echo_destination(plan)
    if metadata:
      click.echo(f"input's metadata: {json.dumps(metadata)}")
    if not plan.uploads_files:
      click.echo("files: saved in the storage shared with the server")
    elif plan.server_source is None:
      message, hints = which_server(ci=config.is_ci)
      click.echo(f"files: sent to a QA-Board server. {message}")
      for hint in hints:
        click.echo(f"  {hint}")
    else:
      from .credentials import resolve_token
      try:
        token_source = resolve_token(plan.server)[1]
      except Exception:
        token_source = None
      click.echo(f"files: sent to {plan.server}")
      click.echo(f"token: {f'from {token_source}' if token_source else 'none: run `qa auth login`, or set QABOARD_TOKEN'}")
    for (name, files, run_metrics, own, _, _), run_plan in zip(runs, plans):
      click.echo(f"{name}{''.join(f' {json.dumps(c, ensure_ascii=False)}' for c in own)}: {len(files)} files, {sum(file.stat().st_size for file in files.values())} bytes, metrics: {json.dumps(normalize(run_metrics)[0])}")
      click.echo(f"  folder: {run_plan.output_dir}{' (its latest attempt: a new one goes next to it)' if run_plan.new_attempt else ''}")
      for file_name in files:
        click.echo(f"  {file_name}")
    return

  shown_trends = nearly_full = None
  for name, files, run_metrics, own, own_metadata, error in runs:
    try:
      run = start_run(name, configs=[*configurations, *own], **arguments, metadata={**own_metadata, **metadata}, capture_output=False)
    except RunArgumentError as e:
      # in the words of qa upload's options rather than start_run()'s arguments
      raise click.UsageError(e.cli)
    except RunRefused as e:
      remove_copy(e.output_dir, uploads_cache())
      refused_run(e)
    except (ValueError, TypeError) as e:
      fail(str(e))
    try:
      for file_name, file in files.items():
        run.log_artifact(file_name, file)
      if 'log.txt' not in files:
        # what the web app's Logs view shows: how the run was made
        log = [f"qa {' '.join(shlex.quote(arg) for arg in sys.argv[1:])}", *(f"{file_name}  ({file.stat().st_size} bytes)" for file_name, file in files.items()), *said.get(name, [])]
        run.log_artifact('log.txt', ('\n'.join(log) + '\n').encode())
      if run_metrics:
        run.log_metrics(run_metrics)
    except Exception as e:
      run.fail(e)
      fail(str(e))
    if failed or file_says_failed:
      run.fail("qa upload --failed: what made these files failed." if failed else f"{metrics_file} says is_failed: what made these files failed.")
    elif error:
      run.fail(error)
    else:
      run.finish()
      trends = trends_url(run, run_metrics)
      if trends and trends != shown_trends:
        shown_trends = trends
        # where the test reports and benchmarks of the branch's commits show, one after the other
        click.echo(f"qaboard: trends of the branch: {trends}", err=True)
    nearly_full = run.quota_to_say() or nearly_full
    if not run.sent:
      # the same would happen to the next runs
      storage_quota.warn(nearly_full)
      missing = "all the files of the run" if run.id is not None else "the run"
      fail(f"QA-Board doesn't have {missing} {name}: see above.")
    remove_copy(run.output_dir, uploads_cache())
  # once, as the last run left it
  storage_quota.warn(nearly_full)


def echo_destination(plan: Any) -> None:
  """--dryrun: which project, commit and batch the runs go to"""
  for note in plan.notes:
    click.echo(f"qaboard: {note}", err=True)
  label = plan.raw_batch
  if plan.batch != plan.raw_batch:
    label = f"{plan.raw_batch} (your own, \"{plan.batch}\": outside the CI)"
  if plan.batch_name:
    label += f", {plan.batch_name} on the runs' cards"
  is_commit = len(plan.commit) == 40 and all(c in '0123456789abcdef' for c in plan.commit)
  click.echo(f"project: {plan.project}")
  click.echo(f"commit: {plan.commit if is_commit else 'none (not in a git repository): give --commit <sha>'}")
  click.echo(f"batch: {label}")


def names_of(columns: list[str], shown: int = 8) -> str:
  return ', '.join(columns[:shown]) + (f" and {len(columns) - shown} more" if len(columns) > shown else '')


# How many rows are sent at the same time, like `qa batch` tells the server about its runs (api.NOTIFY_THREADS)
ROW_THREADS = 4
# --dryrun shows this many rows
SHOWN_ROWS = 5


def upload_rows(files: list[Path], name: str | None, arguments: dict[str, Any], metrics: dict[str, Any], metadata: dict[str, Any], *,
                failed: bool, dryrun: bool, input_from: tuple[str, ...], config_from: tuple[str, ...], metadata_from: tuple[str, ...], where: tuple[str, ...]) -> None:
  """
  `qa upload --each-row`: the rows of the tables as runs (qaboard/result_tables.py), each told to the server in one
  request, without files: tables have thousands of rows. Everything is checked before the first. `name`: the input,
  when no column gives it.
  """
  from concurrent.futures import ThreadPoolExecutor
  from .active_run import plan_run, save_ended_run, RunArgumentError, RunRefused
  from .result_tables import OWN_METRICS, TableError, check_different, column_names, keep_rows, read_table, rows_as_runs
  from .ui import fail
  rows, tables = [], []
  try:
    for file in files:
      if file.is_dir():
        raise TableError(f"{file} is a folder: --each-row reads CSV or TSV files")
      table = keep_rows(read_table(file), where)
      found, columns = rows_as_runs(table, input_from=column_names(input_from, table, '--input-from'), config_from=column_names(config_from, table, '--config-from'),
                                    metadata_from=column_names(metadata_from, table, '--metadata-from'))
      tables.append(table)
      rows.extend(found)
      if not columns.metrics:
        raise TableError(f"{file}: no column of numbers is left for the runs' metrics")
      click.echo(f"qaboard: {file}: {len(found)} rows. Metrics: {names_of(columns.metrics)}."
                 f"{f' The input is described by {names_of(columns.metadata)}.' if columns.metadata else ''}{f' Parameters: {names_of(columns.params)}.' if columns.params else ''}", err=True)
      for note in columns.notes:
        click.secho(f"NOTE: {note}", fg='yellow', err=True)
    check_different(rows, tables)
  except TableError as e:
    raise click.UsageError(str(e))

  # the plans of the same project and commit: read once
  setup, plans = None, []
  try:
    for row in rows:
      of_row: dict[str, Any] = {**arguments, 'configs': [*arguments['configs'], *([row.config] if row.config else [])]}
      plan = plan_run(row.input or name, **of_row, _setup=setup)
      setup = plan.setup
      plans.append(plan)
  except RunArgumentError as e:
    raise click.UsageError(e.cli)
  except (ValueError, TypeError) as e:
    fail(str(e))
  if dryrun:
    echo_destination(plans[0])
    for row, plan in list(zip(rows, plans))[:SHOWN_ROWS]:
      click.echo(f"{' '.join([plan.input, *(json.dumps(c) if isinstance(c, dict) else c for c in plan.configurations)])}: "
                 f"{json.dumps({k: float(v) if isinstance(v, float) else v for k, v in {**row.metrics, **metrics}.items()})}")
    if len(rows) > SHOWN_ROWS:
      click.echo(f"... and {len(rows) - SHOWN_ROWS} more runs")
    return

  def send(index: int) -> Any:
    row = rows[index]
    values = {**row.metrics, **metrics}
    # the run's own, when the table says them
    own = {key: values.pop(key) for key in OWN_METRICS if key in values}
    compute_time = own.get('compute_time')
    return save_ended_run(plans[index], values, params=row.params, metadata={**row.metadata, **metadata}, failed=failed or bool(own.get('is_failed')),
                          compute_time=float(compute_time) if compute_time is not None else None)
  try:
    # alone: what the server refuses (no token, no access...) is said once, and it creates the commit and the batch
    first = send(0)
    if first.refusal is not None:
      refused_run(RunRefused(first.refusal, first.server or '', first.output_dir))
    if not first.sent:
      fail("QA-Board didn't take the first row: see above. No row was saved.", hint="Run this qa upload again once the server answers.")
    sent, stop = 1, False
    lost: list[int] = []

    def send_unless_stopped(index: int) -> bool:
      return not stop and bool(send(index).sent)
    executor = ThreadPoolExecutor(max_workers=ROW_THREADS, thread_name_prefix='qa-upload-row')
    try:
      with click.progressbar(executor.map(send_unless_stopped, range(1, len(rows))), length=len(rows) - 1, label='Saving the rows', file=sys.stderr, hidden=len(rows) < 50) as answers:
        for index, answer in enumerate(answers, start=1):
          if answer:
            sent += 1
          else:
            stop = True
            lost.append(index)
    finally:
      executor.shutdown(wait=True, cancel_futures=True)
  except (ValueError, TypeError) as e:
    fail(str(e))
  if lost:
    fail(f"QA-Board has {sent} of the {len(rows)} rows, not {rows[lost[0]].where}{' nor others' if len(lost) > 1 else ''}: see above.",
         hint="Run this qa upload again once that is fixed: rows it already has are replaced.")
  from urllib.parse import quote, urlencode
  plan = plans[0]
  click.echo(f"qaboard: {sent} runs saved: {first.server}/{quote(plan.project)}/commit/{quote(plan.commit, safe='')}?{urlencode({'batch': plan.batch})}", err=True)


def remove_copy(run_dir: Path, cache: Path) -> None:
  """The server has the run: the copy qa upload made of its files outside a project isn't needed anymore"""
  try:
    run_dir, cache = run_dir.resolve(), cache.resolve()
    if not run_dir.is_relative_to(cache) or run_dir == cache:
      return
    shutil.rmtree(run_dir, ignore_errors=True)
    # and the folders left empty above it
    for parent in run_dir.parents:
      if parent == cache or not parent.is_relative_to(cache) or any(parent.iterdir()):
        break
      parent.rmdir()
  except OSError:
    pass


def refused_run(e: Any) -> NoReturn:
  """The server refused the run when it started: why, and what to do, once. Nothing was sent: the files are where they were."""
  from .http_client import TOKEN_REASONS
  from .ui import fail
  reason = e.error.reason
  if reason in TOKEN_REASONS:
    signed_out = reason in ('login_required', 'sign_in_required', 'ingest_token_required')
    fail(f"Not signed in to {e.server}: QA-Board needs a token to save files." if signed_out else f"{e.server} refused your token ({reason}).",
         hint=[f"qa auth login --server {e.server}, then run this qa upload again", "In CI: set QABOARD_TOKEN to a token with the ingest scope."])
  from .conventions import STORAGE_REFUSALS, storage_fix, storage_refusal
  if reason in STORAGE_REFUSALS:
    fail(f"QA-Board refused the run: {storage_refusal(reason, e.error.body.get('error')) or e.error}", hint=[fix for fix in (storage_fix(reason), "Then run this qa upload again.") if fix])
  fail(f"QA-Board refused the run: {e.error}", hint="Nothing was sent: run this qa upload again once that is fixed.")
