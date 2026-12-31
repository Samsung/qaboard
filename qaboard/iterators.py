"""
Iterators over inputs, parameters...
"""
import os
import re
import sys
import json
import numbers
import fnmatch
import traceback
from copy import deepcopy
from pathlib import Path
from itertools import chain, product
from dataclasses import dataclass, replace
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, cast
from collections.abc import Callable, Iterator, Sequence

import click

from . import bucket_inputs
from .conventions import NUMERIC_TEXT, pretty_hash, get_settings, location_from_spec
from .entrypoint import input_metadata, entrypoint_module
from .compat import cased_path
from .run import RunContext, INPUT_REGION
from .run_annotations import annotation_of, asked_by, with_annotations
from .matching import MAX_TIME, knows_region
from . import pipelines
from .yaml_files import safe_load


# Keys of batch files that are settings for their batches, not batches
BATCH_FILE_SETTINGS = ('database', 'aliases', 'groups', 'configs', 'configurations', 'platform', 'matrix')

# The inputs we looked for without finding them, for callers that explain why a batch has no tests (the server)
_missing_inputs: ContextVar[list[dict[str, Any]] | None] = ContextVar('missing_inputs', default=None)

@contextmanager
def recording_missing_inputs():
  """While iterating over inputs, collects the inputs that were not found: [{"input", "database", "globs"?}]."""
  missing: list[dict[str, Any]] = []
  token = _missing_inputs.set(missing)
  try:
    yield missing
  finally:
    _missing_inputs.reset(token)

def _record_missing_input(path, database, globs=None):
  missing = _missing_inputs.get()
  if missing is not None:
    missing.append({"input": str(path) if path else "*", "database": str(database), **({"globs": [str(g) for g in globs]} if globs else {})})


# What was said of inputs not found, [(message, hint)], while we try a name that isn't a batch as the path of an input:
# iter_inputs() says first that it's not a batch. None: said at once.
_no_inputs_messages: ContextVar[list[tuple[str, str | None]] | None] = ContextVar('no_inputs_messages', default=None)

def _no_inputs_found(message: str, hint: str | None = None):
  """
  Warns that no inputs were found, or exits with QA_BATCH_FAIL_IF_EMPTY.
  The server reads `No inputs found matching "..." under ...` in the logs: missing_inputs_from_logs in backend/api/tuning.py.
  """
  messages = _no_inputs_messages.get()
  if messages is not None:
    messages.append((message, hint))
    return
  from .ui import fail, warning
  if 'QA_BATCH_FAIL_IF_EMPTY' in os.environ:
    fail(message, hint=hint)
  warning(message, hint=hint)


# How batches resolve their `collections: [name@2]`: (ref, project) -> qaboard.collections.Collection.
# By default qaboard.collections.get, that asks the QA-Board server. The server, which lists batches itself
# (backend/api/tuning.py), can resolve them without a request to itself: `with resolving_collections_with(resolve): ...`
_collection_resolver: ContextVar[Callable[[str, str | None], Any] | None] = ContextVar('collection_resolver', default=None)

@contextmanager
def resolving_collections_with(resolver: Callable[[str, str | None], Any]):
  """While iterating over inputs, `resolver(ref, project)` gives the collections of batches, instead of qaboard.collections.get"""
  token = _collection_resolver.set(resolver)
  try:
    yield
  finally:
    _collection_resolver.reset(token)


@dataclass(frozen=True)
class CollectionEntry:
  """
  A collection of inputs saved in QA-Board that a batch runs on, from its `collections`:
      collections:
        - night/hard-cases@2
        - name: hdr/regression
          configurations: [{gain: 2}]
  """
  ref: str
  index: int | None = None # its position in the batch's collections, to say where it is when it's wrong

  def __str__(self):
    return f"collection {self.ref}"


# What a mapping in a batch's `collections` accepts besides `name`, like inputs' settings, and runner options (`lsf: {...}`).
# Not `database`, `glob(s)` or `use_parent_folder`: a collection knows its inputs and their databases.
COLLECTION_SETTINGS = ('configurations', 'configuration', 'configs', 'platform', 'type')

def _runner_names() -> list[str]:
  try:
    from .runners import runners
    return list(runners)
  except ImportError: # e.g. on the server, without a runner's dependencies
    return ['local', 'lsf', 'celery', 'dask', 'kubernetes']


def parse_collections(batch: str | None, value) -> list[tuple['CollectionEntry', dict | None]]:
  """
  The collections of a batch, from its `collections` key, with their settings:
      collections: night/hard-cases@2
      collections: [night/hard-cases@2, {name: hdr/regression, configurations: [{gain: 2}], lsf: {memory: 16000}}]
  Raises a BatchError saying what's wrong.
  """
  example = 'write `collections: [night/hard-cases@2]`, or a mapping per collection: `- name: night/hard-cases@2` with its settings (configurations, platform, type, runner options like lsf)'
  if isinstance(value, str):
    value = [value]
  if value is None or value == []:
    raise BatchError(f'The batch "{batch}" has an empty `collections`: {example}. Or remove it.', batch, key='collections')
  if not isinstance(value, list):
    raise BatchError(f'The batch "{batch}" has `collections: {value}`: {example}.', batch, key='collections')
  allowed = [*COLLECTION_SETTINGS, *_runner_names()]
  parsed = []
  for index, item in enumerate(value):
    if isinstance(item, str):
      ref, settings = item, None
    elif isinstance(item, dict):
      if 'name' not in item:
        unknown = [k for k in item if k not in allowed]
        hint = f' Did you mean `- name: {unknown[0]}`?' if len(item) == 1 and len(unknown) == 1 and isinstance(item[unknown[0]], (dict, type(None))) else ''
        raise BatchError(f'The batch "{batch}" has a collection without a `name`: {item}. Write `- name: night/hard-cases@2`, then its settings.{hint}', batch, index, key='collections')
      ref = item['name']
      unknown = [str(k) for k in item if k != 'name' and k not in allowed]
      if unknown:
        why = ' (a collection knows the database of each of its inputs)' if 'database' in unknown else ''
        raise BatchError(f'The batch "{batch}" has unknown settings for the collection "{ref}": {", ".join(unknown)}{why}. '
                         f'A collection accepts: name, {", ".join(COLLECTION_SETTINGS)}, and runner options ({", ".join(_runner_names())}).', batch, index, key='collections')
      settings = {k: v for k, v in item.items() if k != 'name'} or None
    else:
      raise BatchError(f'The batch "{batch}" has a collection that is not a name nor a mapping: {item}. {example[0].upper()}{example[1:]}.', batch, index, key='collections')
    if not isinstance(ref, str) or not ref.strip():
      raise BatchError(f'The batch "{batch}" has a collection without a name: {example}.', batch, index, key='collections')
    parsed.append((CollectionEntry(ref.strip(), index), settings))
  return parsed


class BatchError(click.ClickException, ValueError):
  """
  A batch definition we can't use. `qa batch` prints "Error: <message>", the server shows the message.
  `input_index` is the position of the faulty input in the batch's inputs, to find its line.
  """
  def __init__(self, message, batch=None, input_index=None, key='inputs'):
    super().__init__(message)
    self.batch = batch
    self.input_index = input_index
    self.key = key # where input_index is: 'inputs', 'collections', or another key of the batch

  def located(self, batches_file):
    """The same error, starting with the file (and line) where the batch is defined."""
    if not batches_file:
      return self
    line = _input_line(batches_file, self.batch, self.input_index, self.key) if self.input_index is not None or self.key != 'inputs' else None
    return BatchError(f"{batches_file}{f':{line}' if line else ''}: {self.message}", self.batch, self.input_index, self.key)


def _yaml_get(node, key):
  """The node for `key` in a YAML mapping node (the last one, like PyYAML), or None."""
  import yaml
  found = None
  if isinstance(node, yaml.MappingNode):
    for k, v in node.value:
      if isinstance(k, yaml.ScalarNode) and k.value == key:
        found = v
  return found


def _input_line(batches_file, batch, index, key='inputs') -> int | None:
  """The line of a batch's input (or collection, with key='collections') in a batches file, if we can find it."""
  import yaml
  try:
    with open(batches_file, encoding='utf-8') as f:
      root = yaml.compose(f, Loader=yaml.SafeLoader)
    definition = _yaml_get(root, batch)
    inputs = (_yaml_get(definition, 'inputs') or _yaml_get(definition, 'tests')) if key == 'inputs' else _yaml_get(definition, key)
    if index is None or not isinstance(inputs, yaml.SequenceNode):
      return inputs.start_mark.line + 1
    return inputs.value[index].start_mark.line + 1
  except Exception:
    return None


def _input_error(batch, inputs, index) -> BatchError:
  """Explains what is wrong with the input at `index`, that is not a path, a list, or a mapping."""
  value = inputs[index]
  previous = next((i for i in reversed(inputs[:index]) if isinstance(i, str)), None)
  after = f', after "{previous}"' if previous is not None else ' (the first one)' if index == 0 else ''
  if value is None:
    message = f'The batch "{batch}" has an empty input{after}: a "-" with nothing after it. Remove the "-", or write the input after it.'
  else:
    kind = {"int": "a number", "float": "a number", "bool": "true or false", "date": "a date", "datetime": "a date"}.get(type(value).__name__, f"a {type(value).__name__}")
    message = f'The batch "{batch}" has an input that YAML reads as {kind}, not a path: {value}{after}. Write it in quotes.'
  return BatchError(message, batch, index)


def flatten(lst: str | list | tuple) -> Iterator[str | list | tuple]:
  if isinstance(lst, tuple) or isinstance(lst, list):
    yield from chain.from_iterable(flatten(x) for x in lst)
  else: # type==str
    yield(lst)


def resolve_aliases(names : str | list[str] | tuple[str, ...], aliases: dict[str, list[str]], depth=10) -> Iterator[str | list[str] | tuple[str, ...]]:
  # TODO: Expose an API that -> Iterator[str], after all the recursive calls.
  if names is None:
    return []
  if not depth:
    # aliases that refer to each other: we stop there
    yield from ([names] if isinstance(names, str) else names)
    return
  if isinstance(names, tuple) or isinstance(names, list):
    yield from chain.from_iterable(resolve_aliases(n, aliases, depth-1) for n in names)
  else: # type==str
    if names in aliases:
      yield from resolve_aliases(aliases[names], aliases, depth-1)
    else:
      yield names



def _as_number(value) -> Any:
  """The number that comparisons (">=800") read in a metadata's value: a number, or text that is one ("800", from a CSV). None: not a number, like true and false"""
  if isinstance(value, numbers.Real) and not isinstance(value, bool):
    return value
  # ASCII: PostgreSQL's numbers and spaces, for the server's SQL (input_collections.match_sql)
  if isinstance(value, str) and re.search(NUMERIC_TEXT, value, re.ASCII):
    return float(value)
  return None


def match(value, value_filter) -> bool:
  # print('match:', value, 'vs', value_filter)
  if isinstance(value_filter, list):
    return any([match(value, e) for e in value_filter])
  elif isinstance(value_filter, str):
    number_spec = re.match(r'(==?|<=?|>=?)(.*)', value_filter)
    if number_spec:
      value = _as_number(value)
      if value is None:
        return False
      operator, number = number_spec.groups()
      try:
        number = float(number)
      except ValueError:
        raise BatchError(f'The filter "{value_filter}" compares with something that isn\'t a number. Write e.g. ">=800", or a pattern that doesn\'t start with =, < or >.') from None
      value_filter = number
      if operator in ['=', '==']: return value == value_filter
      if operator == '>=': return float(value) >= value_filter
      if operator == '<=': return float(value) <= value_filter
      if operator == '>': return float(value) > value_filter
      if operator == '<': return float(value) < value_filter
      return False
    else:
      # numbers and booleans by their text, as JSON writes them (the server's SQL does the same: input_collections.match_sql)
      value = '' if value is None else str(value).lower() if isinstance(value, bool) else value if isinstance(value, str) else json.dumps(value)
      # fnmatch, not fnmatchcase: on Windows it also makes / and \ the same, for input_path and rel_input_path
      return fnmatch.fnmatch(value.casefold(), value_filter.casefold())
  elif isinstance(value_filter, dict):
    if value_filter and not value: return False
    return all([match(value.get(k,""), value_filter[k]) for k,v in value_filter.items()])
  else: # bool, number...
    return value == value_filter


def filter_metadata(contexts: list[RunContext], qatools_config) -> Iterator[dict]:
  """
  The entrypoint's metadata() of each input, for the batch's only/exclude filters. Inputs of a bucket this machine
  downloads (bucket_inputs.is_downloaded) are downloaded first, since metadata() may read them: the batch then downloads
  every input it lists, on this machine (a cache on a shared disk saves its runs the download). A few are downloaded at
  a time, but metadata() is called for one input after the other, in order: it's the project's code.
  """
  if any(bucket_inputs.is_downloaded(database) for database in {c.database for c in contexts}) and hasattr(entrypoint_module(qatools_config), 'metadata'):
    fetched = bucket_inputs.fetch_each((c.database, c.input_path) for c in contexts)
    for context, (said, error) in zip(contexts, fetched, strict=True):
      for message in said:
        click.echo(message, err=True)
      if error is not None:
        from .ui import warning
        warning(f"{context.input_path} wasn't downloaded for metadata(): {error}")
      yield input_metadata(context, qatools_config)
  else:
    for context in contexts:
      yield input_metadata(context, qatools_config)


def iter_inputs_at_path(path, database, globs, use_parent_folder, qatools_config, only=None, exclude=None, run_context=None):
  """run_context: what metadata(context) gets for each input, besides input_path/database (e.g. the batch's configurations)"""
  if run_context is None:
    run_context = RunContext(type="default", input_path=Path(), database=database, platform="", configurations=[])
  # a database in a bucket this machine downloads inputs from: nothing is here before runs fetch their input, the
  # server lists what the globs match (qaboard/bucket_inputs.py). None for folders, mounted buckets included
  try:
    listed = bucket_inputs.listing(database, str(path) if path and path != "*" else '')
  except bucket_inputs.BucketInputsError as e:
    raise BatchError(str(e))
  glob_database = listed.glob if listed is not None else database.glob
  rglob_under = (lambda folder, pattern: listed.rglob(folder, pattern)) if listed is not None else (lambda folder, pattern: folder.rglob(pattern))
  if path and Path(path) == Path('.'):
    # the database itself: glob() refuses "."
    input_paths = [database]
  elif path and path != "*":
    # sorted: glob lists in filesystem order, which differs between machines, and so would the runs of a batch
    input_paths = sorted(glob_database(str(path))) # to support wildcards
  else:
    # we want to match everything, including inputs starting at the level of the database
    # that could be identified by nested naming conventions like "tv/tv_*"
    input_paths = [*sorted(glob_database("*")), database]
  if not input_paths:
    _record_missing_input(path, database)
    in_artifacts = 'QABOARD_TUNING' in os.environ and not database.is_absolute()
    _no_inputs_found(f'No inputs found matching "{path or "*"}" under {database}',
                     hint="Your inputs are in the project: declare them as artifacts, and run `qa save-artifacts`." if in_artifacts else None)
    return

  if not globs:
    yield from ((i, database) for i in input_paths)
    return

  maybe_parent = lambda path: path.parent if use_parent_folder else path
  seen_inputs: dict[Path, None] = {} # once each, in order
  for glob in globs:
    for input_path in input_paths:
      input_path = cased_path(input_path)
      inputs = set([maybe_parent(f) for f in rglob_under(input_path, glob)])
      inputs = [cased_path(i) for i in inputs] # fix case issues on Windows
      if fnmatch.fnmatch(input_path, f'*/{glob}') or str(input_path).endswith(glob):
        inputs.append(cased_path(input_path))
      # the same order on every machine (rglob lists in filesystem order, sets in hash order)
      inputs = sorted(inputs)


      # This provides backward compatibility with flows were a tool based on regexes was used.
      if "QA_BATCH_FILTER_INPUT_REGEX" in os.environ:
        regex = os.environ["QA_BATCH_FILTER_INPUT_REGEX"]
        regex = regex.lstrip("^") # not sure it is always what we want but helps with the legacy workflow
        inputs = [i for i in inputs if re.search(regex, i.as_posix())]

      # ideally only those the filters keep would count as seen,
      # but some projects rely on metadata() to limit the amount of tests they run based on the git diff
      # for those, we don't want to QA_BATCH_FAIL_IF_EMPTY check to fail
      seen_inputs.update(dict.fromkeys(inputs))

  # QA_BATCH_ALWAYS_GET_METADATA: call metadata() for every input, even without only/exclude filters,
  # for projects whose metadata() has useful side effects (semi-undocumented).
  if only or exclude or 'QA_BATCH_ALWAYS_GET_METADATA' in os.environ:
    metadatas = filter_metadata([replace(run_context, input_path=i, database=database) for i in seen_inputs], qatools_config)
    for i, metadata in zip(seen_inputs, metadatas, strict=True):
      if only and not match(metadata, only): continue
      if exclude and match(metadata, exclude): continue
      # delete metadata that start with _
      metadata_keys = list(metadata.keys())
      for k in metadata_keys:
        if k.startswith('_') or k == "input_path" or k == "rel_input_path":
          del metadata[k]
      yield i, database
  else:
    yield from ((i, database) for i in seen_inputs)

  if not seen_inputs:
    _record_missing_input(path, database, globs)
    _no_inputs_found(f'No inputs found matching "{path}" {globs} under "{database}".', hint="Check the inputs' globs (inputs.globs in qaboard.yaml).")


def _collection_project(qatools_config) -> str | None:
  """The project collections are resolved from: the (sub)project of the qaboard.yaml, e.g. group/repo/subproject"""
  # once loaded (qaboard/config.py), project.name is the full id of the subproject
  name = (qatools_config.get('project') or {}).get('name') if isinstance(qatools_config, dict) else None
  if name:
    return Path(name).as_posix()
  from .input_collections import current_project
  return current_project()


def resolve_collection(entry: CollectionEntry, batch: str | None, qatools_config, cache: dict | None = None):
  """
  A collection of a batch, as qaboard.collections.Collection. Raises a BatchError when we can't get it.
  `cache`: {(project, ref): Collection}, so that every run of a `qa batch` uses the same version, asked once.
  """
  from .input_collections import CollectionError, get, resolver_from_file, RESOLVED_COLLECTIONS_ENV
  project = _collection_project(qatools_config)
  key = (project, entry.ref)
  if cache is not None and key in cache:
    return cache[key]
  # the server that started us resolved them (backend/api/tuning.py), else we ask it
  # batches filter with the entrypoint's metadata(), not the server's: no need to send it
  ask_server = lambda ref, project=None: get(ref, project, metadata=False)
  resolver = _collection_resolver.get() or (resolver_from_file(os.environ[RESOLVED_COLLECTIONS_ENV]) if os.environ.get(RESOLVED_COLLECTIONS_ENV) else ask_server)
  try:
    collection = resolver(entry.ref, project)
  except CollectionError as e:
    _record_missing_input(str(entry), '')
    raise BatchError(f'The batch "{batch}" uses the collection "{entry.ref}": {e.message}', batch, entry.index, key='collections') from None
  if cache is not None:
    cache[key] = collection
  return collection


def iter_collection(entry: CollectionEntry, run_context: RunContext, qatools_config, only=None, exclude=None, cache=None, debug=False) -> Iterator[RunContext]:
  """The runs of a collection's inputs, filtered like other inputs by only/exclude, with the collection's ref and version."""
  collection = resolve_collection(entry, run_context.batch, qatools_config, cache)
  if debug:
    owner = f"{collection.project}:" if collection.project and collection.project != _collection_project(qatools_config) else ""
    click.secho(f"{entry} => {owner}{collection.name}@{collection.version} ({len(collection.inputs)} input{'s' if len(collection.inputs) != 1 else ''})", bold=True, fg='cyan', err=True)
  contexts = []
  for input_ in collection.inputs:
    database = bucket_inputs.location(input_.database) or Path(input_.database)
    if database.is_absolute(): # like _iter_inputs
      database = database.resolve()
    input_path = database / input_.path
    # inputs this machine downloads from a bucket aren't here yet: `qa run` fetches them, and says when one is gone
    if not bucket_inputs.is_downloaded(database) and not input_path.exists():
      _record_missing_input(input_.path, database)
      if 'QA_BATCH_FAIL_IF_EMPTY' in os.environ:
        click.secho(f'ERROR: The input "{input_.path}" of the collection "{entry.ref}" (version {collection.version}) was not found under {database}', fg='red', err=True)
        sys.exit(1)
      click.secho(f'WARNING: The input "{input_.path}" of the collection "{entry.ref}" (version {collection.version}) was not found under {database}', fg='yellow', err=True)
      continue
    if input_.region is not None and not knows_region(input_.region):
      kind = f' (of type {input_.region.get("type")})' if isinstance(input_.region, dict) else ''
      raise BatchError(f'The collection "{entry.ref}" has a region this version of qa can\'t read on {input_.path}{kind}: '
                       'its run would be about something else. Upgrade it: pip install -U qaboard.', run_context.batch, key='collections')
    context = replace(run_context, input_path=input_path, database=database, collection=entry.ref, collection_version=collection.version, collection_id=collection.id)
    if region := region_of(input_.region):
      # a member about a region of its input (a crop): the run's (RunContext.annotation), another run than the input's
      context = replace(context, extra_parameters={**context.extra_parameters, INPUT_REGION: region}, annotation=annotation_of(input_.region, input_.annotation))
    contexts.append(context)
  if only or exclude or 'QA_BATCH_ALWAYS_GET_METADATA' in os.environ:
    for context, metadata in zip(contexts, filter_metadata(contexts, qatools_config), strict=True):
      if only and not match(metadata, only): continue
      if exclude and match(metadata, exclude): continue
      yield context
  else:
    yield from contexts
  if not collection.inputs:
    click.secho(f'WARNING: The collection "{entry.ref}" (version {collection.version}) has no inputs.', fg='yellow', err=True)
  elif not contexts and 'QA_BATCH_FAIL_IF_EMPTY' in os.environ:
    raise ValueError(f'No inputs of the collection "{entry.ref}" were found.')


def pixels(value) -> int | float:
  """A coordinate, written like the server does (clean_pixels in backend/inputs/collections.py): to 1/100th of a pixel, 12 and not 12.0"""
  if isinstance(value, (bool, str)):
    raise TypeError("a coordinate is a number")
  number = round(float(value), 2)
  return int(number) if number % 1 == 0 else number


def _box(region: dict) -> dict:
  box = {key: pixels(region[key]) for key in ('x', 'y', 'w', 'h')}
  if not (box['x'] >= 0 and box['y'] >= 0 and box['w'] > 0 and box['h'] > 0):  # nor NaN
    raise ValueError("a box is in the picture, and isn't empty")
  return box


def region_of(region) -> dict | None:
  """
  The region of a collection's member as runs get it, None for a whole input: {type: 'bbox', x, y, w, h} (the input's pixels), or
  {type: 'interval', start, end} in seconds, with x, y, w, h when it has a box. Without a `type`, `start` or `end` make it an interval
  """
  if not isinstance(region, dict):
    return None
  # the type is part of the run's parameters, so of its identity, like the numbers: always written the same way
  kind = region.get('type') or ('interval' if region.get('start') is not None or region.get('end') is not None else 'bbox')
  try:
    if kind != 'interval':
      return {'type': kind, **_box(region)}
    if any(isinstance(region[k], (bool, str)) for k in ('start', 'end')):
      return None
    start, end = (round(float(region[k]), 6) for k in ('start', 'end'))
    if not (0 <= start < end <= MAX_TIME):
      return None
    has_box = any(region.get(k) is not None for k in ('x', 'y', 'w', 'h'))
    return {'type': kind, 'start': start, 'end': end, **(_box(region) if has_box else {})}
  except (KeyError, TypeError, ValueError, OverflowError):
    return None


def annotation_in(run: dict[str, Any]) -> dict[str, Any] | None:
  """The annotation a run of a runs file is about, as QA-Board kept it (payloads.RUN_DATA_FIELDS): the one the run's region names, else the first with this region"""
  parameter = (run.get('extra_parameters') or {}).get(INPUT_REGION)
  region = region_of(parameter)
  if region is None or not isinstance(parameter, dict):
    return None
  said = [a for a in run.get('annotations') or [] if isinstance(a, dict)] if isinstance(run.get('annotations'), list) else []
  found = next((a for a in said if a.get('id') is not None and a['id'] == parameter.get('annotation')), None) or next((a for a in said if region_of(a.get('region')) == region), None)
  return {'labels': [], **found} if found else None


def _only_filter(batch: dict):
  """The batch's `only` filter, or the JSON filter in QA_BATCH_ONLY for batches without one."""
  only = batch.get('only')
  if only is None and os.environ.get('QA_BATCH_ONLY'):
    only = json.loads(os.environ['QA_BATCH_ONLY'])
    if not isinstance(only, dict): raise ValueError(f'QA_BATCH_ONLY must be a JSON object, got {only!r}')
    return only
  return only


def _iter_inputs(path, database, inputs_settings, qatools_config, only=None, exclude=None, run_context=None):
  if path and Path(path).is_absolute():
    database_str, *path_parts =  Path(path).resolve().parts
    path = Path(*path_parts)
    database = Path(database_str)
  if database.is_absolute(): # normalization to avoid common issues where users ask for "//some/path" instead of "/some/path"
    database = database.resolve()
  entrypoint_module_ = entrypoint_module(qatools_config)
  if hasattr(entrypoint_module_, 'iter_inputs'):
    try:
      iter_inputs = entrypoint_module_.iter_inputs(path, database, only, exclude, inputs_settings)
      # we filter twice just in case
      iter_inputs_filtered = (i for i in iter_inputs if (not only or match(i["metadata"], only)) and (not exclude or not match(i["metadata"], exclude)))
      yield from ( (i["input_path"], i["database"]) for i in iter_inputs_filtered)
      # we really could send a batch update to /our/ database here with all the metadata?
    except Exception:
      exc_type, exc_value, exc_traceback = sys.exc_info()
      from .ui import error
      error(f'The `iter_inputs` function in your entrypoint raised an exception: {exc_value!r}')
      click.secho(''.join(traceback.format_exception(exc_type, exc_value, exc_traceback)), fg='red', err=True)
    return

  globs = inputs_settings.get('globs', inputs_settings.get('glob'))
  if not globs:
    pass
  elif not isinstance(globs, tuple) and not isinstance(globs, list):
    globs = [globs]
  use_parent_folder = inputs_settings.get('use_parent_folder', False)
  yield from iter_inputs_at_path(path, database, globs, use_parent_folder, qatools_config, only=only, exclude=exclude, run_context=run_context)



def iter_inputs(
  batches: list[str],
  batches_files: list[os.PathLike],
  default_database: Path,
  default_configurations: list,
  default_platform: str,
  default_job_configuration,
  qatools_config,
  default_inputs_settings=None,
  cli_runner_overrides=None,
  debug=os.environ.get('QA_DEBUG_ITER_INPUTS', False),
  fail_if_unknown=False,
):
  """
  Returns an iterator over the (input_path, configurations, runner-configuration) from the selected batches
  fail_if_unknown: exit, before any run, if a name is neither a batch nor the path of inputs (`qa batch`, `qa check-bit-accuracy`). Else we warn:
  the server lists batches with this function, and explains itself what is missing.
  # TODO: allow changing the entrypoint per-batch
  """
  available_batches: dict = {}
  batches_sources: dict[str, os.PathLike] = {} # where each batch is defined
  for batches_file in batches_files:
    try:
      from .config import project, subproject
      batches_file_path = location_from_spec(batches_file, {"project": project, "subproject": subproject})
      with open(batches_file_path, encoding='utf-8') as f:
        new_batches = safe_load(f)
      if new_batches is None:
        from .ui import warning
        warning(f"No batches in {batches_file}: it's empty.")
        continue
      if not isinstance(new_batches, dict):
        from .ui import warning
        warning(f"{batches_file} must be a mapping of batches (batch name: settings), not a {type(new_batches).__name__}: it is ignored.")
        continue
      if not new_batches:
        continue
    except Exception as e:
      from yaml import YAMLError
      from .ui import fail, yaml_problem, verbose
      if isinstance(e, YAMLError) and not verbose():
        # often a command with ": " or " #" in it
        fail(f"{batches_file} is not valid YAML: {yaml_problem(e)}",
             hint='Fix the YAML syntax at that line. In a command, ": " and " #" are YAML syntax: put the command on the next line, after ">-",'
                  ' or quote it (https://samsung.github.io/qaboard/docs/pipelines#faq-yaml-colon). `qa doctor` checks the batches files.')
      if isinstance(e, OSError) and not verbose():
        fail(f"Can't read the batches file {batches_file}: {e.strerror or e}", hint="Check inputs.batches in qaboard.yaml, or --batches-file.")
      raise e
    # deep-merge the aliases
    old_aliases = available_batches.get('aliases', {})
    new_aliases: dict = new_batches.get('aliases', new_batches.get('groups', {})) or {}
    available_batches['aliases'] = {**old_aliases, **new_aliases}

    for new_batch in new_batches:
      if new_batch.startswith('.') or new_batch in BATCH_FILE_SETTINGS:
        continue
      is_batch = isinstance(new_batches[new_batch], dict) # vs e.g. aliases
      is_pipeline = is_batch and (new_batches[new_batch].get("type") == "pipeline" or "steps" in new_batches[new_batch])
      if is_batch and not is_pipeline:
        # Allow setting defaults for database/platform at the YAML level
        # But pipelines need their own special database, everything is hardcoded for them...
        for attr in ["platform", "database", "configurations", "configs"]:
          if attr in new_batches and attr not in new_batches[new_batch]:
              try:
                new_batches[new_batch][attr] = new_batches[attr]
              except Exception: # people often have things that are not batches, maybe aliases reused elsewhere...
                pass
      allow_duplicate_batches = qatools_config.get('inputs', {}).get('allow_duplicate_batches')
      batches_sources[new_batch] = batches_file_path
      if not allow_duplicate_batches or new_batch not in available_batches and new_batch not in available_batches['aliases']:
        available_batches[new_batch] = new_batches[new_batch]
      else: # we want to run both...
        if new_batch not in available_batches['aliases']:
          available_batches['aliases'][new_batch] = [f"{new_batch}_FIRST", f"{new_batch}@{batches_file}"]
          available_batches[f"{new_batch}_FIRST"] = available_batches[new_batch]
          available_batches[f"{new_batch}@{batches_file}"] = new_batches[new_batch]
          del available_batches[new_batch]
        else:
          available_batches['aliases'][new_batch].append(f"{new_batch}@{batches_file}")
          available_batches[f"{new_batch}@{batches_file}"] = new_batches[new_batch]
  if debug:
    click.secho(str(available_batches), dim=True, err=True)

  batch_aliases = available_batches.get('aliases', {})
  batches = list(resolve_aliases(batches, batch_aliases))  # ty: ignore[invalid-assignment]: names, once resolved
  if not batches:
    if 'QA_BATCH_FAIL_IF_EMPTY' in os.environ:
      from .ui import error
      error('No batch was chosen.')
      raise ValueError('No batch was chosen.')
    else:
      from .ui import warning
      warning('No batch was chosen.')

  if not default_inputs_settings:
    inputs_settings = get_settings(qatools_config.get('inputs', {}).get('types', {}).get('default', 'default'), qatools_config)
  else:
    inputs_settings = deepcopy(default_inputs_settings)

  # Apply runner settings from default input type configuration
  updated_job_configuration = deepcopy(default_job_configuration)
  input_type_runners = inputs_settings.get('runners', {})
  if input_type_runners:
    # Apply default runner if specified in input type
    if 'default' in input_type_runners:
      default_runner_for_type = input_type_runners['default']
      updated_job_configuration["type"] = default_runner_for_type
    
    # Apply specific runner configuration from input type, for the runner that will run
    current_runner = (cli_runner_overrides or {}).get('type', updated_job_configuration.get('type', 'local'))
    if current_runner in input_type_runners and isinstance(input_type_runners[current_runner], dict):
      updated_job_configuration = {**updated_job_configuration, **input_type_runners[current_runner]}

  run_context = RunContext(
    input_path=Path(),
    database=default_database,
    configurations=default_configurations,
    platform=default_platform,
    job_options=updated_job_configuration,
    type=inputs_settings['type']
  )

  # collections resolve once per `qa batch`: all its runs use the same version
  collections_cache: dict = {}

  def located(batch, make_iterator):
    """Errors in a batch's definition say where it is defined."""
    try:
      yield from make_iterator()
    except BatchError as e:
      raise e.located(batches_sources.get(batch)) from None

  def annotated(batch, contexts):
    definition = available_batches[batch]
    return with_annotations(asked_by(definition, batch) if isinstance(definition, dict) else None, contexts, qatools_config)

  def check_batch(batch):
    if available_batches[batch] is None:
      from .ui import warning
      warning(f"The batch '{batch}' is empty ('{batch}:' in {batches_sources.get(batch) or 'the batches file'}).", hint=f"To run on all inputs, use '{batch}: inputs:'.")

  matching = lambda name: [b for b in available_batches if b != 'aliases' and fnmatch.fnmatch(b, name)]
  # Names that aren't batches can be paths to inputs (step 3 below). We look for them first: a typo stops everything
  known_batches = [str(b) for b in [*available_batches, *batch_aliases] if b != 'aliases' and b not in BATCH_FILE_SETTINGS and not str(b).startswith('.')]
  inputs_at: dict[int, Iterator] = {}
  unknown: list[str] = []
  for index, name in enumerate(batches):
    if name in available_batches or matching(name) or name in unknown:
      continue
    messages: list[tuple[str, str | None]] = []
    inputs_iter = _iter_inputs(name, run_context.database, inputs_settings, qatools_config)
    token = _no_inputs_messages.set(messages)
    try:
      first = next(inputs_iter, None)
    finally:
      _no_inputs_messages.reset(token)
    if first is not None:
      inputs_at[index] = chain([first], inputs_iter)
      for message, hint in messages: # the project's iter_inputs() looked in several places
        _no_inputs_found(message, hint)
      continue
    unknown.append(name)
    message, hint = explain_not_a_batch(name, known_batches, batches_files)
    tried, tried_hint = messages[0] if messages else (f'No inputs found matching "{name}" by your entrypoint\'s `iter_inputs` under {run_context.database}', None)
    from .ui import error, warning
    say = error if fail_if_unknown or 'QA_BATCH_FAIL_IF_EMPTY' in os.environ else warning
    say(f"{message}\nTried as the path of an input instead: {tried[0].lower()}{tried[1:]}", hint=[hint, tried_hint])
  if unknown and (fail_if_unknown or 'QA_BATCH_FAIL_IF_EMPTY' in os.environ):
    sys.exit(1)

  for index, batch in enumerate(batches):
    if debug: click.secho(f'batch: {batch}', dim=True, err=True)

    # 1. Batches can directly match specifications from YAML files
    if batch in available_batches:
      check_batch(batch)
      batch_run_context = deepcopy(run_context)
      batch_run_context.batch = batch
      yield from located(batch, lambda: annotated(batch, iter_batch(parse_batch(batch, available_batches[batch]), batch_run_context, qatools_config, inputs_settings, debug, cli_runner_overrides, collections_cache)))
      continue
    
    # 2. Batches can be specified using wildcards
    matching_batches = matching(batch)
    if matching_batches:
      for b in matching_batches:
        batch_run_context = deepcopy(run_context)
        batch_run_context.batch = b
        check_batch(b)
        yield from located(b, lambda: annotated(b, iter_batch(parse_batch(b, available_batches[b]), batch_run_context, qatools_config, inputs_settings, debug, cli_runner_overrides, collections_cache)))
      continue

    # 3. Batch can be directly paths to inputs (semi-deprecated...) 
    if debug: click.secho(str(batch), bold=True, fg='cyan', err=True)
    for i, d in inputs_at.get(index, ()):
      yield replace(run_context, input_path=i, database=d)


def explain_not_a_batch(name: str, known: list[str], batches_files: Sequence[str | os.PathLike]) -> tuple[str, str | None]:
  """`qa batch <name>`, without a batch named so: says where we looked, and as a hint the batches it may have meant."""
  is_glob = any(c in name for c in '*?[')
  if not batches_files:
    return f'"{name}" is not a batch: the project has no batches file (inputs.batches in qaboard.yaml).', None
  where = ', '.join(str(f) for f in batches_files)
  if not known:
    return f'"{name}" is not a batch: no batches are defined in {where}.', None
  message = f'"{name}" matches no batch defined in {where}.' if is_glob else f'"{name}" is not a batch defined in {where}.'
  if ' ' in name:
    return message, 'Is it an argument for your code? Put those after `--`: `qa batch my-batch -- ...`'
  if is_glob or '/' in name or '\\' in name:
    return message, None  # likely meant as the path of inputs
  import difflib
  close = difflib.get_close_matches(name, known, n=3)
  listed = ', '.join(sorted(known)[:10]) + (f' (and {len(known) - 10} more)' if len(known) > 10 else '')
  return message, (f"Did you mean {' or '.join(close)}? " if close else '') + f'Batches: {listed}'


class SubscriptableDict:
  def __init__(self, data):
    self.data = data
  def __getattr__(self, name):
    return self.data[name]
  def __getitem__(self, name):
    return self.data[name]

def deep_interpolate(value, replaced: str, to_value):
  if isinstance(value, dict):
    return {k: deep_interpolate(v, replaced, to_value) for k, v in value.items()}
  elif isinstance(value, list):
    return [deep_interpolate(v, replaced, to_value) for v in value]
  elif isinstance(value, str):
    if value == replaced:
      return to_value
    else:
      obj = {replaced: SubscriptableDict(to_value) if isinstance(to_value, dict) else to_value}
      wrapped_replaced = r"(\${" + replaced + r"([^}]*)})"
      matches = re.findall(wrapped_replaced, value)
      full_match = False
      if matches:
        for match in matches:
          match_str = match[0]
          if len(match_str) == len(value):
            full_match = True
          try:
            value = value.replace(match_str, match_str[1:].format(**obj))
          except Exception: # we don't care if some format strings don't match our object
            pass
      if full_match:
        try:
          return int(value)
        except Exception:
          pass
        try:
          return float(value)
        except Exception:
          pass
        try:
          return json.loads(value)
        except Exception:
          pass
      return value
  else:
    return value

def parse_batch(batch_name, batch):
  """Returns an empty batch if there is an issue with the batch's content"""
  # Happens often when there is an orphan "my-batch:" in in the yaml file
  if batch is None:
    from .ui import warning
    warning(f'The batch {batch_name} has an empty definition.')
    return None
  if not isinstance(batch, dict):
    raise BatchError(f'The batch "{batch_name}" must be a mapping with keys like inputs, configurations, database..., got a {type(batch).__name__}: {batch}', batch_name)
  return batch


def iter_batch(batch: dict, default_run_context: RunContext, qatools_config, default_inputs_settings, debug, cli_runner_overrides=None, collections_cache=None):
    if batch is None:
      return

    run_context = deepcopy(default_run_context)
    run_context.configurations = batch.get('configs', batch.get('configurations', batch.get('configuration', run_context.configurations)))
    run_context.configurations = list(flatten(run_context.configurations))
    if 'steps' in batch:
      # Pipelines (qaboard/pipelines.py): their steps are carried by the runs' configurations
      if batch.get('type', pipelines.PIPELINE_TYPE) != pipelines.PIPELINE_TYPE:
        raise BatchError(f'The batch "{run_context.batch}" has steps, it must have type: pipeline (or no type), not "{batch["type"]}"', run_context.batch)
      if pipelines.engine(qatools_config) != 'builtin':
        # `steps:` is QA-Board's syntax: the pipelines projects run in their own run() list them in configurations
        raise BatchError(f'The batch "{run_context.batch}" has steps: to run pipelines with QA-Board, {pipelines.OPT_IN}', run_context.batch)
      try:
        run_context.configurations = [*run_context.configurations, *pipelines.steps_of(batch, run_context.batch)]
      except pipelines.PipelineError as e:
        raise BatchError(str(e), run_context.batch)
      batch = {**{k: v for k, v in batch.items() if k != 'steps'}, "type": pipelines.PIPELINE_TYPE}
    if 'platform' in batch:
      run_context.platform = batch['platform']
    runner = run_context.job_options.get('type', 'local')

    # First, apply input type runner settings
    if 'type' in batch:
      run_context.type = batch['type']
      inputs_settings = get_settings(batch['type'], qatools_config)
      from .config import get_default_database
      run_context.database = get_default_database(inputs_settings)
      
      # Merge runner settings from input type configuration
      input_type_runners = inputs_settings.get('runners', {})
      if input_type_runners:
        # Apply default runner if specified in input type
        if 'default' in input_type_runners:
          default_runner_for_type = input_type_runners['default']
          run_context.job_options = {
            **run_context.job_options,
            "type": default_runner_for_type,
          }
          runner = default_runner_for_type
        
        # Apply specific runner configuration from input type for the current runner
        current_runner = (cli_runner_overrides or {}).get('type', run_context.job_options.get('type', runner))
        if current_runner in input_type_runners and isinstance(input_type_runners[current_runner], dict):
          run_context.job_options = {**run_context.job_options, **input_type_runners[current_runner]}
    else:
      inputs_settings = deepcopy(default_inputs_settings)

    # Then, apply batch-level runner overrides (these take precedence)
    if "runner" in batch:
      runner = batch["runner"]
      run_context.job_options = {
        **run_context.job_options,
        "type": runner,
      }
      
      # Apply runner-specific config from input type if available
      if 'type' in batch:
        input_type_runners = inputs_settings.get('runners', {})
        if runner in input_type_runners and isinstance(input_type_runners[runner], dict):
          run_context.job_options = {**run_context.job_options, **input_type_runners[runner]}
    
    # Apply batch-level runner configuration, for the runner that will run: e.g. `--runner=local` uses the batch's `local` settings,
    # even if the default runner is lsf
    if cli_runner_overrides and 'type' in cli_runner_overrides:
      runner = cli_runner_overrides['type']
    if runner in batch and isinstance(batch[runner], dict):
      run_context.job_options = {**run_context.job_options, **batch[runner]}

    # Apply CLI overrides (highest precedence)
    if cli_runner_overrides:
      run_context.job_options = {**run_context.job_options, **cli_runner_overrides}

    inputs_settings.update(batch)

    batch_database = location_from_spec(batch.get('database', run_context.database))
    if batch_database:
      run_context.database = batch_database
    if batch.get('matrix'):
      # We used to rely on ParameterGrid
      # https://scikit-learn.org/stable/modules/generated/sklearn.model_selection.ParameterGrid.html
      # but imports are super slow, so we replaced with stdlib with the same API
      batch_matrices = batch['matrix']
      # A sequence of dicts signifies a sequence of grids to search,
      # useful to avoid exploring parameter combinations that make no sense or have no effect.
      if isinstance(batch_matrices, dict):
        batch_matrices = [batch_matrices]
      for batch_matrix in batch_matrices:
        keys = batch_matrix.keys()
        values = batch_matrix.values()
        for combination in product(*values):
          matrix = dict(zip(keys, combination))
          batch_ = deepcopy(batch)
          for key in ['matrix', 'configuration', 'configurations', 'configs', 'platform']:
            if key in batch:
              del batch_[key]
          matrix_run_context = deepcopy(run_context)
          if 'platform' in matrix:
            matrix_run_context.platform = matrix['platform']
          matrix_config = None
          for k in ['configuration', 'configurations', 'configs']:
            if k in matrix:
              matrix_config = matrix[k]
          if matrix_config:
            # if no config is specified in the batch, but the matrix defined some
            # them we want to replace the default config, not append to it
            run_context_uses_default_config = not any([k in batch for k in ['configs', 'configurations', 'configuration']])
            if matrix_run_context.configurations and not run_context_uses_default_config:
              matrix_run_context.configurations.append(matrix_config)
            else:
              # a pipeline's steps are not default configurations: they stay
              steps = [c for c in matrix_run_context.configurations if pipelines.is_step(c)]
              matrix_run_context.configurations = [matrix_config, *steps] if steps else matrix_config
          for param, value in matrix.items():
            if param in ['configuration', 'configurations', 'configs', 'platform']:
              continue
            matrix_run_context.configurations = deep_interpolate(matrix_run_context.configurations, 'matrix', {param: value})
          yield from iter_batch(batch_, matrix_run_context, qatools_config, default_inputs_settings, debug, cli_runner_overrides, collections_cache)
      return

    # a batch's collections run first, then its inputs:
    #   collections: [night/hard-cases@2, {name: hdr/regression, configurations: [{gain: 2}]}]
    collections = parse_collections(run_context.batch, batch['collections']) if 'collections' in batch else []
    for entry, settings in collections:
      if debug: click.secho(str(entry), bold=True, fg='cyan', err=True)
      collection_run_context = _collection_run_context(run_context, settings, runner, cli_runner_overrides)
      yield from iter_collection(entry, collection_run_context, qatools_config, only=_only_filter(batch), exclude=batch.get('exclude'), cache=collections_cache, debug=debug)

    locations = batch.get('inputs', batch.get('tests'))
    if pipelines.is_builtin(run_context.type, qatools_config):
      try: # mistakes are said now, not when the pipeline's run starts
        if not pipelines.validate(run_context.configurations):
          raise pipelines.PipelineError('it has no steps. Add them under "steps:", each starting with "-", like "- batch: my-batch" or "- run: python my_script.py"')
      except pipelines.PipelineError as e:
        raise BatchError(f'Pipeline "{run_context.batch}": {e}', run_context.batch)
    if run_context.type == pipelines.PIPELINE_TYPE and not locations and not pipelines.has_own_inputs(qatools_config):
      # no input: the pipeline works on what its steps say
      yield replace(run_context, input_path=run_context.database / pipelines.PIPELINE_INPUT)
      return
    if not locations and collections:
      return # only collections: not every input of the database
    if not locations:
      inputs_iter = _iter_inputs(None, run_context.database, inputs_settings, qatools_config, only=_only_filter(batch), exclude=batch.get('exclude'), run_context=run_context)
      yield from (replace(run_context, input_path=i, database=d) for i, d in inputs_iter)
      return

    # We also allow each input to have its settings...
    if isinstance(locations, str): # a single input
      locations = [locations]
    if isinstance(locations, dict): # {inputA: config, inputB: config}
      locations_and_configs = [(location, config) for location, config in locations.items()]
    elif isinstance(locations, list): # [inputA, inputA] or [(inputA, configA), (inputB, configB)] or [{inputA: configA, inputB: configB}]
      locations_and_configs = []
      for index, l in enumerate(locations):
        if isinstance(l, str):
          locations_and_configs.append((l, None))
        elif isinstance(l, list) and l:
          location, *location_configurations = l
          locations_and_configs.append((location, location_configurations))
        elif isinstance(l, dict):
          for location, location_configurations in l.items():
            locations_and_configs.append((location, location_configurations))
        else:
          raise _input_error(run_context.batch, locations, index)
    else:
      raise BatchError(f'The inputs of the batch "{run_context.batch}" must be a list of paths, not: {locations}', run_context.batch)

    for location, location_configurations in locations_and_configs:
      location_run_context = deepcopy(run_context)
      location_inputs_settings = inputs_settings
      if location_configurations:
        if isinstance(location_configurations, dict):
          if location_configurations.get(runner):
            # the command line options still win
            location_run_context.job_options = {**location_run_context.job_options, **location_configurations[runner], **(cli_runner_overrides or {})}
          if 'database' in location_configurations:
            location_database = location_from_spec(location_configurations['database'])
            if location_database:
              location_run_context.database = location_database
          if 'platform' in location_configurations:
            location_run_context.platform = location_configurations['platform']
          location_inputs_settings = deepcopy(inputs_settings)
          if 'type' in location_configurations:
            location_run_context.type = location_configurations['type']
            location_inputs_settings = get_settings(location_run_context.type, qatools_config)
          location_inputs_settings.update(location_configurations) # todo: only the keys below
          for k in ['type', 'database', runner, 'platform', 'glob', 'globs', 'use_parent_folder']:
            if k in location_configurations:
              del location_configurations[k]
          if location_configurations and 'configs' not in location_configurations and 'configurations' not in location_configurations and 'configurations' not in location_configurations:
            location_run_context.configurations = [*location_run_context.configurations, location_configurations]
          else:
            patch_config = cast(list, location_configurations.get('configs', location_configurations.get('configurations', location_configurations.get('configuration', []))))
            location_run_context.configurations = [*location_run_context.configurations, *patch_config]
        elif isinstance(location_configurations, list):
          location_run_context.configurations = [*location_run_context.configurations, *list(flatten(location_configurations))]
        else: # string?
          location_run_context.configurations =  [*location_run_context.configurations, location_configurations]
      if debug: click.secho(str(location_run_context.database / location), bold=True, fg='cyan', err=True)
      inputs_iter = _iter_inputs(location, location_run_context.database, location_inputs_settings, qatools_config, only=_only_filter(batch), exclude=batch.get('exclude'), run_context=location_run_context)
      yield from (replace(location_run_context, input_path=i, database=d) for i, d in inputs_iter)




def _collection_run_context(run_context: RunContext, settings: dict | None, runner, cli_runner_overrides=None) -> RunContext:
  """The run context of a batch's collection, with its settings (validated by parse_collections), like an input's"""
  context = deepcopy(run_context)
  if not settings:
    return context
  if isinstance(settings.get(runner), dict):
    # the command line options still win
    context.job_options = {**context.job_options, **settings[runner], **(cli_runner_overrides or {})}
  if 'platform' in settings:
    context.platform = settings['platform']
  if 'type' in settings:
    context.type = settings['type']
  configurations = settings.get('configs', settings.get('configurations', settings.get('configuration')))
  if configurations is not None:
    configurations = configurations if isinstance(configurations, list) else [configurations]
    context.configurations = [*context.configurations, *list(flatten(configurations))]
  return context


def load_runs_file(path) -> list[dict[str, Any]]:
  """
  Reads the runs listed for `qa batch --runs-file`, e.g. when QA-Board redoes runs:
    {"runs": [{"input_path", "database", "type", "platform", "configurations", "extra_parameters", "job_options", "batch",
               "collection", "collection_version", "collection_id", "annotations"}]}
  input_path is relative to the database. Only input_path and database are required.
  """
  try:
    with Path(path).open(encoding='utf-8') as f:
      data = json.load(f)
  except (OSError, ValueError) as e:
    raise click.UsageError(f"Could not read the runs file {path}: {e}")
  runs = data.get('runs') if isinstance(data, dict) else None
  is_run = lambda run: isinstance(run, dict) and 'input_path' in run and 'database' in run and isinstance(run.get('job_options') or {}, dict)
  if not isinstance(runs, list) or not all(is_run(run) for run in runs):
    raise click.UsageError(f'Invalid runs file {path}: expected {{"runs": [{{"input_path": ..., "database": ..., ...}}]}}')
  return runs


# Job options that depend on who runs `qa batch`, from where, and for which command.
# When we redo runs, we don't reuse the values they were started with.
local_job_options = ('command_id', 'batch_dir', 'cwd', 'user', 'bridge')

def rerun_job_options(job_options: dict[str, Any] | None, default_job_options: dict[str, Any], cli_runner_overrides: dict[str, Any] | None = None) -> dict[str, Any]:
  """The job options to redo a run that was started with `job_options`, from a `qa batch` that would use `default_job_options`."""
  job_options = job_options or {}
  cli_runner_overrides = cli_runner_overrides or {}
  if 'type' in cli_runner_overrides and job_options.get('type') != cli_runner_overrides['type']:
    # They were options for another runner
    job_options = {}
  settings = {k: v for k, v in job_options.items() if k not in local_job_options}
  local = {k: v for k, v in default_job_options.items() if k in local_job_options}
  return {**default_job_options, **settings, **local, **cli_runner_overrides}


def iter_runs(runs: list[dict[str, Any]], default_type: str, default_platform: str, default_job_options: dict[str, Any], cli_runner_overrides=None) -> Iterator[RunContext]:
  """The runs from a runs file (see load_runs_file), with the job options they were started with."""
  for run in runs:
    database = bucket_inputs.location(run['database']) or Path(run['database'])
    if database.is_absolute():
      database = database.resolve()
    yield RunContext(
      type=run.get('type') or default_type,
      input_path=database / run['input_path'],
      database=database,
      platform=run.get('platform') or default_platform,
      configurations=list(run.get('configurations') or []),
      extra_parameters=dict(run.get('extra_parameters') or {}),
      batch=run.get('batch'),
      job_options=rerun_job_options(run.get('job_options'), default_job_options, cli_runner_overrides),
      # redone runs of a collection's inputs keep saying which version they used
      collection=run.get('collection') if isinstance(run.get('collection'), str) else None,
      collection_version=_int_or_none(run.get('collection_version')),
      collection_id=_int_or_none(run.get('collection_id')),
      annotation=annotation_in(run),
    )


def _int_or_none(value) -> int | None:
  return value if isinstance(value, int) and not isinstance(value, bool) else None


def _parameter_values(parameter_search: dict[str, Any]) -> tuple[list[str], list[list[Any]]]:
  keys = sorted(parameter_search)
  values = []
  for key in keys:
    value = parameter_search[key]
    if isinstance(value, (str, bytes, dict)) or not hasattr(value, '__iter__'):
      raise TypeError(f"The values of the tuning parameter {key!r} must be a list, not {value!r}: wrap a single value in a list, e.g. [{value!r}]")
    value = list(value)
    if not value:
      raise ValueError(f"The tuning parameter {key!r} has no values to try")
    values.append(value)
  return keys, values


def parameter_grid(parameter_search: dict[str, Any]) -> Iterator[dict[str, Any]]:
  """
  All the combinations of {parameter: [values...]}, keys sorted, the last one changing first
  (the order of scikit-learn's ParameterGrid, which we used before).
  """
  keys, values = _parameter_values(parameter_search)
  for combination in product(*values):
    yield dict(zip(keys, combination))


def parameter_sampler(parameter_search: dict[str, Any], n_iter: int | None = None) -> Iterator[dict[str, Any]]:
  """
  `n_iter` distinct combinations of {parameter: [values...]} drawn at random, without building the whole grid
  (all of them, shuffled, without `n_iter`, when it's negative or larger than the grid).
  """
  import random
  keys, values = _parameter_values(parameter_search)
  size = 1
  for value in values:
    size *= len(value)
  count = size if n_iter is None or n_iter < 0 else min(int(n_iter), size)
  for index in random.sample(range(size), count):
    combination = []
    for value in reversed(values):
      index, position = divmod(index, len(value))
      combination.append(value[position])
    yield dict(zip(keys, reversed(combination)))


def iter_parameters(tuning_search: dict[str, Any] | None = None, filetype='json', extra_parameters=None):
  extra_params = extra_parameters if extra_parameters else {}
  if not tuning_search:
    tuning_search = {
      'parameter_search': {},
      'search_type': 'grid',
    }

  if isinstance(tuning_search['parameter_search'], list):
    for param_search in tuning_search['parameter_search']:
      yield from iter_parameters(tuning_search={**tuning_search, 'parameter_search': param_search}, filetype=filetype, extra_parameters=extra_parameters)
    return

  parameter_search = tuning_search['parameter_search']

  n_iter = tuning_search.get('search_options', {}).get('n_iter')
  # a grid by default, as the docs show `--tuning-search '{"parameter_search": {...}}'`
  search_type = tuning_search.get('search_type', 'grid')
  if not parameter_search:
    params_iterator = [{}]
  elif search_type == 'grid':
    params_iterator = parameter_grid(parameter_search)
  elif search_type == 'sampler':
    params_iterator = parameter_sampler(parameter_search, n_iter=n_iter)
  else:
    raise ValueError(f"Unknown tuning search_type: {search_type!r}, use 'grid' or 'sampler'")

  for counter, params_ in enumerate(params_iterator):
    if n_iter and counter >= n_iter and n_iter > 0:
        click.secho(f"Stopping tuning combination after {n_iter} iterations", fg='yellow', err=True)
        return
    # the search overrides the extra parameters specified earlier
    params = {**extra_params, **params_}
    params_str = json.dumps(params, sort_keys=True)
    params_hash = pretty_hash(params_str)


    # We can either save the tuning parameters on the CLI only, or in a file
    # If we save in a file, then it must be readable on the server that will execute the run
    #   so /tmp folders are not possible. We can assume the current working directory is readable,
    #   but in CI settings the current user may no have enough permissions to write there (if we switched user to handle storage quotas...)
    #   and in any case if the files are temporary it makes reproducing the runs that much harder...
    yield params, params_str, params_hash
