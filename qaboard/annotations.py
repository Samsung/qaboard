"""
Annotations from Python: the regions people marked on inputs, in sets (docs/design/annotations.md).

    import qaboard
    # like the items of a collection, one per region: a test set of what a set marks
    missed = qaboard.annotations.find("dana/missed", labels="car")
    qaboard.collections.create("street/missed-cars", missed)

    for item in qaboard.annotations.find("dana/missed"):
      item.absolute_path, item.annotation["labels"], [item.region[key] for key in "xywh"]
      # a region of a sound or a video is some time of it: item.region["start"], item.region["end"], in seconds

    # the ground truth of some images, from several sets
    truth = qaboard.annotations.find(["labels/*", "dana/missed"], inputs=["/mnt/data/street/0001.png", "/mnt/data/street/0002.png"])

    # the labels of a dataset, again each time they change: people's corrections in QA-Board stay
    qaboard.annotations.save("labels/road-users", {"/mnt/data/street/0001.png": [{"id": 17, "label": "car", "x": 10, "y": 20, "w": 64, "h": 48}]})
    qaboard.annotations.save("labels/road-users", qaboard.annotations.from_coco("labels.json", images="/mnt/data/street"))

From a terminal: `qa annotations import labels/road-users labels.json --images /mnt/data/street`.
"""
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, Iterable, Iterator, List, Mapping, Optional, Sequence, Set, Tuple, Union

import click

from .input_collections import CollectionError, CollectionInput, CollectionNotFound, _call, _input_from, current_project
from .run_annotations import asking

if TYPE_CHECKING:
  from .inputs import InputLike

# annotations per page, and inputs per request: at most 5,000 of each (backend/inputs/annotations.py MAX_ANNOTATIONS_FOUND, MAX_INPUTS_ASKED)
PAGE = 5000
CHUNK = 5000

Names = Union[str, Sequence[str], None]


def find(sets: Names = None, *, labels: Names = None, inputs: "Optional[Iterable[Union[InputLike, CollectionInput]]]" = None,
         database: Union[str, Path, None] = None, project: Optional[str] = None, server: Optional[str] = None, token: Optional[str] = None,
         _for_a_batch: bool = False) -> Iterator[CollectionInput]:
  """
  The regions people marked on the project's inputs: items like those of collections, by input, each with its `region`:
  {type: 'bbox', x, y, w, h} in the input's pixels, or {type: 'interval', start, end} in seconds of a sound or a video (with x, y, w, h
  when it's also a box in the picture), and its `annotation`: {id, set, labels, description, color, attributes, version, region}, like context.annotations in run().
  - `sets`: a set's name, a pattern like "noise/*", or a list of them. By default every set that you see from the project, but the archived.
  - `labels`: only the regions that have this label, or one of these.
  - `inputs`: only those of these files: paths, absolute or in `database`, (database, path) pairs, or items of qaboard.inputs.find()
    and collections. By default all the inputs of the project.
  - `project`: by default the project of the current directory's qaboard.yaml.
  A generator, with a request per 5,000 regions (and per 5,000 `inputs`). Raises CollectionNotFound when the project sees no set with one of the names.
  """
  project = project or current_project()
  if not project:
    raise CollectionError("Which project's inputs? qaboard.annotations.find(..., project=\"group/repo\"), or run from the folder of a project's qaboard.yaml.")
  query: Dict[str, Any] = {"project": project, "limit": PAGE}
  if sets is not None:
    query['sets'] = _names(sets)
  if labels is not None:
    query['labels'] = _names(labels)
  if _for_a_batch:
    # one's own sets, only by their name: else the runs would depend on who starts the batch
    query['personal_sets'] = 'named'
  if inputs is None:
    yield from _pages(query, project, server, token)
    return
  files = _files(inputs, database, project, server, token)
  # two names of a file can be in two requests
  seen: Set[Any] = set()
  for start in range(0, len(files), CHUNK):
    for item in _pages({**query, "inputs": files[start:start + CHUNK]}, project, server, token):
      if item.annotation and item.annotation['id'] not in seen:
        seen.add(item.annotation['id'])
        yield item


def _names(names: Union[str, Sequence[str]]) -> List[str]:
  return [names] if isinstance(names, str) else list(names)


def _files(inputs: "Iterable[Union[InputLike, CollectionInput]]", database: Union[str, Path, None], project: str, server: Optional[str], token: Optional[str]) -> List[Dict[str, str]]:
  """
  The files asked about. The server finds an absolute path in any absolute database. Runs of a project with a relative one (`database: data`) name its
  files in it: absolute paths in the repository, like context.input_path, are asked by that name too
  """
  files = [_file(item, database) for item in inputs]
  from .config import root_qatools
  if project != current_project() or not root_qatools:
    return files
  root = Path(root_qatools).resolve()
  ours = [path for file in files if file['database'].startswith('/') and (path := Path(file['database']) / file['path']).parent.resolve().is_relative_to(root)]
  if ours:
    from .inputs import _databases_of, _named_in
    databases = [(name, folder) for name, folder in _databases_of(project, server, token) if not Path(name).is_absolute()]
    files += [{"database": named[0], "path": named[1]} for path in ours if (named := _named_in(databases, path))]
  return files


def _file(item: "Union[InputLike, CollectionInput]", database: Union[str, Path, None]) -> Dict[str, str]:
  from .inputs import as_input
  if isinstance(item, dict) and item.keys() == {'database', 'path'}:
    return item  # as runs name it
  if isinstance(item, CollectionInput):
    return {"database": item.database, "path": item.path}
  named = as_input(item, database)
  return {"database": named['database'], "path": named['path']}


def _pages(query: Dict[str, Any], project: str, server: Optional[str], token: Optional[str]) -> Iterator[CollectionInput]:
  after, ask = None, asking.get()
  while True:
    body = {**query, **({"after": after} if after is not None else {})}
    if ask is not None:
      page = ask(body)
      if page.get('missing'):
        raise CollectionNotFound(f"No set of annotations {' nor '.join(repr(name) for name in page['missing'])} on the inputs of {project}.", ref=page['missing'][0], project=project, status=404)
    else:
      page, asked_server = _call(f"read the annotations of {project}", 'annotations/find', method='POST', json=body, project=project, server=server, token=token)
      if page.get('missing'):
        raise _no_such_set(page['missing'], project, asked_server, token)
      server = asked_server
    sets = {s['id']: s for s in page.get('sets') or []}
    inputs = {i['id']: i for i in page.get('inputs') or []}
    for annotation in page.get('annotations') or []:
      if annotation.get('region'):
        yield _item(annotation, sets[annotation['set_id']], inputs[annotation['input_id']])
    after = page.get('next')
    if after is None:
      return


def _item(annotation: Dict[str, Any], annotation_set: Dict[str, Any], of: Dict[str, Any]) -> CollectionInput:
  color = annotation.get('color') or annotation_set.get('color')
  # as collections keep it with a region (said_of_box in backend/inputs/annotations.py)
  said = {"id": annotation.get('public_id') or annotation['id'], "set": annotation_set['name'], "labels": list(annotation.get('labels') or []),
          **({"description": annotation['description']} if annotation.get('description') else {}), **({"color": color} if color else {}),
          **({"attributes": annotation['attributes']} if annotation.get('attributes') else {}), "version": annotation.get('version')}
  return _input_from({**of, "region": {**annotation['region'], "annotation": said}})


def _no_such_set(missing: List[str], project: str, server: str, token: Optional[str]) -> CollectionNotFound:
  answer, _ = _call(f"list the sets of annotations of {project}", 'annotation-sets', params={"project": project}, project=project, server=server, token=token)
  known = ', '.join(sorted({s['name'] for s in answer.get('sets') or []})[:20])
  return CollectionNotFound(f"No set of annotations {' nor '.join(repr(name) for name in missing)} on the inputs of {project}. {f'There are: {known}.' if known else 'There are none.'}",
                            ref=missing[0], project=project, status=404)


# save(): what a request has at most, whole inputs (backend/inputs/annotation_imports.py MAX_IMPORTED: 10,000 annotations, 5,000 inputs).
# Less than the server takes, for requests of some seconds
SAVED_ANNOTATIONS = 5000
SAVED_INPUTS = 2000
SAVED_SIZE = 5_000_000
MAX_SAVED = 10_000

BOX, TIMES = ('x', 'y', 'w', 'h'), ('start', 'end')
Annotations = Iterable[Mapping[str, Any]]


@dataclass
class Saved:
  """What save() did. Truthy when something changed"""
  set: str
  project: str
  # the set was made
  created: bool = False
  added: int = 0
  updated: int = 0
  deleted: int = 0
  unchanged: int = 0
  # changed or deleted by people in QA-Board since they were saved: left as they are
  kept: int = 0
  # not saved: {"input", "id", "index", "error"} of those the server refused, e.g. boxes that go out of their image
  refused: List[Dict[str, Any]] = field(default_factory=list)

  def __bool__(self) -> bool:
    return bool(self.created or self.added or self.updated or self.deleted)

  def __str__(self) -> str:
    counts = [f"{n:,} {what}" for n, what in ((self.added, 'added'), (self.updated, 'updated'), (self.deleted, 'deleted'), (self.unchanged, 'unchanged'),
                                               (self.kept, 'left as people changed them'), (len(self.refused), 'refused')) if n]
    return f"{self.set}: {', '.join(counts) or 'nothing to save'}"


def save(set: str, annotations: "Union[Mapping[Any, Annotations], Iterable[Tuple[Any, Annotations]]]", *, database: Union[str, Path, None] = None,
         method: str = 'import', description: Optional[str] = None, color: Optional[str] = None, kind: Optional[str] = None, others_can_edit: Optional[bool] = None,
         project: Optional[str] = None, server: Optional[str] = None, token: Optional[str] = None) -> Saved:
  """
  Saves the annotations of many inputs in a set: labels, detections, what a script found. Again when they change:

      saved = qaboard.annotations.save("labels/road-users", {
        "/mnt/data/street/0001.png": [{"id": 17, "label": "car", "x": 10, "y": 20, "w": 64, "h": 48}],
        "/mnt/data/street/0002.png": [],
      })
      print(saved, saved.refused)

  `annotations`: {input: all its annotations}, or (input, annotations) pairs, e.g. from a generator. An input is a path, absolute or in
  `database`, a (database, path) pair, or an item of qaboard.inputs.find() and collections. Files QA-Board doesn't know are added to the project's inputs.
  Each annotation has:
  - `x`, `y`, `w`, `h` in the input's pixels, or `start`, `end` in seconds of a sound or a video, or both. Or `region`, like find()'s items.
  - `label`, or `labels`, the main one first. And maybe `description`, `color`, `attributes` ({name: any JSON value}).
  - `id`: what your file calls it, unique for its input. Without it, one that moves or is relabeled is another one: the old one is deleted.
  For each input given, those saved before that aren't there anymore are deleted: give an empty list to delete them all. Inputs that aren't
  given stay as they are. So does all that people drew, changed or deleted in QA-Board: save() only changes what it saved, as it left it.
  Those that aren't valid are in `refused`, the others are saved.
  `set`: its name, unique on the server. Made if there's none, with `description`, `color`, `kind` (who sees it: "everyone", the default, "project" or
  "personal") and `others_can_edit`: later, change them in QA-Board. `method`: how they were made, "import", "script" or "model:<name>".
  """
  project = project or current_project()
  if not project:
    raise CollectionError(f"In which project? qaboard.annotations.save({set!r}, ..., project=\"group/repo\"), or run from the folder of a project's qaboard.yaml.")
  settings = {name: value for name, value in (('description', description), ('color', color), ('kind', kind), ('others_can_edit', others_can_edit)) if value is not None}
  saved = Saved(set=set, project=project)
  pairs = annotations.items() if isinstance(annotations, Mapping) else annotations
  done: Dict[Any, Any] = {}
  for chunk in _saved_chunks(pairs):
    files = [item for item, _ in chunk]
    ids = _ids_of(files, database, project, server, token)
    for input_id, item in zip(ids, files, strict=True):
      if input_id in done:
        # the second would delete what the first saved
        raise CollectionError(f"{_name_of(item)} is there twice ({_name_of(done[input_id])}): give all the annotations of an input together.", project=project)
      done[input_id] = item
    asked = [{"input": input_id, "annotations": of_input} for input_id, (_, of_input) in zip(ids, chunk, strict=True)]
    answer, server = _call(f"save annotations in {set}", 'annotations/import', method='POST', json={"project": project, "set": set, "method": method, "inputs": asked, **settings},
                           project=project, server=server, token=token)
    saved.set = (answer.get('set') or {}).get('name') or set
    saved.created = saved.created or bool(answer.get('created'))
    for name in ('added', 'updated', 'deleted', 'unchanged', 'kept'):
      setattr(saved, name, getattr(saved, name) + int(answer.get(name) or 0))
    saved.refused.extend({**refused, "input": _name_of(done.get(refused.get('input'), refused.get('input')))} for refused in answer.get('refused') or [])
  return saved


def _name_of(item: Any) -> str:
  if isinstance(item, CollectionInput):
    return str(item.absolute_path)
  return '/'.join(str(part) for part in item) if isinstance(item, tuple) else str(item)


def _ids_of(files: List[Any], database: Union[str, Path, None], project: str, server: Optional[str], token: Optional[str]) -> List[Any]:
  """Their ids in QA-Board: files it doesn't know are added to the project's inputs"""
  from . import inputs
  ids = [item.id if isinstance(item, CollectionInput) else None for item in files]
  unknown = [i for i, input_id in enumerate(ids) if input_id is None]
  if unknown:
    named = [(item.database, item.path) if isinstance(item, CollectionInput) else item for item in (files[i] for i in unknown)]
    for i, added in zip(unknown, inputs.add(named, database=database, project=project, server=server, token=token), strict=True):
      ids[i] = added.id
  return ids


def _saved_chunks(pairs: Iterable[Tuple[Any, Annotations]]) -> Iterator[List[Tuple[Any, List[Dict[str, Any]]]]]:
  """The inputs of each request: all the annotations of an input are in the same"""
  chunk: List[Tuple[Any, List[Dict[str, Any]]]] = []
  count = size = 0
  for item, annotations in pairs:
    of_input = [_to_send(annotation, item) for annotation in annotations]
    if len(of_input) > MAX_SAVED:
      raise CollectionError(f"{_name_of(item)} has {len(of_input):,} annotations: an input has at most {MAX_SAVED:,} per set.")
    of_input_size = len(json.dumps(of_input, default=str))
    if chunk and (len(chunk) >= SAVED_INPUTS or count + len(of_input) > SAVED_ANNOTATIONS or size + of_input_size > SAVED_SIZE):
      yield chunk
      chunk, count, size = [], 0, 0
    chunk.append((item, of_input))
    count, size = count + len(of_input), size + of_input_size
  if chunk:
    yield chunk


def _number(value: Any) -> Any:
  """numpy's numbers as Python's, for JSON"""
  return value.item() if hasattr(value, 'item') and not isinstance(value, (int, float)) else value


def _to_send(annotation: Mapping[str, Any], item: Any) -> Dict[str, Any]:
  """As the server reads it: {id, region, labels, description, color, attributes}"""
  known = {'id', 'region', *BOX, *TIMES, 'label', 'labels', 'description', 'color', 'attributes'}
  if not isinstance(annotation, Mapping) or (unknown := [str(key) for key in annotation if key not in known]):
    what = f"unknown {', '.join(unknown[:5])}" if isinstance(annotation, Mapping) else repr(annotation)[:80]
    raise CollectionError(f"An annotation of {_name_of(item)} can't be saved: {what}. They're like {{\"x\": 10, \"y\": 20, \"w\": 64, \"h\": 48, \"label\": \"car\", \"id\": 17}}; what else you know of them goes in `attributes`.")
  if 'label' in annotation and 'labels' in annotation:
    raise CollectionError(f"An annotation of {_name_of(item)} has both `label` and `labels`: give one of them, `labels` has the main one first.")
  region = {key: _number(value) for key, value in (annotation.get('region') or {}).items() if key != 'annotation'}
  region.update({key: _number(annotation[key]) for key in (*BOX, *TIMES) if annotation.get(key) is not None})
  region.setdefault('type', 'interval' if 'start' in region else 'bbox')
  labels = [annotation['label']] if annotation.get('label') is not None else annotation.get('labels')
  sent = {'id': _number(annotation.get('id')), 'region': region, 'labels': [labels] if isinstance(labels, str) else list(labels or []),
          **{key: annotation[key] for key in ('description', 'color', 'attributes') if annotation.get(key)}}
  return {key: value for key, value in sent.items() if value is not None}


def from_coco(file: Union[str, Path, Dict[str, Any]], images: Union[str, Path, Callable[[Dict[str, Any]], Any], None] = None) -> "Iterator[Tuple[Any, List[Dict[str, Any]]]]":
  """
  The boxes of a COCO file, for save(): qaboard.annotations.save("labels/road-users", qaboard.annotations.from_coco("labels.json", images="/mnt/data/street")).
  `file`: its path, or what's in it. `images`: the folder its `file_name`s are in, by default the file's own; or a function that gives an image's input from
  its entry in the file, e.g. `lambda image: ("s3://bucket", image["file_name"])`.
  Each image comes with its boxes, also those without any: boxes the file doesn't have anymore are deleted. Labeled with their category; `iscrowd`, `score` and
  `attributes` (CVAT's exports) are kept in their attributes. Not their segmentation nor their keypoints: QA-Board has boxes.
  A box that goes out of its image by less than a pixel is cut to it.
  """
  if isinstance(file, (str, Path)):
    folder: Union[str, Path] = Path(file).resolve().parent
    name = str(file)
    with open(file, encoding='utf-8') as f:
      coco = json.load(f)
  else:
    folder, name, coco = '', "This", file
  if not isinstance(coco, dict) or not isinstance(coco.get('images'), list) or not isinstance(coco.get('annotations'), list):
    raise CollectionError(f"{name} isn't a COCO file of labels: it must have `images`, `annotations` and `categories`."
                          + (" It looks like a file of results: put its list in `annotations`, next to the `images` and `categories` of the labels." if isinstance(coco, list) else ""))
  if images is None:
    images = folder
  categories = {category['id']: category['name'] for category in coco.get('categories') or []}
  of_image: Dict[Any, List[Dict[str, Any]]] = {image['id']: [] for image in coco['images']}
  sizes = {image['id']: (image.get('width'), image.get('height')) for image in coco['images']}
  for annotation in coco['annotations']:
    if annotation.get('image_id') not in of_image:
      raise CollectionError(f"{name}: the annotation {annotation.get('id')} is about the image {annotation.get('image_id')}, that isn't in `images`.")
    if not annotation.get('bbox'):
      continue  # a caption
    if annotation.get('category_id') not in categories:
      raise CollectionError(f"{name}: the annotation {annotation.get('id')} has the category {annotation.get('category_id')}, that isn't in `categories`.")
    attributes = {**(annotation.get('attributes') or {}), **({'iscrowd': True} if annotation.get('iscrowd') else {}),
                  **({'score': annotation['score']} if annotation.get('score') is not None else {})}
    of_image[annotation['image_id']].append({
      **({'id': annotation['id']} if annotation.get('id') is not None else {}), **_inside(annotation['bbox'], *sizes[annotation['image_id']]),
      'label': categories[annotation['category_id']], **({'attributes': attributes} if attributes else {}),
    })
  for image in coco['images']:
    yield images(image) if callable(images) else (Path(images) / image['file_name']).as_posix(), of_image[image['id']]


def _inside(bbox: Sequence[float], width: Optional[float], height: Optional[float]) -> Dict[str, float]:
  """A COCO box cut to its image when it goes out by less than a pixel: how tools round, not a mistake"""
  box = {}
  for start, length, value, extent, size in (('x', 'w', bbox[0], bbox[2], width), ('y', 'h', bbox[1], bbox[3], height)):
    first, last = value, value + extent
    if -1 < first < 0:
      first = 0
    if size and size < last < size + 1:
      last = size
    box[start], box[length] = first, extent if (first, last) == (value, value + extent) else last - first
  return box


@click.group(name='annotations')
def annotations():
  """The regions people and tools marked on inputs, in QA-Board."""
  pass


@annotations.command(name='import')
@click.argument('set_name', metavar='SET')
@click.argument('file', type=click.Path(exists=True, dir_okay=False))
@click.option('--images', default=None, help="The folder of the file's images. Default: the file's own folder.")
@click.option('--project', default=None, help="Default: the project of the current qaboard.yaml.")
@click.option('--kind', type=click.Choice(['everyone', 'project', 'personal']), default=None, help="Who sees the set, when it's made. Default: everyone.")
def import_command(set_name, file, images, project, kind):
  """
  Save the boxes of a COCO file in a set of annotations, made if there's none: `qa annotations import labels/road-users labels.json --images /mnt/data/street`.
  Run it again when the file changes: boxes are added, updated and deleted to follow it, except what people changed in QA-Board. For
  other formats: qaboard.annotations.save().
  """
  project = project or current_project()
  if not project:
    raise click.UsageError("In which project? Give --project, or run from the folder of a project's qaboard.yaml.")
  try:
    saved = save(set_name, from_coco(file, images), project=project, kind=kind)
  except (CollectionError, ValueError, KeyError) as e:
    raise click.ClickException(f"{file} isn't a COCO file: {e!r}" if not isinstance(e, CollectionError) else str(e))
  for refused in saved.refused[:20]:
    which = refused.get('id') or f"number {refused['index'] + 1}"
    click.secho(f"{refused['input']}, annotation {which}: {refused['error']}", fg='yellow', err=True)
  if len(saved.refused) > 20:
    click.secho(f"...and {len(saved.refused) - 20:,} more", fg='yellow', err=True)
  click.secho(str(saved), fg='green' if not saved.refused else 'yellow', err=True)
  if saved.refused:
    raise SystemExit(1)
