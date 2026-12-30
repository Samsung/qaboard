#!/usr/bin/env python
"""
Bit-accuracy test between 2 results folders.

We compare runs, not directories: from each run's context (input, configurations, platform, tuning parameters)
`CommitRuns` finds where a commit's run is saved. QA-Board knows where runs are, so we ask it first.
Otherwise (offline, unreachable, runs it doesn't know about) we follow the storage conventions (see conventions.py),
where `{user}` in the storage settings can be any user.
"""
import os
import glob
import sys
import json
import filecmp
import fnmatch
from dataclasses import dataclass, field, replace
from functools import lru_cache
from pathlib import Path
from collections.abc import Iterator

import click

from . import ui
from .completion import complete_batches

from .conventions import batch_folder_name, get_commit_dirs, output_dirs_for_input_part, run_dir_in_commit
from .run_files import FETCHED_MARKER
from .attempts import latest_dir
from .iterators import iter_inputs
from .matching import Area, area_of, area_rank, is_redrawn, run_distance
from .run import RunContext
from .same_content import EXPECTED_IMAGE_ATTRS, same_content
from .utils import PathType
from .manifests import file_info


def default_cmp(file_1, file_2):
    return filecmp.cmp(str(file_1), str(file_2), shallow=False)

cmp_func = default_cmp
# In some cases you want to implement your own file comparaison.
# It can be useful if e.g. you want to allow a file-format change, but still fail in case of semantic changes
# To do this, write some/file.py implemented a "cmp(file_1, file_2)" function.
# It should return True if the files are "the same", False otherwise
# To use this file, set as environment variable QA_BITACCURACY_CMP=/your/file.py
custom_cmp = os.environ.get("QA_BITACCURACY_CMP")
if custom_cmp:
  try:
    cmp_source = Path(custom_cmp).resolve()
    # https://docs.python.org/3/library/importlib.html#importing-a-source-file-directly
    import importlib.util
    spec = importlib.util.spec_from_file_location('custom-cmp', str(cmp_source))
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(cmp_source.parent))
    spec.loader.exec_module(module)
    cmp_func = module.cmp
  except Exception:
    import traceback
    exc_type, exc_value, exc_traceback = sys.exc_info()
    ui.error(f"Could not import the cmp function of QA_BITACCURACY_CMP={custom_cmp}: files are compared byte by byte.",
             details=''.join(traceback.format_exception(exc_type, exc_value, exc_traceback)))
    if not ui.verbose():
      ui.show_hint("Run with `qa --verbose` to see the traceback")


def is_same_content(filename, meta_1, meta_2) -> bool | None:
  """Whether the files are the same, None if the manifests can't tell: they have no hashes (see same_content.py)"""
  # RAWs don't all have metadata next to them, and it takes a site package to read it (manifests.py): we only warn
  if filename.endswith(('.hex', '.raw')):
    missing_attrs = [
      attr
      for attr in EXPECTED_IMAGE_ATTRS
      if (attr not in meta_1 or attr not in meta_2) and not (filename.endswith('.raw') and attr == 'md5_data')
    ]
    if missing_attrs:
      ui.warning(f"The manifest is missing image attributes of {filename}: {', '.join(missing_attrs)}")
  return same_content(filename, meta_1, meta_2)


def with_hashes(meta, path: Path, config=None):
  """
  What the manifest says about a file. Without its hash, what it would say if we saved it now, when the file is here:
  e.g. runs that were killed have no hashes.
  """
  if meta.get('md5') or meta.get('md5_data') or not path.is_file():
    return meta
  try:
    return file_info(path, config=config)
  except OSError:
    return meta


def is_ignored(rel_path: str, ignore) -> bool:
  """Whether the path of a file in a run's output directory starts with one of the bit_accuracy.ignore patterns."""
  return any(fnmatch.fnmatch(rel_path, f"{i}*") for i in ignore)


def cmpfiles(dir_1=Path(), dir_2=Path(), patterns=None, ignore=None, cmp=default_cmp):
  """Bit-accuracy test between two directories. We usually use cmpmanifest only...
  Almost like https://docs.python.org/3/library/filecmp.html
  """
  if not cmp:
    cmp = default_cmp

  if not patterns:
    patterns = ['*']
  if not ignore:
    ignore = []

  mismatch = set()  # not the same
  match = set()     # the same
  only_in_1 = set() # exists in dir_1 but not in dir_2
  only_in_2 = set() # exists in dir_2 but not in dir_1
  errors = set()    # or errors accessing

  for pattern in patterns:
    files_1 = list(dir_1.rglob(pattern))
    files_2 = list(dir_2.rglob(pattern))

    for file_2 in files_2:
      if not file_2.is_file(): continue
      rel_path = file_2.relative_to(dir_2)
      if is_ignored(rel_path.as_posix(), ignore): continue
      if not (dir_1 / rel_path).is_file():
        only_in_2.add(rel_path)

    for file_1 in files_1:
      if not file_1.is_file(): continue
      rel_path = file_1.relative_to(dir_1)
      if is_ignored(rel_path.as_posix(), ignore): continue

      file_2 = dir_2 / rel_path
      if file_2.is_file():
        try:
          is_same = cmp(file_1, file_2)
          if not is_same:
            mismatch.add(rel_path)
          else:
            match.add(rel_path)
        except:
          errors.add(rel_path)
      else:
        only_in_1.add(rel_path)

  return {
    "mismatch": mismatch,
    "match": match,
    "only_in_1": only_in_1,
    "only_in_2": only_in_2,
    "errors": errors,
  }



def cmpmanifests(manifest_path_1, manifest_path_2, patterns=None, ignore=None, config=None):
  """Bit-accuracy test between two manifests.
  Their format is {filepath: {md5, st_size}}. The files listed without a hash are read, if they are next to the manifests."""
  def parse_json(path):
    with path.open() as f:
      data = f.read()
      try:
        return json.loads(data)
      except Exception as e:
        ui.echo(data, dim=True)
        raise Exception(f"{e} Could not parse as JSON: {path}")
  manifest_1 = parse_json(manifest_path_1)
  manifest_2 = parse_json(manifest_path_2)

  if not patterns:
    patterns = ['*']
  if not ignore:
    ignore = []

  mismatch = set()  # not the same
  match = set()     # the same
  only_in_1 = set() # exists in dir_1 but not in dir_1
  only_in_2 = set() # exists in dir_2 but not in dir_2
  errors = set()    # or errors accessing
  unknown = set()   # no hash to compare, and the files aren't here

  for pattern in patterns:
    pattern = f'*{pattern}'
    for file_2_str in manifest_2:
      if not fnmatch.fnmatch(file_2_str, pattern):
        continue
      if is_ignored(file_2_str, ignore):
        continue
      if file_2_str not in manifest_1:
        only_in_2.add(Path(file_2_str))

    for file_1_str, meta_1 in manifest_1.items():
      if not fnmatch.fnmatch(file_1_str, pattern):
        continue
      file_1 = Path(file_1_str)
      if is_ignored(file_1_str, ignore):
        continue
      if file_1_str in manifest_2:
        if file_1 in match or file_1 in mismatch or file_1 in unknown:
          continue # another pattern matched it
        is_same = is_same_content(
          file_1_str,
          with_hashes(meta_1, manifest_path_1.parent / file_1, config),
          with_hashes(manifest_2[file_1_str], manifest_path_2.parent / file_1, config),
        )
        if is_same is None:
          unknown.add(file_1)
        elif not is_same:
          mismatch.add(file_1)
        else:
          match.add(file_1)
      else:
        only_in_1.add(file_1)

  return {
    "mismatch": mismatch,
    "match": match,
    "only_in_1": only_in_1,
    "only_in_2": only_in_2,
    "errors": errors,
    "unknown": unknown,
  }



# Replaces {user} in the storage settings when we look for the runs of any user
USER_WILDCARD = '\0user\0'

def glob_user(path: Path) -> list[Path]:
  """The existing directories matching `path`, where USER_WILDCARD matches any name"""
  path_str = str(path)
  if USER_WILDCARD not in path_str:
    return [path] if path.is_dir() else []
  pattern = '*'.join(glob.escape(part) for part in path_str.split(USER_WILDCARD))
  return sorted(Path(p) for p in glob.glob(pattern) if Path(p).is_dir())


def commit_outputs_pattern(commit: str) -> Path | None:
  """Where a commit's runs are in the storage, with USER_WILDCARD for the {user} of the storage settings"""
  from .config import storage_roots, config, project, project_root, subproject, repo_root
  if project is None or project_root is None: # no qaboard.yaml
    return None
  outputs_root, _, _ = storage_roots(config, project, subproject, user_name=USER_WILDCARD)
  return outputs_root / project_root / get_commit_dirs(commit, repo_root) / subproject

def commit_outputs_dirs(commit: str) -> list[Path]:
  """Where a commit's runs are in the storage. With a {user} in the storage settings, there is one per user"""
  pattern = commit_outputs_pattern(commit)
  return glob_user(pattern) if pattern else []


# process-wide: reset for tests by qaboard/_testing.py reset_process_state()
@lru_cache
def runs_known_by_qaboard(commit: str, batch_label: str) -> tuple[dict, ...] | None:
  """The runs of a commit's batch according to QA-Board. None if it can't tell (unreachable, unknown commit or batch...)"""
  from .api import batch_info, ResultsUnreadable
  try:
    info = batch_info(reference=commit, batch=batch_label, metrics=["none-required"], ignore_errors=True)
  except ResultsUnreadable as e:
    ui.warning(f"QA-Board refused to tell where the runs of {commit[:8]} are ({e.response.status_code}): qa looks for them in the storage.")
    return None
  except Exception: # e.g. it doesn't know the batch, or can't be reached
    info = {}
  if 'outputs' not in info:
    ui.echo(f"Could not get the runs of {commit[:8]} ({batch_label}) from QA-Board: qa looks for them in the storage.", dim=True)
    return None
  return tuple(o for o in info['outputs'].values() if not o.get('deleted'))


# How we pick the reference run: the one with the same configurations, platform and tuning parameters,
# or the closest one on the same input, like the web app does
REFERENCE_MATCHES = ('exact', 'closest')

def run_settings(run) -> dict:
  """What identifies a run on an input, from a RunContext, a run from QA-Board or a run.json"""
  get = (lambda k: getattr(run, k)) if isinstance(run, RunContext) else run.get
  return {
    'platform': get('platform'),
    'configurations': get('configurations') or [],
    # forwarded arguments (qa run -i input --some-arg) are not part of a run's directory
    'extra_parameters': {k: v for k, v in (get('extra_parameters') or {}).items() if k != 'forwarded_args'},
  }

def area_of_run(run) -> Area | None:
  """The region of its input a run is about, from a RunContext, a run from QA-Board or a run.json (that doesn't say which annotation)"""
  if isinstance(run, RunContext):
    return area_of({'extra_parameters': run.extra_parameters, 'data': {'annotations': [run.annotation] if run.annotation else None}})
  return area_of(run)

def on_closest_area(run_context: RunContext, runs: list, area_of_item) -> list:
  """The runs that `run_context` can be compared with: about the same annotation, else the same box (matching.area_rank)"""
  area = area_of_run(run_context)
  ranks = [area_rank(area, area_of_item(run)) for run in runs]
  best = min((rank for rank in ranks if rank is not None), default=None)
  return [run for run, rank in zip(runs, ranks) if rank == best and best is not None]

def is_same_run(settings: dict, other: dict) -> bool:
  return json.dumps(settings, sort_keys=True) == json.dumps(other, sort_keys=True)

def matching_run(run_context: RunContext, runs, match='exact') -> dict | None:
  """The run from QA-Board with the same input, and the same configurations, platform and tuning parameters
  or with match='closest' the closest ones"""
  settings = run_settings(run_context)
  same_input = [r for r in runs if Path(r['test_input_path']).as_posix() == run_context.rel_input_path.as_posix()]
  if match == 'closest':
    same_input = on_closest_area(run_context, same_input, area_of_run)
  # The same path in two databases is two inputs: another database's is for those that moved, like in the web app
  own_database = [r for r in same_input if Path(r['test_input_database']) == Path(run_context.database)]
  same_input = own_database or same_input
  if match == 'closest':
    area = area_of_run(run_context)
    return min(same_input, key=lambda r: (*run_distance(settings, run_settings(r)), is_redrawn(area, area_of_run(r))), default=None)
  return next((r for r in same_input if is_same_run(settings, run_settings(r))), None)


@dataclass
class CommitRuns:
  """Where the runs of a commit's batch are"""
  commit: str
  batch_label: str
  # Whether to ask QA-Board where runs are
  ask_qaboard: bool = True
  # Where the runs are saved if not in the storage (local runs), or where we look first (our own runs)
  local_dir: Path | None = None
  in_storage: bool = True
  match: str = 'exact'
  _storage_dirs: list[Path] | None = field(default=None, repr=False)

  def run_dir(self, run_context: RunContext) -> Path:
    """Where `qa run` saves the run, relative to the commit's outputs"""
    from .config import config
    return run_dir_in_commit(self.batch_label, run_context.platform, run_context.configurations, run_context.extra_parameters, run_context.rel_input_path, run_context.database, config)

  def storage_dirs(self) -> list[Path]:
    if self._storage_dirs is None:
      self._storage_dirs = commit_outputs_dirs(self.commit) if self.in_storage else []
    return self._storage_dirs

  def find(self, run_context: RunContext) -> list[Path]:
    """The output directories of the run (more than one if users' storage folders each have one)"""
    return [output_dir for output_dir, _ in self.find_runs(run_context)]

  def find_runs(self, run_context: RunContext) -> list[tuple[Path, dict]]:
    """The output directories of the run, with the settings of the run found (see run_settings)"""
    if self.ask_qaboard:
      runs = runs_known_by_qaboard(self.commit, self.batch_label)
      if runs is not None:
        run = matching_run(run_context, runs, self.match)
        if run:
          from .api import url_to_dir
          output_dir = url_to_dir(run['output_dir_url'])
          if not output_dir.is_dir():
            # its files are on the server, e.g. it sent them over HTTP: we compare its manifests
            output_dir = fetched_manifests(run) or output_dir
          return [(output_dir, run_settings(run))]
    run_dir = self.run_dir(run_context)
    found = [self.local_dir / run_dir] if self.local_dir is not None and (self.local_dir / run_dir).is_dir() else []
    if not found:
      found = [d / run_dir for d in self.storage_dirs() if (d / run_dir).is_dir()]
    # runs that were done again are in their latest attempt's directory
    found = [latest_dir(output_dir) for output_dir in found]
    if not found and self.match == 'closest':
      return self.closest_saved_runs(run_context)
    return [(output_dir, run_settings(run_context)) for output_dir in found]

  def saved_runs_on_input(self, root: Path, run_context: RunContext) -> list[tuple[Path, dict]]:
    """The runs saved under `root` on the input, whatever their configurations, platform and tuning parameters"""
    from .config import config
    # the platform, configurations and tuning parameters are hashed in the folder between the label's and the input's
    input_dir = output_dirs_for_input_part(run_context.rel_input_path, Path(run_context.database), config)
    pattern = Path(glob.escape(str(root / batch_folder_name(self.batch_label)))) / '*' / glob.escape(str(input_dir))
    runs = []
    for first_dir in sorted(glob.glob(str(pattern))):
      # runs that were done again are in their latest attempt's directory
      output_dir = latest_dir(Path(first_dir))
      try:
        run_info = json.loads((output_dir / 'run.json').read_text())
      except (OSError, ValueError):
        continue
      # inputs whose folder have the same name, e.g. a.jpg and a.png
      if Path(run_info.get('input_path', '')).as_posix() == run_context.rel_input_path.as_posix():
        runs.append((output_dir, run_settings(run_info)))
    return runs

  def closest_saved_runs(self, run_context: RunContext) -> list[tuple[Path, dict]]:
    """The saved runs on the input that are the closest to the run (more than one if users' storage folders each have one)"""
    runs = self.saved_runs_on_input(self.local_dir, run_context) if self.local_dir is not None else []
    if not runs:
      runs = [run for d in self.storage_dirs() for run in self.saved_runs_on_input(d, run_context)]
    runs = on_closest_area(run_context, runs, lambda run: area_of_run(run[1]))
    if not runs:
      return []
    settings = run_settings(run_context)
    distances = [run_distance(settings, run_settings_) for _, run_settings_ in runs]
    return [run for run, distance in zip(runs, distances) if distance == min(distances)]

  def looked_at(self, run_context: RunContext) -> list[Path]:
    """Where we looked for the run, for error messages"""
    if self.match == 'closest': # any run on the input
      from .config import config
      input_dir = output_dirs_for_input_part(run_context.rel_input_path, Path(run_context.database), config)
      run_dir = batch_folder_name(self.batch_label) / '*' / input_dir
    else:
      run_dir = self.run_dir(run_context)
    roots = [self.local_dir] if self.local_dir is not None else []
    if self.in_storage:
      storage_dirs = self.storage_dirs()
      if not storage_dirs: # where it would be
        pattern = commit_outputs_pattern(self.commit)
        storage_dirs = [Path(str(pattern).replace(USER_WILDCARD, '{user}'))] if pattern else []
      roots.extend(d for d in storage_dirs if d not in roots)
    return [root / run_dir for root in roots]


def current_runs(ctx) -> CommitRuns:
  """Where the current commit's runs are, see `qa batch`"""
  from .config import is_ci, commit_id, local_commit_placeholder, outputs_commit, subproject, uploads_files
  # runs that are not shared are not in QA-Board; those that send their files to it are here too, in output/
  shared = bool(is_ci or ctx.obj['share']) and not uploads_files
  return CommitRuns(
    commit=commit_id or local_commit_placeholder,
    batch_label=ctx.obj['batch_label'],
    ask_qaboard=shared and not (ctx.obj['offline'] or ctx.obj['dryrun']),
    local_dir=outputs_commit if shared else subproject.resolve(),
    in_storage=shared,
  )


def batch_runs(ctx, batches, batches_files) -> Iterator[RunContext]:
  """The runs of `qa batch`"""
  from .config import config
  for run_context in iter_inputs(batches, batches_files, ctx.obj['database'], ctx.obj['configurations'], ctx.obj['platform'], {}, config, ctx.obj['inputs_settings'],
                                 fail_if_unknown=True): # else a typo compares nothing, and passes
    run_context.extra_parameters = ctx.obj['extra_parameters']
    yield run_context


def saved_runs(ctx, current: CommitRuns) -> list[RunContext]:
  """The runs saved in the current commit's outputs, for its label"""
  assert current.local_dir is not None
  label_dir = current.local_dir / batch_folder_name(current.batch_label)
  run_contexts = []
  for manifest in sorted(label_dir.rglob('manifest.outputs.json')):
    run_path = manifest.parent / "run.json"
    if not run_path.exists():
      ui.fail(f"Corrupted output directory: no run.json in {run_path.parent}", hint="Run it again with `qa batch`, or remove the directory")
    run_info = json.loads(run_path.read_text())
    database = Path(run_info.get('database', '.'))
    run_context = RunContext(
      type=run_info.get('input_type', 'default'),
      input_path=database / run_info['input_path'],
      database=database,
      platform=run_info.get('platform', ctx.obj['platform']),
      configurations=run_info.get('configurations') or [],
      extra_parameters=run_info.get('extra_parameters') or {},
      output_dir=manifest.parent,
    )
    # The default label's folder has the other labels' folders
    if 'database' in run_info and manifest.parent != current.local_dir / current.run_dir(run_context):
      continue
    run_contexts.append(run_context)
  return run_contexts


def describe(run_context: RunContext) -> str:
  description = str(run_context.rel_input_path)
  if run_context.configurations:
    description = f"{description}  {json.dumps(run_context.configurations)}"
  return description

def describe_differences(settings: dict, reference: dict) -> str:
  """How the reference run's settings differ, e.g. 'platform: hw, configurations: ["base", "fast"]'"""
  names = {'platform': 'platform', 'configurations': 'configurations', 'extra_parameters': 'tuning'}
  return ', '.join(
    f"{name}: {reference[key] if key == 'platform' else json.dumps(reference[key])}"
    for key, name in names.items()
    if json.dumps(settings[key], sort_keys=True) != json.dumps(reference[key], sort_keys=True)
  )


def fetched_manifests(run: dict) -> Path | None:
  """
  Runs whose files we don't see, without a storage shared with the server: we fetch their manifests (hashes of their
  files) over HTTP, once per run and attempt, and compare them. Not their files. qaboard/run_files.py
  """
  from .api import qaboard_url
  from .run_files import fetched_manifests as fetch
  return fetch(run, qaboard_url)


def is_bit_accurate(dir_new, dir_ref, run_context: RunContext, strict=False, manifest_name='manifest.outputs.json', reference_fix="Run the reference again."):
    """Compares the results of a run versus a reference. `reference_fix`: what to do when the reference's list of files is empty"""
    from .config import config
    run_identifier = describe(run_context)

    patterns = config.get("bit_accuracy", {}).get("patterns", [])
    if not (isinstance(patterns, list) or isinstance(patterns, tuple)):
      patterns = [patterns]
    if not patterns:
      patterns = ['*']

    ignore = config.get("bit_accuracy", {}).get("ignore", [])
    if not (isinstance(ignore, list) or isinstance(ignore, tuple)):
      ignore = [ignore]
    ignore = list(ignore) # we add to it, not to the configuration
    ignore.append('manifest.inputs.json') # compared when setting manifest_name
    ignore.append('manifest.outputs.json') # listed when a run's files are listed again, it's what we compare
    ignore.append('run.json')             # qa-board data, not relevant
    ignore.append('log.txt')              # contains timestamps
    ignore.append('log.lsf.txt')          # contains timestamps
    ignore.append('log.attempt')          # the logs of the run's earlier attempts: log.attempt1.txt...
    ignore.append('metrics.json')         # contains measured run time
    ignore.append('metrics_definitions.json') # how to show metrics, not outputs
    ignore.append('latest_attempt.txt')   # which attempt of the run is the latest (qaboard/attempts.py)
    ignore.append('system.series.json')   # what the run used of its machine (qaboard/system_metrics.py)
    ignore.append('.system.series.json.') # the same, while it's replaced
    ignore.append('.nfs000*')             # NFS temporary files

    missing_runs = False
    if not dir_ref.exists():
      ui.error(f"No reference for {run_identifier}\nnothing at {dir_ref}")
      missing_runs = True
    if not dir_new.exists():
      ui.error(f"Missing run for {run_identifier}\nnothing at {dir_new}")
      missing_runs = True
    if missing_runs:
      return False

    if (dir_ref / FETCHED_MARKER).exists() and (custom_cmp or not (dir_new / manifest_name).exists() or not (dir_ref / manifest_name).exists()):
      if manifest_name != 'manifest.outputs.json' and not (dir_ref / manifest_name).exists():
        return True  # the reference didn't save its inputs' manifest: nothing to compare
      reason = "QA_BITACCURACY_CMP compares files" if custom_cmp else f"both runs need their {manifest_name}"
      ui.error(f"{run_identifier}: the reference's files are on the QA-Board server, qa compares only manifests, and {reason}.")
      return False
    from_manifests = (dir_new / manifest_name).exists() and (dir_ref / manifest_name).exists() and not custom_cmp
    if from_manifests:
      comparison = cmpmanifests(
        manifest_path_1 = dir_new / manifest_name,
        manifest_path_2 = dir_ref / manifest_name,
        patterns=patterns,
        ignore=ignore,
        config=config,
      )
    elif manifest_name == "manifest.outputs.json":
      comparison = cmpfiles(
        dir_1=dir_new,
        dir_2=dir_ref,
        patterns=patterns,
        ignore=ignore,
        cmp=cmp_func,
      )
    else:
      ui.error(f"{run_identifier}: no {manifest_name} in both runs")
      return False
    run_identifier = f"{run_identifier}  @{manifest_name}"

    bit_accurate = True
    # The reference's list of files is empty (it was interrupted, or its files went) and this run made some: nothing says
    # they are the same. backend/backend/compare.py compare_manifests does the same
    if from_manifests and manifest_name == 'manifest.outputs.json' and comparison['only_in_1'] and not json.loads((dir_ref / manifest_name).read_text()):
      ui.error(f"{run_identifier}: the reference's {manifest_name} lists no file, can't compare the {len(comparison['only_in_1'])} file(s) of this run\nin {dir_ref}\n{reference_fix}")
      return False
    if strict:
      if comparison['only_in_1']:
        ui.error(f"{run_identifier}: {len(comparison['only_in_1'])} file(s) are not in the reference run\nin {dir_new}")
        for p in comparison['only_in_1']:
          ui.echo(f'  - {p}', fg='red', dim=True)
        bit_accurate = False
      if comparison['only_in_2']:
        ui.error(f"{run_identifier}: {len(comparison['only_in_2'])} file(s) of the reference run are missing\nin {dir_new}")
        for p in comparison['only_in_2']:
          ui.echo(f'  + {p}', fg='red', dim=True)
        bit_accurate = False

    unknown = comparison.get('unknown') or set()
    nothing_was_compared = not (len(comparison['match']) + len(comparison['mismatch']) + len(comparison['errors']) + len(unknown))
    if nothing_was_compared and bit_accurate:
      ui.warning(f"{run_identifier}: 0 files compared")

    if comparison['errors']:
      bit_accurate = False
      ui.error(f"{run_identifier}: could not read those files\nin {dir_new}")
      for p in comparison['errors']:
        ui.echo(f"  ! {p}", fg='red')

    if unknown:
      bit_accurate = False
      ui.error(f"{run_identifier}: can't compare {len(unknown)} file(s), their {manifest_name} has no hash for them\nin {dir_new}\nor {dir_ref}")
      for p in sorted(unknown):
        ui.echo(f'  ? {p}', fg='red', dim=True)

    if comparison['mismatch']:
      bit_accurate = False
      ui.error(f"{run_identifier}: Mismatch for {len(comparison['mismatch'])} file(s)\nin {dir_new}")
      for p in comparison['mismatch']:
        ui.echo(f'  {ui.symbol(False)} {p}', fg='red', dim=True)

    if bit_accurate and not nothing_was_compared:
      ui.echo(f"{ui.symbol(True)}  {run_identifier}", fg='green')
    return bit_accurate


def find_current_run(current: CommitRuns, run_context: RunContext) -> list[Path]:
  """The output directories of one of our runs, with an error message if there are none"""
  new_dirs = current.find(run_context)
  if not new_dirs:
    ui.error('\n'.join([f"Missing run for {describe(run_context)}", *(f"nothing at {d}" for d in current.looked_at(run_context))]))
  return new_dirs



@click.command()
@click.pass_context
@click.option('--batch', '-b', 'batches', required=True, multiple=True, shell_complete=complete_batches, help="Only check bit-accuracy for this batch of inputs+configs+database.")
@click.option('--batches-file', 'batches_files', type=PathType(), multiple=True, help="YAML file listing batches of inputs+config+database selected from the database.")
@click.option('--strict', is_flag=True, help="By default only files existing in current/ref runs are checked. This files ensure we fail if some files exist in one run and not the other.")
def check_bit_accuracy_manifest(ctx, batches, batches_files, strict):
    """
    Check that the runs of this commit match the manifests saved next to their inputs, file by file.
    """
    # Some projects run costly metadata logic only at the batch level
    # to skip runs. They rely on this to identify metadata calls at the run-level
    # behaviour needs to match for bit-accuracy checks
    os.environ['QA_BATCH']= 'true'

    current = current_runs(ctx)
    ui.echo(f'Current directory  : {current.local_dir}', fg='cyan', bold=True)
    all_bit_accurate = True
    nb_compared = 0
    missing_runs = 0
    run_context = None
    for run_context in batch_runs(ctx, batches, batches_files):
      reference_dir = run_context.database / run_context.rel_input_path
      inputs_manifest_exists =  (reference_dir / "manifest.inputs.json").exists()
      outputs_manifest_exists = (reference_dir / "manifest.outputs.json").exists()
      if not inputs_manifest_exists:
        ui.warning(f"No input manifest for {reference_dir}")
      if not outputs_manifest_exists:
        ui.warning(f"No output manifest for {reference_dir}")
        if not inputs_manifest_exists: continue
      nb_compared += 1
      if run_context.input_path.is_file():
        # otherwise the manifest is at input_path.parent/manifest.json in the database and input_path.stem/manifest.json in the results
        ui.fail(f"check-bit-accuracy-manifest works only for inputs that are folders, not {run_context.input_path}", hint="Use `qa check-bit-accuracy`")

      new_dirs = find_current_run(current, run_context)
      if not new_dirs:
        missing_runs += 1
      for new_dir in new_dirs:
        if inputs_manifest_exists:
          all_bit_accurate = is_bit_accurate(new_dir, reference_dir, run_context, strict=strict, manifest_name='manifest.inputs.json') and all_bit_accurate
        if outputs_manifest_exists:
          all_bit_accurate = is_bit_accurate(new_dir, reference_dir, run_context, strict=strict,
                                             reference_fix="Save it again: qa batch <batch> --save-manifests-in-database") and all_bit_accurate

    if missing_runs:
      ui.fail(f"{missing_runs} runs are missing!")
    if not all_bit_accurate:
      ui.echo()
      if run_context and not run_context.database.is_absolute():
        hint = "If the changes are expected, update and commit all manifests"
      else:
        hint = "If the changes are expected, update all manifests with `qa batch --save-manifests --batch '*'`"
      ui.fail("The results are not bit-accurate versus the manifests, which list the expected inputs and outputs of each test.", hint=hint)

    if not nb_compared:
      ui.echo()
      ui.warning("Nothing was compared: no manifest for the runs of these batches.")



# Which commit of the reference branch we compare with
COMPARE_WITH = ('merge-base', 'latest')


def find_reference_commits(reference: str, compare_with: str, commit_id: str, commit_branch: str, is_ci: bool) -> list[str]:
  """
  The commits `qa check-bit-accuracy` compares with. For a branch, by default, the merge base: where our commit left it.
  The branch's latest commit has changes that aren't ours, more of them every day, and its CI may still be running.
  """
  from .git import find_reference, git_parents, merge_base
  from .git_hosts import merge_base_of_host

  def parents() -> list[str]:
    # It will work until we try to rebase merge requests.
    # We really should use Gitlab' API (or our database) to ask about previous pipelines on the branch
    commits = git_parents(commit_id)
    if not commits:
      ui.warning(f"git doesn't know the parents of {commit_id[:8]}: nothing is compared.", hint="In a CI, fetch more of the history: fetch-depth: 0 in GitHub Actions, GIT_DEPTH: 0 in GitLab CI")
    return commits

  if is_ci and commit_branch == reference:
    ui.echo(f'We are on branch {reference}', fg='cyan', bold=True)
    ui.echo(f"Comparing bit-accuracy against this commit's ({commit_id[:8]}) parents.", fg='cyan', bold=True)
    return parents()

  found = find_reference(reference)
  if found.branch and compare_with == 'merge-base':
    base = merge_base(commit_id, found) or merge_base_of_host(commit_id, found.commit, found.branch)
    if base == commit_id and is_ci:
      # its own CI's results would always be the same
      ui.echo(f"{commit_id[:8]} is already in {reference}: comparing bit-accuracy versus its parents.", fg='cyan', bold=True)
      return parents()
    if base:
      ui.echo(f"Comparing bit-accuracy versus {base[:8]}, the commit of {reference} we started from (--compare-with latest: its latest commit)", fg='cyan', bold=True)
      return [base]
    ui.warning(f"qa can't tell where {commit_id[:8]} left {reference}: it compares with its latest commit, which can have others' changes.",
               hint="This clone doesn't have enough history. Fetch it all (fetch-depth: 0 in GitHub Actions, GIT_DEPTH: 0 in GitLab CI), or give qa a token for your git host")
  ui.echo(f"Comparing bit-accuracy versus {f'the latest commit of {reference}' if found.branch else reference}", fg='cyan', bold=True)
  return [found.commit]


@click.command()
@click.pass_context
@click.option(
    "--reference",
    default=None,
    help="Branch, tag or commit used as reference. Default: project.reference_branch in qaboard.yaml, else the repository's default branch, else main."
)
@click.option('--compare-with', type=click.Choice(COMPARE_WITH), default=None, help="When the reference is a branch: the commit of it you started from (merge-base), or its latest commit. Default: bit_accuracy.compare_with in qaboard.yaml, else merge-base.")
@click.option('--batch', '-b', 'batches', multiple=True, shell_complete=complete_batches, help="Only check bit-accuracy for those batches of inputs+configs+database.")
@click.option('--batches-file', 'batches_files', type=PathType(), multiple=True, help="YAML file listing batches of inputs+config+database selected from the database.")
@click.option('--strict', is_flag=True, help="By default only files existing in current/ref runs are checked. This files ensure we fail if some files exist in one run and not the other.")
@click.option('--reference-label', default = None, help="Compare against another label on the same batch")
@click.option('--reference-platform', help="Compare against a difference platform.")
@click.option('--reference-match', type=click.Choice(REFERENCE_MATCHES), default='exact', show_default=True, help="Compare with the reference's run with the same configurations, platform and tuning parameters, or with the closest one on the same input, like the web app.")
def check_bit_accuracy(ctx, reference, compare_with, batches, batches_files, strict, reference_label, reference_platform, reference_match):
    """
    Check that the runs of this commit have the same files as the reference's, bit for bit.
    """
    from .config import config, project, is_in_git_repo, commit_branch, commit_id, is_ci, reference_branch
    from .git_hosts import lastest_successful_ci_commit
    reference = reference or reference_branch()
    compare_with = compare_with or (config.get('bit_accuracy') or {}).get('compare_with') or COMPARE_WITH[0]
    if compare_with not in COMPARE_WITH:
      ui.fail(f"bit_accuracy.compare_with is {compare_with!r} in qaboard.yaml.", hint=f"Use one of: {', '.join(COMPARE_WITH)}")
    from .api import qaboard_url

    # Some projects run costly metadata logic only at the batch level
    # to skip runs. They rely on this to identify metadata calls at the run-level
    # behaviour needs to match for bit-accuracy checks
    os.environ['QA_BATCH']= 'true'

    if not is_in_git_repo:
      ui.fail("Not in a git repository (maybe in an artifacts folder): `qa check-bit-accuracy` needs one, to find the reference's commit.")

    reference_commits = find_reference_commits(reference, compare_with, commit_id, commit_branch, is_ci)
    ui.echo(f"{commit_id[:8]} versus {reference_commits}.", fg='cyan')

    current = current_runs(ctx)
    ui.echo(f'Current directory  : {current.local_dir}', fg='cyan', bold=True)
    if batches:
      run_contexts = list(batch_runs(ctx, batches, batches_files))
    else: # backward-compat for DVS, can likely be removed at the next refactoring
      run_contexts = saved_runs(ctx, current)
    if not run_contexts:
      ui.warning("There are no runs to compare.", hint="Choose the runs with --batch")
    runs_dirs = [(run_context, find_current_run(current, run_context)) for run_context in run_contexts]
    all_bit_accurate = all(new_dirs for _, new_dirs in runs_dirs)
    without_results = set()

    # The reference's runs are from its CI, where the label is not prefixed by the user like with `qa --share`
    reference_label = reference_label if reference_label else ctx.obj['raw_batch_label']
    for reference_commit in reference_commits:
      # if the reference commit is pending or failed, we wait or maybe pick a parent
      reference_commit = lastest_successful_ci_commit(reference_commit) # TODO: don't do this if passed a commit hash
      references = CommitRuns(reference_commit, reference_label, ask_qaboard=not ctx.obj['offline'], match=reference_match)
      ui.echo(f"Reference: {reference_commit[:8]} ({reference_label})", fg='cyan', bold=True)
      for run_context, new_dirs in runs_dirs:
        reference_run = replace(run_context, platform=reference_platform) if reference_platform else run_context
        reference_runs = references.find_runs(reference_run)
        reference_dirs = [reference_dir for reference_dir, _ in reference_runs]
        for _, reference_settings in reference_runs[:1]:
          differences = describe_differences(run_settings(reference_run), reference_settings)
          if differences:
            ui.echo(ui.style(f"≈  {describe(run_context)}", fg='yellow') + ui.style(f"  versus the closest run, with {differences}", fg='yellow', dim=True))
        if not reference_dirs:
          ui.error('\n'.join([f"No reference for {describe(run_context)}", *(f"nothing at {d}" for d in references.looked_at(reference_run))]))
          all_bit_accurate = False
          without_results.add(reference_commit[:8])
        for new_dir in new_dirs:
          for reference_dir in reference_dirs:
            all_bit_accurate = is_bit_accurate(new_dir, reference_dir, run_context, strict=strict) and all_bit_accurate
            all_bit_accurate = is_bit_accurate(new_dir, reference_dir, run_context, strict=strict, manifest_name='manifest.inputs.json') and all_bit_accurate
    if not all_bit_accurate:
      hints = []
      if without_results:
        hints.append(f"Runs are missing in {', '.join(sorted(without_results))}. If its CI didn't run them, compare with another commit: --compare-with latest, or --reference <commit>")
      if is_ci:
        for reference_commit in reference_commits:
          url = f"{qaboard_url}/{project.as_posix()}/commit/{commit_id}?reference={reference_commit}&selected_views=bit_accuracy"
          if batches:
            url = f"{url}&batch={batches[0]}"
          hints.append(f"To investigate, go to {url}")
      ui.echo()
      ui.fail(f"The results are not bit-accurate to {', '.join(reference_commits)}.", hint=hints)
