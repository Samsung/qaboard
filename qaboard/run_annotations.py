"""
The annotations a batch gives its runs (docs/design/annotations.md, "Annotations in batches"):

    street:
      inputs: [images/]
      annotations: {sets: labels/cars, labels: [car, van]}   # context.annotations
      one_run_per: annotation                                # context.annotation, and a run for each. Default: input

- What it asks (`sets`, `labels`) is a parameter of its runs, `input_annotations`: another filter makes other runs. With a run per annotation, the
  region and the id of the one it's about are too (`input_region`): two annotations at the same place are two runs.
- What else the runs got isn't in their parameters. If someone corrects a label, the same run is done again, and replaces the one before: its batch
  doesn't average results against two ground truths. The runs record it (`data.annotations`, `data.annotations_used`: payloads.py), so
  `--action-on-existing skip` does again those whose annotations changed, and comparisons leave out of their numbers the pairs that had others.
  They also say where those come from: the ids of their sets, and when the server gave them.
- An annotation of a kind that this version doesn't know, e.g. a polygon of a newer server, stops the batch: its scores would be wrong without a word.
- `qa batch` asks the server once per batch, and gives each run its own with `qa --annotations`: all runs use the same, whatever changes meanwhile.
"""
import base64
import fnmatch
import gzip
import hashlib
import json
import os
import posixpath
import re
import uuid
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import click

from .matching import INPUT_ANNOTATIONS, INPUT_REGION, area_label, is_region, knows_region, regions_overlap

if TYPE_CHECKING:
  from .run import RunContext

ONE_RUN_PER = ('input', 'annotation')
# What the web app shows of a run and what comparisons count: the server keeps as many (backend/inputs/annotations.py). Runs get all of them
MAX_KEPT = 100
# longer ones go to the runs in a file (characters of JSON)
MAX_ON_COMMAND_LINE = 1500
# Linux refuses arguments of 128 KiB
MAX_ARGUMENT = 120_000
COMPRESSED = 'gzip:'
# of what digest_of() reads: two digests only compare when they have the same
DIGEST_VERSION = 3
# what we say of where a run's annotations come from
MAX_SETS_USED = 20
# attributes of an annotation (characters of JSON): when they're longer, QA-Board keeps their digest, to know if they changed
MAX_ATTRIBUTES_KEPT = 500
# how the server answers itself when it lists a batch's runs (backend/api/tuning.py), read by qaboard.annotations: the body of a request => its answer
asking: ContextVar[Callable[[dict[str, Any]], dict[str, Any]] | None] = ContextVar('asking', default=None)

@contextmanager
def asking_annotations_with(ask: Callable[[dict[str, Any]], dict[str, Any]]):
  token = asking.set(ask)
  try:
    yield
  finally:
    asking.reset(token)


@dataclass(frozen=True)
class Asked:
  """What a batch says of annotations"""
  gives: bool = False  # it has `annotations`: its runs get them all
  sets: tuple[str, ...] | None = None
  labels: tuple[str, ...] | None = None
  one_run_per: str = 'input'

  @property
  def parameter(self) -> dict[str, list[str]]:
    # sorted: the same question makes the same run
    return {key: sorted(set(value)) for key, value in (('sets', self.sets), ('labels', self.labels)) if value is not None}


def asked_by(batch: Mapping[str, Any], name: str | None) -> Asked | None:
  """The `annotations` and `one_run_per` of a batch, None without them. Raises a BatchError that says what's wrong"""
  from .iterators import BatchError
  if 'annotations' not in batch and isinstance(batch.get('annotation'), (Mapping, str, list)):
    raise BatchError(f'The batch "{name}" has `annotation`: write `annotations`.', name, key='annotation')
  if 'one_run_per' not in batch and (close := [str(key) for key in batch if sorted(re.split(r'[_-]', str(key))) in (['one', 'per', 'run'], ['one', 'per', 'runs'], ['per', 'run'], ['per', 'runs'])]):
    raise BatchError(f'The batch "{name}" has `{close[0]}`: write `one_run_per`.', name, key=close[0])
  if 'annotations' not in batch and 'one_run_per' not in batch:
    return None
  one_run_per = batch.get('one_run_per', 'input')
  if one_run_per not in ONE_RUN_PER:
    raise BatchError(f'The batch "{name}" has `one_run_per: {one_run_per}`: it is {" or ".join(ONE_RUN_PER)}.', name, key='one_run_per')
  if 'annotations' not in batch:
    if one_run_per == 'input':
      return None
    raise BatchError(f'The batch "{name}" has `one_run_per: annotation`: say which ones, with `annotations: {{sets: labels/cars}}`.', name, key='one_run_per')
  value = batch['annotations']
  example = 'write `annotations: {sets: labels/cars, labels: [car, van]}`. `labels` is optional'
  if not isinstance(value, Mapping):
    raise BatchError(f'The batch "{name}" has `annotations: {value}`: {example}.', name, key='annotations')
  if unknown := [str(key) for key in value if key not in ('sets', 'labels')]:
    raise BatchError(f'The batch "{name}" has unknown settings in `annotations`: {", ".join(unknown)}. {example[0].upper()}{example[1:]}.', name, key='annotations')
  def names(key: str) -> tuple[str, ...] | None:
    found = value.get(key)
    if found is None:
      if key in value:
        raise BatchError(f'The batch "{name}" has an empty `{key}` in `annotations`: {example}.', name, key='annotations')
      return None
    listed = [found] if isinstance(found, str) else found
    if not isinstance(listed, list) or not listed or not all(isinstance(item, str) and item.strip() for item in listed):
      raise BatchError(f'The batch "{name}" has `{key}: {found}` in `annotations`, not a name or a list of names. Write those that YAML reads as numbers or dates in quotes.', name, key='annotations')
    return tuple(item.strip() for item in listed)
  sets = names('sets')
  if sets is None:
    # anyone's new set is seen by everyone: with all of them, a note that someone leaves on an image would change the results
    raise BatchError(f'The batch "{name}" has `annotations` without `sets`: {example}.', name, key='annotations')
  return Asked(gives=True, sets=sets, labels=names('labels'), one_run_per=one_run_per)


# ---------------------------------------------------------------------------- annotations, as runs get them

def annotation_of(region: Any, said: Mapping | None = None) -> dict[str, Any] | None:
  """
  An annotation as run() gets it, from the `region` and the `annotation` (`said`) of an item of a collection or of qaboard.annotations.find(): {id, set, labels,
  description?, color?, attributes?, version, region}. A region that a script made has only its `region`, and no labels. None for a whole input
  """
  from .iterators import region_of
  about = region_of(region)
  if about is None:
    return None
  size = {key: region[key] for key in ('image_width', 'image_height') if key in region}
  if said is None or said.get('id') is None:
    return {'labels': [], 'region': about}
  return {'labels': [], **said, 'region': {**about, **size}}


def digest_of(annotation: Mapping | None, annotations: Sequence[Mapping] | None) -> str | None:
  """
  Changes when what results depend on does: the annotations' regions, labels and attributes. Not with what people arrange around: their descriptions, their
  colors, the order of the labels, the name of the set. Nor with their ids: the same boxes imported in another set, or a box moved and put back, are the same. None when it got none. Changing what's read: DIGEST_VERSION
  """
  if annotations is None and (annotation is None or annotation.get('id') is None):
    return None
  listed = None if annotations is None else sorted((_content(a) for a in annotations), key=lambda a: json.dumps(a, sort_keys=True))
  return hashlib.sha256(json.dumps([_content(annotation), listed], sort_keys=True).encode()).hexdigest()[:16]


def _content(annotation: Mapping | None) -> dict | None:
  if annotation is None:
    return None
  region = annotation.get('region') or {}
  return {'labels': sorted(annotation.get('labels') or []), **({'attributes': kept} if (kept := _kept(annotation.get('attributes'))) else {}),
          'region': {key: region[key] for key in ('type', 'x', 'y', 'w', 'h', 'start', 'end') if region.get(key) is not None}}


def _kept(attributes: Mapping | None) -> dict | None:
  """The attributes that QA-Board keeps with a run"""
  text = json.dumps(attributes, sort_keys=True) if attributes else ''
  return dict(attributes) if attributes and len(text) <= MAX_ATTRIBUTES_KEPT else {'digest': hashlib.sha256(text.encode()).hexdigest()[:16]} if text else None


def told(annotation: Mapping | None, annotations: Sequence[Mapping] | None, at: str | None = None) -> dict[str, Any]:
  """
  What QA-Board is told of a run's annotations (payloads.RUN_DATA_FIELDS): `annotations`, the one it's about first, then the first others, and
  `annotations_used`, {version, digest, count, sets?, at?} of all of them: `sets`, the ids of their sets, `at`, when QA-Board gave them. Nulls when it got none: the server then forgets those of before
  """
  about = [] if annotation is None or annotation.get('id') is None else [annotation]
  ids = {a.get('id') for a in about}
  listed = [*about, *(a for a in annotations or [] if a.get('id') not in ids)]
  digest = digest_of(annotation, annotations)
  sets = sorted({a['set_id'] for a in listed if a.get('set_id') is not None}, key=str)[:MAX_SETS_USED]
  used = {'version': DIGEST_VERSION, 'digest': digest, 'count': len(listed), **({'sets': sets} if sets else {}), **({'at': at} if at else {})}
  # their sets are said once
  kept = [{**{key: value for key, value in a.items() if key != 'set_id'}, **({'attributes': kept} if (kept := _kept(a.get('attributes'))) else {})} for a in listed[:MAX_KEPT]]
  return {'annotations': kept or None, 'annotations_used': used if digest else None}


def same_as(run_context: 'RunContext', known: Mapping | None) -> bool:
  """Whether the run that was done before, as QA-Board has it (`known`) or in its folder, had the annotations this one would get"""
  digest = digest_of(run_context.annotation, run_context.annotations)
  if digest is None:
    return True
  if known is not None:
    before = (known.get('data') or {}).get('annotations_used')
  else:
    try:
      before = json.loads((run_context.output_dir / 'run.json').read_text(encoding='utf-8')).get('annotations_used')
    except (OSError, ValueError, AttributeError):
      return False
  return isinstance(before, Mapping) and before.get('version') == DIGEST_VERSION and before.get('digest') == digest


# ---------------------------------------------------------------------------- from the batch to its runs

def with_annotations(asked: Asked | None, contexts: Iterable['RunContext'], qatools_config) -> Iterator['RunContext']:
  """
  The runs of a batch, with their annotations: `annotations: {...}` gives each those of its input that it keeps, an empty list when there are none.
  `one_run_per: annotation` makes a run of each, and none of inputs without any. Members of collections about a region already are a run of their region.
  """
  if asked is None:
    yield from contexts
    return
  parameter = {INPUT_ANNOTATIONS: asked.parameter} if asked.gives else {}
  from .input_collections import RESOLVED_COLLECTIONS_ENV
  # the server lists the runs: only which they are matters. When it lists them with the project's code, that has no token to ask it (api/tuning.py)
  asks_itself, no_token = asking.get() is not None, bool(os.environ.get(RESOLVED_COLLECTIONS_ENV))
  if (asked.one_run_per == 'input' and (asks_itself or no_token)) or no_token:
    if asked.one_run_per != 'input':
      click.secho("WARNING: the batch makes a run per annotation, listed here as a run per input.", fg='yellow', err=True)
    yield from (replace(context, extra_parameters={**context.extra_parameters, **parameter}) for context in contexts)
    return
  contexts = list(contexts)
  given_at, found = _kept_or(annotations_on, contexts, asked, qatools_config) if contexts else (None, {})
  made = 0
  for context in contexts:
    on_input = found.get(name_of(context), [])
    given = replace(context, extra_parameters={**context.extra_parameters, **parameter}, annotations=[dict(a) for a in on_input] if asked.gives else None, annotations_at=given_at)
    if asked.one_run_per == 'input' or INPUT_REGION in context.extra_parameters:
      made += 1
      yield given
      continue
    for annotation in on_input:
      made += 1
      about = {**{key: value for key, value in annotation['region'].items() if key not in ('image_width', 'image_height')}, 'annotation': annotation['id']}
      yield replace(given, extra_parameters={**given.extra_parameters, INPUT_REGION: about}, annotation=dict(annotation))
  if contexts and (not made or (asked.gives and not any(found.values()))):
    from .ui import warning
    from .words import plural
    there = [] if asks_itself or not asked.labels else _labels_on(contexts, asked, qatools_config)
    batch, inputs = contexts[0].batch, plural(len({name_of(c) for c in contexts}), 'input')
    names = lambda some: ', '.join(some or ())  # noqa: E731
    labels = f" labeled {names(asked.labels)}" if asked.labels else ''
    warning(f'The batch "{batch}" has no annotations{labels} from {names(asked.sets)} on its {inputs}' + (': no runs.' if not made else '.'),
            hint=f"There are: {names(there[:20])}." if there else "Check the labels, and that the regions are on these files, as the project's runs name them." if labels else "Check that the regions are on these files, as the project's runs name them.")


def _labels_on(contexts: Sequence['RunContext'], asked: Asked, qatools_config) -> list[str]:
  """The labels that the sets have on these inputs, the most used first, for people who asked for one that isn't there"""
  _, found = annotations_on(contexts, replace(asked, labels=None), qatools_config, says=False)
  counts = Counter(label for annotations in found.values() for a in annotations for label in a['labels'])
  return [label for label, _ in counts.most_common()]


def of_other_questions(runs: Sequence[tuple[str | None, str, Mapping]], known: Iterable[Mapping]) -> int:
  """
  How many of the runs that QA-Board has (`known`), of the batches and inputs of `runs`, [(batch, input, parameters)], got the annotations of other sets, dates or labels: they're other
  runs, that these don't replace
  """
  question = lambda parameters: json.dumps((parameters or {}).get(INPUT_ANNOTATIONS), sort_keys=True)  # noqa: E731
  asked: dict[tuple, set[str]] = {}
  for batch, path, parameters in runs:
    asked.setdefault((batch, path), set()).add(question(parameters))
  return sum((of := asked.get(((run.get('data') or {}).get('batch'), str(run.get('test_input_path'))))) is not None and question(run.get('extra_parameters')) not in of for run in known)


# when the server gave the annotations, and those of each input
Given = tuple[str | None, dict[str, list[dict[str, Any]]]]

# `qa optimize` sets it for the `qa batch` of its iterations: a folder where the first one to need a batch's annotations saves them, next to the search
KEPT_ENV = 'QA_ANNOTATIONS_KEPT_IN'


def _kept_or(read: Callable[..., Given], contexts: Sequence['RunContext'], asked: Asked, qatools_config) -> Given:
  """What annotations_on() gives: the annotations a search started with, so that its evaluations are all scored against the same ones, whatever people change meanwhile. Else read now"""
  if not (folder := os.environ.get(KEPT_ENV)):
    return read(contexts, asked, qatools_config)
  question = json.dumps([asdict(asked), sorted({name_of(context) for context in contexts})], sort_keys=True, default=str)
  kept = Path(folder) / f'{hashlib.sha256(question.encode()).hexdigest()[:32]}.json'
  if not kept.exists():
    given = read(contexts, asked, qatools_config)
    kept.parent.mkdir(parents=True, exist_ok=True)
    mine = kept.with_name(f'{kept.stem}.{uuid.uuid4().hex}.tmp')
    mine.write_text(json.dumps(given), encoding='utf-8')
    try:
      # iterations can start together: they all use what the first one saved
      os.link(mine, kept)
    except FileExistsError:
      pass
    except OSError:  # no links on this storage
      os.replace(mine, kept)
    mine.unlink(missing_ok=True)
  given_at, found = json.loads(kept.read_text(encoding='utf-8'))
  return given_at, found


def of_gone_annotations(runs: Sequence[tuple[str | None, str, Mapping]], known: Iterable[Mapping]) -> list[str]:
  """
  The runs that QA-Board has (`known`) of the batches of `runs`, [(batch, input, parameters)], with a run per annotation, whose annotation was moved or deleted since: no run of the batch replaces
  them, and they still count in its results. Their names, for people
  """
  def key_of(path: str, parameters: Mapping | None) -> tuple | None:
    region = (parameters or {}).get(INPUT_REGION)
    return (path, json.dumps(region, sort_keys=True)) if is_region(region) and region.get('annotation') else None
  question = lambda batch, parameters: (batch, json.dumps((parameters or {}).get(INPUT_ANNOTATIONS), sort_keys=True))  # noqa: E731
  about = {(key, question(batch, parameters)) for batch, path, parameters in runs if (key := key_of(path, parameters))}
  asked = {batch for _, batch in about}
  found = []
  for run in known:
    key, batch = key_of(str(run.get('test_input_path')), run.get('extra_parameters')), question((run.get('data') or {}).get('batch'), run.get('extra_parameters'))
    if key and batch in asked and (key, batch) not in about:
      found.append(f"{run.get('test_input_path')} · {area_label(run)}")
  return found


def _whole(database: str, path: str) -> str:
  """An input's name however it's split between database and path: /data + a/b.png is / + data/a/b.png"""
  return posixpath.normpath(posixpath.join(database, path))


def of_redone(contexts: Iterable['RunContext'], qatools_config) -> Iterator['RunContext']:
  """Runs of a runs file (iterators.iter_runs), with the annotations of now for what their batch asked. The one a run is about stays as it was: its region is the run's"""
  contexts = list(contexts)
  by_question: dict[str, list[RunContext]] = {}
  for context in contexts:
    if isinstance(question := context.extra_parameters.get(INPUT_ANNOTATIONS), dict):
      by_question.setdefault(json.dumps(question, sort_keys=True), []).append(context)
  for text, asking_it in by_question.items():
    question = json.loads(text)
    at, found = annotations_on(asking_it, Asked(gives=True, sets=tuple(question.get('sets') or ()) or None, labels=tuple(question.get('labels') or ()) or None), qatools_config)
    for context in asking_it:
      context.annotations, context.annotations_at = [dict(a) for a in found.get(name_of(context), [])], at
  yield from contexts


def name_of(context: 'RunContext') -> str:
  return _whole(*_file(context))


def _file(context: 'RunContext') -> tuple[str, str]:
  """As runs name their input"""
  from . import bucket_inputs
  from .payloads import serialize_path
  return bucket_inputs.url_of(context.database) or serialize_path(context.database), context.rel_input_path.as_posix()


def annotations_on(contexts: Sequence['RunContext'], asked: Asked, qatools_config, says: bool = True) -> tuple[str | None, dict[str, list[dict[str, Any]]]]:
  """
  (when, {input: its annotations}), asked at once for the batch. `says`: warns about the sets and labels that some inputs have nothing of, when others do: a typo in one
  of them would go unnoticed
  """
  from .annotations import find
  from .input_collections import CollectionError
  from .iterators import BatchError, _collection_project
  batch = contexts[0].batch
  files = [{'database': database, 'path': path} for database, path in dict.fromkeys(_file(context) for context in contexts)]
  found: dict[str, list[dict[str, Any]]] = {}
  answers: dict[str, Any] = {}
  try:
    for item in find(list(asked.sets) if asked.sets else None, labels=list(asked.labels) if asked.labels else None, inputs=files,
                     project=_collection_project(qatools_config), _for_a_batch=answers):
      annotation = annotation_of(item.region, item.annotation) if knows_region(item.region) else None
      if annotation is None:
        kind = item.region.get('type') if isinstance(item.region, dict) else None
        raise BatchError(f'The batch "{batch}" uses {(item.annotation or {}).get("set")}, that has annotations this version of qa can\'t read on {item.path}'
                         f'{f" (of type {kind})" if kind else " (about the whole input)"}: its runs would be scored without them. Upgrade it: pip install -U qaboard. Or choose other sets.', batch, key='annotations')
      found.setdefault(_whole(item.database, item.path), []).append(annotation)
  except CollectionError as e:
    raise BatchError(f'The batch "{batch}" uses annotations: {e.message}', batch, key='annotations') from None
  if says and asking.get() is None:
    _say_what_is_unused(batch, asked, answers, [a for annotations in found.values() for a in annotations])
  return answers.get('at'), found


def _say_what_is_unused(batch: str | None, asked: Asked, answers: Mapping[str, Any], found: Sequence[Mapping]):
  from .ui import warning
  sets, labels = {str(a.get('set')) for a in found}, {label for a in found for label in a['labels']}
  if found:
    renamed, ids = answers.get('renamed') or {}, {str(a.get('set_id')) for a in found}
    def is_there(asked_name: str) -> bool:
      name, _, date = asked_name.partition('@')
      name = renamed.get(asked_name, name)
      # a pattern with a date can match the name a set had: we don't know it
      return name in ids or name in sets or any(fnmatch.fnmatchcase(there, name) for there in sets) or bool(date and '*' in name)
    empty = [name for name in asked.sets or () if not is_there(name)]
    nobody_has = [label for label in asked.labels or () if label not in labels]
    if empty:
      warning(f'The batch "{batch}" uses {", ".join(empty)}: nothing there{" with its labels" if asked.labels else ""} on its inputs.')
    if nobody_has:
      warning(f'The batch "{batch}" asks for the label{"s" if len(nobody_has) > 1 else ""} {", ".join(nobody_has)}: no annotation of its inputs has {"them" if len(nobody_has) > 1 else "it"}.')
  # with dates, sets archived since are wanted
  if (archived := sorted(answers.get('archived') or ())) and not all('@' in name for name in asked.sets or ('',)):
    warning(f'The batch "{batch}" uses {", ".join(archived)}, archived in QA-Board: whoever did it may have made another set to use.')


# ---------------------------------------------------------------------------- qa --annotations

def as_option(run_context: 'RunContext', folder: Path, shares_folder: bool = True, dryrun: bool = False) -> str | None:
  """
  The value of `qa --annotations` for a run, None without annotations: JSON, or the path of a JSON file when it's long. The file is in `folder`, named by its content.
  `shares_folder`: whether the machine that runs sees it, else the JSON is compressed. `dryrun`: too, without writing files, unless that's too long for a command
  """
  if run_context.annotations is None and (run_context.annotation is None or run_context.annotation.get('id') is None):
    return None  # a region that a script made is all in the run's parameters
  text = json.dumps({'annotation': run_context.annotation, 'annotations': run_context.annotations, 'at': run_context.annotations_at}, sort_keys=True, separators=(',', ':'))
  if len(text) <= MAX_ON_COMMAND_LINE:
    return text
  if not shares_folder or dryrun:
    compressed = COMPRESSED + base64.b64encode(gzip.compress(text.encode(), mtime=0)).decode()
    if len(compressed) > MAX_ARGUMENT and not shares_folder:
      from .iterators import BatchError
      raise BatchError(f'{run_context.rel_input_path} has {len(run_context.annotations or [])} annotations: too many to give a run on a machine that shares no folder with this one. '
                       'Choose fewer sets or labels in the `annotations` of the batch, or mount a shared folder.', run_context.batch, key='annotations')
    if len(compressed) <= MAX_ARGUMENT:
      return compressed
  path = folder / 'annotations' / f"{hashlib.sha256(text.encode()).hexdigest()[:16]}.json"
  if not path.exists():
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temporary.write_text(text, encoding='utf-8')
    os.replace(temporary, path)
  return str(path.resolve())


def from_option(value: str) -> tuple[dict | None, list[dict] | None, str | None]:
  """(annotation, annotations, when QA-Board gave them) of a run, from `qa --annotations`. Raises a ValueError that says what's wrong"""
  if value.startswith(COMPRESSED):
    try:
      value = gzip.decompress(base64.b64decode(value[len(COMPRESSED):])).decode()
    except (OSError, EOFError, ValueError) as e:
      raise ValueError(f"can't decompress it: {e}") from None
  elif not value.lstrip().startswith(('{', '[')):
    try:
      value = Path(value).read_text(encoding='utf-8')
    except OSError as e:
      raise ValueError(f"can't read {value}: {e.strerror or e}") from None
  try:
    data = json.loads(value)
  except ValueError as e:
    raise ValueError(f"it isn't valid JSON: {e}") from None
  # a list: context.annotations, as people write it by hand
  annotation, annotations = (None, data) if isinstance(data, list) else (data.get('annotation'), data.get('annotations')) if isinstance(data, dict) else (None, 0)
  if isinstance(data, dict) and not data.keys() & {'annotation', 'annotations'}:
    annotations = 0  # a batch's {sets, labels}, a COCO file...
  is_annotation = lambda a: isinstance(a, dict) and is_region(a.get('region'))
  if not (annotations is None or (isinstance(annotations, list) and all(map(is_annotation, annotations)))) or not (annotation is None or is_annotation(annotation)):
    raise ValueError('expected a list of annotations, [{"labels": ["car"], "region": {"type": "bbox", "x": 0, "y": 0, "w": 8, "h": 8}}]')
  at = data.get('at') if isinstance(data, dict) else None
  return annotation, None if annotations is None else [{'labels': [], **a} for a in annotations], at if isinstance(at, str) else None


# ---------------------------------------------------------------------------- comparisons

def annotations_change(run: Mapping, reference: Mapping) -> dict[str, Any] | None:
  """
  How the annotations of a run differ from its reference run's (dicts like the API's), None when they got the same, or both none:
  - {added, removed, changed}: how many. An annotation is the same when it says the same, whatever its id: a set imported again under another name is no
    change. A run about a region only counts those that overlap it: a box moved elsewhere in the image doesn't change what's there
  - {asked: True, added, removed, changed}: their batches ask for other sets, dates or labels. Running the reference again changes nothing
  - {only: 'run'} or {only: 'reference'}: the other one got none, its score is against nothing
  - {} (or {asked: True}) when they differ but one has more than what we keep
  Like the web app's (webapp/src/utils/annotationsChange.js), tested on tests/fixtures/annotations-change.json
  """
  used, used_before = _used(run), _used(reference)
  if used is None and used_before is None:
    return None
  if used is None or used_before is None:
    marked, other = (run, reference) if used_before is None else (reference, run)
    # not a run (the server always gives their `data`), or it didn't say yet
    if not isinstance(other.get('data'), Mapping) or other.get('is_pending'):
      return None
    # a crop of what someone marked, compared with a crop of the same place: the region is all they got
    return None if _is_a_crop(marked) else {'only': 'run' if marked is run else 'reference'}
  if (used.get('version'), used.get('digest')) == (used_before.get('version'), used_before.get('digest')):
    return None
  asked, asked_before = ((r.get('extra_parameters') or {}).get(INPUT_ANNOTATIONS) for r in (run, reference))
  other_question = {'asked': True} if isinstance(asked, Mapping) and isinstance(asked_before, Mapping) and asked != asked_before else {}
  listed, listed_before = _listed(run), _listed(reference)
  if len(listed) != used.get('count') or len(listed_before) != used_before.get('count'):
    return other_question
  about = (run.get('extra_parameters') or {}).get(INPUT_REGION)
  if is_region(about):
    # one that left the region counts, on both sides
    is_near = lambda a: not is_region(a.get('region')) or regions_overlap(a['region'], about)  # noqa: E731
    ids = {a.get('id') for a in (*listed, *listed_before) if is_near(a)} - {None}
    listed, listed_before = ([a for a in some if a.get('id') in ids or is_near(a)] for some in (listed, listed_before))
  # those that say the same are the same: with the same id first, then any
  now, then = (Counter((a.get('id'), json.dumps(_content(a), sort_keys=True)) for a in some) for some in (listed, listed_before))
  now, then = now - then, then - now
  texts, texts_before = (Counter(text for _, text in some.elements()) for some in (now, then))
  nb_now, nb_then = (texts - texts_before).total(), (texts_before - texts).total()
  # of the others, those with the same id are one that changed
  same_text = texts & texts_before
  ids, ids_before = ({id for id, text in some if id is not None and not same_text[text]} for some in (now, then))
  changed = min(len(ids & ids_before), nb_now, nb_then)
  change = {'added': nb_now - changed, 'removed': nb_then - changed, 'changed': changed}
  return {**other_question, **change} if any(change.values()) else None


def _listed(run: Mapping) -> list[Mapping]:
  return (run.get('data') or {}).get('annotations') or []


def _used(run: Mapping) -> Mapping | None:
  """What the run says of the annotations it got (told())"""
  used = (run.get('data') or {}).get('annotations_used')
  return used if isinstance(used, Mapping) else None


def _is_a_crop(run: Mapping) -> bool:
  """Whether the only annotation it got is the region it's about, and nobody asked to score it against some"""
  parameters, listed = run.get('extra_parameters') or {}, _listed(run)
  about = parameters.get(INPUT_REGION)
  if INPUT_ANNOTATIONS in parameters or not is_region(about) or not (len(listed) == (_used(run) or {}).get('count') == 1):
    return False
  region = listed[0].get('region') or {}
  return all(region.get(key) == about.get(key) for key in ('x', 'y', 'w', 'h', 'start', 'end'))


def change_words(change: Mapping[str, Any]) -> str:
  """2 added, 1 changed"""
  if only := change.get('only'):
    return 'the reference has none' if only == 'run' else 'only the reference has some'
  counts = ', '.join(f"{change[key]} {key}" for key in ('added', 'removed', 'changed') if change.get(key))
  return ': '.join(filter(None, ['other sets, dates or labels', counts])) if change.get('asked') else counts or 'they differ'


# Why the numbers of a run and its reference run aren't compared, by kind_of_change: of a run, of several, and what to do. The web app's: utils/annotationsChange.js
NOT_COMPARED = {
  'changed': ("its annotations changed since the reference ran", "their annotations changed since the reference ran", "Run the reference again to compare them"),
  'asked': ("its batch asks for other annotations than the reference's", "their batches ask for other annotations than the reference's",
            "Run the reference with the same sets and labels to compare them"),
  'run': ("it was scored against annotations, its reference run wasn't", "they were scored against annotations, their reference runs weren't",
          "Run the reference with the same annotations to compare them"),
  'reference': ("its reference run was scored against annotations, it wasn't", "their reference runs were scored against annotations, they weren't",
                "Run them with the same annotations as the reference to compare them"),
}


def used_by(run: Mapping) -> tuple | None:
  """What tells the annotations of a run from another's: (version, digest), None when it got none"""
  used = _used(run)
  return (used.get('version'), used.get('digest')) if used else None


def kind_of_change(change: Mapping[str, Any] | None) -> str:
  """changed (also when their region was redrawn: no change of annotations), asked, run, reference: the keys of NOT_COMPARED"""
  return (change or {}).get('only') or ('asked' if (change or {}).get('asked') else 'changed')
