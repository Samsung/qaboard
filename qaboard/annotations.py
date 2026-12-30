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

Only reads. To write them: the HTTP API, `/inputs/<id>/annotations`.
"""
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, Iterable, Iterator, List, Optional, Sequence, Set, Union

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
    # one's own sets, only by their name, and when no shared set has it: else the runs would depend on who starts the batch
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
