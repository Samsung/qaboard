"""
Collections: named, versioned lists of inputs saved in QA-Board (docs/design/inputs-and-collections.md).

    import qaboard
    collection = qaboard.collections.get("night/hard-cases@2")
    for item in collection:
      item.path           # relative to item.database
      item.absolute_path  # database / path, as this machine sees it
      item.metadata       # what QA-Board knows about the input

    # save any list of inputs: found with qaboard.inputs.find(), registered with qaboard.inputs.add(), or another collection's
    night = qaboard.inputs.find(only={"iso": ">=800"})
    collection = qaboard.collections.create("night/all", night)
    collection = collection.save(list(collection)[:100], notes="The first 100")   # version 2; crops keep their region
    qaboard.collections.list()

Batches run on collections with their `collections` key, next to `inputs` (qaboard/iterators.py):

    hard-cases:
      collections: [night/hard-cases@2]

The server resolves references (GET /api/v1/collections/resolve): `name` (the latest version), `name@3`,
`name@latest`, or `project:name@3` for a collection of another project. Without an explicit project, a name
resolves to the project's collection, else to the nearest ancestor project's.

Requests go to the server `qa` sends results to, with the token it uses (qaboard/credentials.py). Importing this
module reads neither qaboard.yaml nor git: only get() without `project` does, to know the current project.
"""
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple, Union, cast

import click

from .conventions import is_id
from .matching import is_region, region_words


class CollectionError(click.ClickException, ValueError):
  """We could not get a collection: the message says why, and what to do. `qa` prints "Error: <message>"."""
  def __init__(self, message: str, ref: Optional[str] = None, project: Optional[str] = None, status: Optional[int] = None):
    super().__init__(message)
    self.ref = ref
    self.project = project
    self.status = status
    # the server's answer, when it refused
    self.body: dict = {}


class CollectionNotFound(CollectionError):
  """The server doesn't know the collection, or the version, from this project."""


@dataclass(frozen=True, eq=False)
class CollectionInput:
  """
  An input of a collection: `for item in collection: item.path`.
  An object, not a tuple, so that it can say more about the input as collections do (per-input options, regions).
  `data`: the input's data in the collection ({} when there is none), `region`: the region of the input it is about,
  if any (None: the whole input), and `annotation` what people said of it, when they drew it: {id, set, labels, description, color, attributes,
  version, region}, as when the collection was saved. The same as context.annotation in run(). `metadata`: what QA-Board knows about the input, from runs or from who added it
  ({} when it has none, or when the server wasn't asked: `get(ref, metadata=False)`, `inputs.add()`).
  `database` and `path` are the input's identity, as QA-Board stores them; `absolute_path` is where this machine
  finds the file.
  """
  id: Optional[Union[int, str]]
  database: str
  path: str
  data: Dict[str, Any] = field(default_factory=dict)
  region: Optional[Any] = None
  annotation: Optional[Dict[str, Any]] = None
  metadata: Dict[str, Any] = field(default_factory=dict)

  def _which(self) -> tuple:
    region = json.dumps(self.region, sort_keys=True, default=str) if self.region is not None else None
    return self.id, self.database, self.path, region, (self.annotation or {}).get('id')

  def __eq__(self, other) -> bool:
    """The same input, and the same region of it: two crops of an image are two items. Not what's said of it"""
    return self._which() == other._which() if isinstance(other, CollectionInput) else NotImplemented

  def __hash__(self) -> int:
    return hash(self._which())

  @property
  def absolute_path(self) -> Path:
    """database / path for this platform: on Windows, through the site's path mappings (QABOARD_PATH_MAPPINGS). A relative database is in the repository"""
    path = platform_path(self.database, self.path)
    from .config import root_qatools
    return path if path.is_absolute() or not root_qatools or '://' in self.database else Path(root_qatools) / path

  @property
  def sidecars(self) -> List[Path]:
    """The files that come with the input: `0001.metadata.yaml`, a site's `0001.imgprops`... (see sidecars())"""
    return sidecars(self.absolute_path)


def platform_path(database: str, path: str, windows: Optional[bool] = None) -> Path:
  """
  Where this machine finds database/path. Inputs are stored as runs send them, usually Linux paths: on Windows
  (`windows`, by default this platform), absolute ones go through the site's path mappings, like the rest of `qa`
  (qaboard/compat.py linux_to_windows: /mnt/data/a.raw => \\\\server\\share\\a.raw).
  """
  import os
  joined = Path(database) / path
  windows = os.name == 'nt' if windows is None else windows
  if not windows or not str(database).startswith('/'):
    return joined
  from pathlib import PurePosixPath, PureWindowsPath
  from .compat import linux_to_windows
  mapped = linux_to_windows((PurePosixPath(database) / path).as_posix())
  return Path(mapped) if os.name == 'nt' else cast(Path, PureWindowsPath(mapped))


# The files that come with inputs: patterns relative to the input's folder, by the input's suffix ("*": all inputs).
# `{stem}` is the input's name without its suffix, `{name}` its name. Glob characters (* ? [) are allowed, but each
# pattern with them lists a folder: prefer exact names, they cost one stat each.
DEFAULT_SIDECARS: Dict[str, List[str]] = {"*": ["{stem}.metadata.yaml", "{stem}.yaml"]}


def sidecar_rules() -> Dict[str, List[str]]:
  """
  DEFAULT_SIDECARS, with a site's rules: QABOARD_INPUT_SIDECARS (environment, or the site package's defaults,
  qaboard/site_config.py), as JSON or YAML, e.g. {".raw": ["{stem}.imgprops", "{stem}/{stem}.cde"]}. A suffix's
  patterns add to "*"'s; a site's "*" replaces the default one.
  The server and `qa` read the same setting: give it to both (the site package does).
  """
  from .site_config import site_config
  value = site_config('QABOARD_INPUT_SIDECARS')
  rules = {k: list(v) for k, v in DEFAULT_SIDECARS.items()}
  if not value:
    return rules
  try:
    import yaml
    site = yaml.safe_load(value) if isinstance(value, str) else value
    if not isinstance(site, dict):
      raise ValueError("expected a mapping of suffixes to lists of patterns")
    for suffix, patterns in site.items():
      patterns = [patterns] if isinstance(patterns, str) else list(patterns or [])
      key = '*' if suffix == '*' else ('.' + str(suffix).lstrip('.')).lower()
      rules[key] = [str(p) for p in patterns]
  except Exception as e:
    import sys
    print(f"WARNING: QABOARD_INPUT_SIDECARS is not usable ({e}): only the default sidecars are found.", file=sys.stderr)
  return rules


def sidecars(path: Path, limit: Optional[int] = None, rules: Optional[Dict[str, List[str]]] = None) -> List[Path]:
  """
  The files that come with an input, by the sidecar rules (sidecar_rules()): `0001.raw` has `0001.metadata.yaml` and,
  with a site's rules, `0001.imgprops` or `0001/0001.cde`. Existing files only, in the rules' order, at most `limit`.
  Nothing is stored: they're found where they are, when asked. The web app lists the same (GET /inputs/<id>).
  """
  import glob
  path = Path(path)
  rules = sidecar_rules() if rules is None else rules
  patterns = [*rules.get('*', []), *rules.get(path.suffix.lower(), [])] if path.suffix else list(rules.get('*', []))
  found: List[Path] = []
  for pattern in patterns:
    if limit is not None and len(found) >= limit:
      break
    try:
      if any(c in pattern for c in '*?['):
        relative = pattern.format(stem=glob.escape(path.stem), name=glob.escape(path.name))
        candidates = sorted(path.parent.glob(relative))
      else:
        candidates = [path.parent / pattern.format(stem=path.stem, name=path.name)]
      for candidate in candidates:
        if candidate != path and candidate not in found and candidate.is_file():
          found.append(candidate)
    except (OSError, KeyError, IndexError, ValueError):
      continue
  return found[:limit]


@dataclass
class Collection:
  """
  A version of a collection, as the server resolved a reference.
  `project` is the project that owns the collection (maybe an ancestor of the one asked from), `ref` the reference
  that was asked for, `name` and `version` what it resolved to.
  """
  ref: str
  project: Optional[str]
  name: str
  version: int
  inputs: List[CollectionInput] = field(default_factory=list)
  id: Optional[Union[int, str]] = None
  # what URLs name it by (servers before public ids, and collections from before them, have none): docs/design/public-ids.md
  public_id: Optional[str] = None

  @property
  def pinned_ref(self) -> str:
    """A reference to this exact version, e.g. "night/hard-cases@2", for reproducible batches"""
    return f"{self.name}@{self.version}"

  def __len__(self) -> int:
    return len(self.inputs)

  def __iter__(self) -> Iterator[CollectionInput]:
    return iter(self.inputs)

  def to_dict(self) -> Dict[str, Any]:
    return {
      "id": self.id, **({"public_id": self.public_id} if self.public_id else {}), "ref": self.ref, "project": self.project, "name": self.name, "version": self.version,
      "inputs": [_input_dict(i) for i in self.inputs],
    }

  def save(self, inputs: Iterable[Any], *, notes: Optional[str] = None, server: Optional[str] = None, token: Optional[str] = None) -> "Collection":
    """
    Saves `inputs` as the collection's next version, and returns it: `collection.save([*collection, *more], notes="...")`.
    `inputs`: the whole new list (see create()). This version stays as it is. Raises CollectionError when someone
    saved a version after this one: get the collection again, and apply your changes to it.
    """
    return save(self, inputs, notes=notes, server=server, token=token)


def _input_dict(i: CollectionInput) -> Dict[str, Any]:
  """{id, database, path}, with data, region and metadata only when they are set: `qa collections show --json` prints it"""
  return {"id": i.id, "database": i.database, "path": i.path, **({"data": i.data} if i.data else {}),
          **({"region": _sent_region(i)} if i.region is not None else {}), **({"metadata": i.metadata} if i.metadata else {})}


def _sent_region(i: CollectionInput) -> Any:
  """A region as the API has it, with its annotation in it"""
  if not i.annotation or not isinstance(i.region, dict):
    return i.region
  return {**i.region, "annotation": {key: value for key, value in i.annotation.items() if key != 'region'}}


def _input_from(i: Dict[str, Any]) -> CollectionInput:
  """A CollectionInput from {id, database, path, data?, region?}, as the server answers (or Collection.to_dict wrote)"""
  data, metadata, region, annotation = i.get('data'), i.get('metadata'), i.get('region'), None
  if isinstance(region, dict):
    said = region.get('annotation')
    region = {key: value for key, value in region.items() if key != 'annotation'}
    if isinstance(said, dict) and said.get('id') is not None:
      annotation = {"labels": [], **said, "region": region}
  return CollectionInput(id=_int_or_none(i.get('id')), database=str(i.get('database') or '.'), path=str(i['path']),
                         data=dict(data) if isinstance(data, dict) else {}, region=region, annotation=annotation,
                         metadata=dict(metadata) if isinstance(metadata, dict) else {})


# The server lists the runs of batches with the project's code in a `qa batch --list` it starts, without a token to
# ask it for collections: it resolves those of the batch files first, and gives them in this file (backend/api/tuning.py).
# JSON: {"collections": {"<ref as written>": Collection.to_dict() | {"error": message, "status": 404}}}
RESOLVED_COLLECTIONS_ENV = 'QABOARD_RESOLVED_COLLECTIONS'


def resolver_from_file(path: str):
  """A resolver (ref, project) -> Collection for qaboard.iterators, that only reads the server's file: never the network"""
  problem: Optional[str] = None
  try:
    with open(path, encoding='utf-8') as f:
      resolved = json.load(f).get('collections') or {}
  except (OSError, ValueError, AttributeError) as e:
    resolved, problem = {}, str(e)

  def resolve(ref: str, project: Optional[str] = None) -> Collection:
    found = resolved.get(ref.strip())
    if found is None:
      raise CollectionError(
        f"QA-Board lists this batch with the project's code, and couldn't resolve the collection {ref!r} for it"
        f"{f' ({problem})' if problem else ''}: it only resolves the `collections` written in the batch files. "
        "Write it in the batch's `collections` in a batch file, or start the batch from the CLI.", ref=ref, project=project)
    if 'error' in found:
      status = found.get('status')
      raise (CollectionNotFound if status == 404 else CollectionError)(str(found['error']), ref=ref, project=project, status=status)
    return Collection(
      ref=ref, project=found.get('project'), name=str(found.get('name') or ''), version=int(found['version']), id=found.get('id'),
      public_id=_str_or_none(found.get('public_id')),
      inputs=[_input_from(i) for i in found.get('inputs') or [] if isinstance(i, dict) and 'path' in i],
    )
  return resolve


# project:name@version, the project and the version optional
_REF = re.compile(r'^(?:(?P<project>[^:@]+):)?(?P<name>[^:@]+)(?:@(?P<version>[^:@]*))?$')


def parse_ref(ref: str) -> Tuple[Optional[str], str, Optional[int]]:
  """
  ("project" or None, "name", version or None for the latest) from a reference like `a/b:night/hard@2`.
  Only checks the shape: the server normalizes names.
  """
  match = _REF.match(ref.strip()) if isinstance(ref, str) else None
  if not match or not match.group('name').strip():
    raise CollectionError(f'Invalid collection reference {ref!r}: write "name", "name@3", "name@latest" or "project:name@3".', ref=str(ref))
  version_str = match.group('version')
  version: Optional[int] = None
  if version_str is not None and version_str != 'latest':
    if not version_str.isdigit() or int(version_str) < 1:
      raise CollectionError(f'Invalid version in the collection reference {ref!r}: write "@3" for version 3, or "@latest".', ref=ref)
    version = int(version_str)
  project = match.group('project').strip() if match.group('project') else None
  return project, match.group('name').strip(), version


def current_project() -> Optional[str]:
  """The id of the (sub)project of the current directory's qaboard.yaml, e.g. "group/repo/subproject", like `qa` uses."""
  from .config import project
  return Path(project).as_posix() if project else None


def get(ref: str, project: Optional[str] = None, *, metadata: bool = True, server: Optional[str] = None, token: Optional[str] = None) -> Collection:
  """
  The inputs of a collection, from QA-Board: `get("night/hard-cases@2")`.
  `ref`: `name` (the latest version), `name@3`, `name@latest`, or `project:name@3`.
  `metadata`: also ask for the inputs' metadata (`item.metadata`). False: a smaller answer, for big collections.
  `project`: the project to resolve the name from. By default the project the reference names (`a/b:night@2`), else
  the project of the current directory's qaboard.yaml.
  `server`/`token`: by default those `qa` uses.
  Raises CollectionNotFound when there is no such collection or version, CollectionError for other problems.
  """
  ref_project, name, pinned_version = parse_ref(ref)
  ref = ref.strip()
  if project is None:
    # `a/b:night@2` says where it is: no need for a qaboard.yaml (nor to read it)
    project = ref_project or current_project()
  if not project:
    raise CollectionError(f"To find the collection {ref!r}, give the project: qaboard.collections.get({ref!r}, project=\"group/repo\"), "
                          "or run from the folder of a project's qaboard.yaml.", ref=ref)
  from .credentials import default_server
  from .results import _request, ResultsError
  server = (server or default_server()[0]).rstrip('/')
  try:
    data = _request(server, 'collections/resolve', {"project": project, "ref": ref, **({"metadata": "1"} if metadata else {})}, token)
  except ResultsError as e:
    if e.status == 404:
      error = e.body.get('error') if isinstance(e.body, dict) else None
      raise CollectionNotFound(
        f"No collection {ref!r} for the project {project}{f' ({error})' if error else ''}. "
        f"Check its name and version on the project's Collections in QA-Board ({server}): "
        "collections belong to a project or to one of its ancestors.", ref=ref, project=project, status=404) from None
    if e.status is None:
      from .credentials import describe_network_error
      reason = describe_network_error(e.__cause__) if isinstance(e.__cause__, Exception) else str(e)
      raise CollectionError(
        f"Could not reach QA-Board at {server} to resolve the collection {ref!r}: {reason}. Collections are resolved by "
        "the server: check that it is up and that QABOARD_URL (or QABOARD_HOST) points to it.", ref=ref, project=project) from None
    raise CollectionError(f"QA-Board could not resolve the collection {ref!r} for the project {project}: {e}", ref=ref, project=project, status=e.status) from None
  collection = from_api(data, ref=ref, project=project)
  if pinned_version is not None and collection.version != pinned_version:
    raise CollectionError(f"Asked for {ref!r} but QA-Board answered version {collection.version}.", ref=ref, project=project)
  if not collection.name:
    collection.name = name
  return collection


def _str_or_none(value: Any) -> Optional[str]:
  return value if isinstance(value, str) and value else None


def _int_or_none(value: Any) -> Optional[int]:
  try:
    return int(value)
  except (TypeError, ValueError):
    return None


def from_api(data: Dict[str, Any], ref: str, project: Optional[str] = None) -> Collection:
  """
  A Collection from GET /collections/resolve: {collection, version, project, inputs: [{id, database, path, data?, region?}]}.
  `collection` is the Collection object (or its name), `version` the version number (or its object).
  """
  if not isinstance(data, dict):
    raise CollectionError(f"Unexpected answer from QA-Board when resolving the collection {ref!r}: {str(data)[:200]}", ref=ref, project=project)
  described = data.get('collection')
  collection = described if isinstance(described, dict) else {}
  name = collection.get('name') or (described if isinstance(described, str) else None) or data.get('name') or ''
  version = data.get('version')
  if isinstance(version, dict):
    version = version.get('version')
  version_number = _int_or_none(version)
  if version_number is None:
    raise CollectionError(f"Unexpected answer from QA-Board when resolving the collection {ref!r}: no version.", ref=ref, project=project)
  inputs = []
  for i in data.get('inputs') or []:
    if not isinstance(i, dict) or 'path' not in i:
      continue
    inputs.append(_input_from(i))
  return Collection(
    ref=ref,
    project=data.get('project') or collection.get('project') or project,
    name=str(name),
    version=version_number,
    inputs=inputs,
    id=_int_or_none(collection.get('id')),
    public_id=_str_or_none(collection.get('public_id')),
  )


def members_of(inputs: Iterable[Any]) -> List[Union[int, str, Dict[str, Any]]]:
  """
  What the server saves, from inputs given as objects with an `id` (items of a collection, of qaboard.inputs.find() or
  .add()), {"id": ...} mappings, or ids: their ids, and {input, region} for those about a region of the input (crops).
  Collections list inputs QA-Board knows: paths are added first.
  """
  members: List[Union[int, str, Dict[str, Any]]] = []
  for item in inputs:
    # integer ids, or public ids from servers that hide integer ids
    get_ = item.get if isinstance(item, dict) else lambda name, item=item: getattr(item, name, None)
    value = item if is_id(item) else get_('id')
    if not is_id(value):
      raise CollectionError(
        f"Collections list inputs QA-Board knows, by id: {item!r} has none. Give items of a collection, of "
        "qaboard.inputs.find(), or of qaboard.inputs.add(paths, database=...), which adds paths and returns their inputs.")
    region = None if is_id(item) else _sent_region(item) if isinstance(item, CollectionInput) else get_('region')
    members.append({"input": value, "region": region} if region else cast(Union[int, str], value))
  return members


def _call(what: str, path: str, *, params: Optional[Dict[str, Any]] = None, method: str = 'GET', json: Optional[Dict[str, Any]] = None,
          project: Optional[str] = None, server: Optional[str] = None, token: Optional[str] = None) -> Tuple[Dict[str, Any], str]:
  """(the server's answer, the server), or a CollectionError that says `what` we could not do. 409s are raised with their body."""
  from .credentials import default_server
  from .results import _request, ResultsError
  server = (server or default_server()[0]).rstrip('/')
  try:
    return _request(server, path, params, token, method=method, json=json), server
  except ResultsError as e:
    if e.status is None:
      from .credentials import describe_network_error
      reason = describe_network_error(e.__cause__) if isinstance(e.__cause__, Exception) else str(e)
      raise CollectionError(f"Could not reach QA-Board at {server} to {what}: {reason}.", project=project) from None
    error = e.body.get('error') if isinstance(e.body, dict) else None
    failure = (CollectionNotFound if e.status == 404 else CollectionError)(f"QA-Board could not {what}: {error or e}", project=project, status=e.status)
    failure.body = e.body if isinstance(e.body, dict) else {}
    raise failure from None


def create(name: str, inputs: Iterable[Any], *, description: Optional[str] = None, notes: Optional[str] = None, shared: bool = False,
           project: Optional[str] = None, server: Optional[str] = None, token: Optional[str] = None) -> Collection:
  """
  Saves inputs as a new collection of the project, and returns its version 1:
  `create("night/hard-cases", qaboard.inputs.find(only={"iso": ">=800"}))`.
  `inputs`: items of a collection, of qaboard.inputs.find() or .add(), or their ids, in the order to keep.
  `shared`: False (default), yours only, like collections saved in the web app; True, everyone's on the project
  (needs the developer role). `notes`: how the inputs were chosen, kept with the version.
  Raises CollectionError when the name is taken (`.status == 409`): save a version of that collection instead.
  """
  project = project or current_project()
  if not project:
    raise CollectionError(f"In which project? qaboard.collections.create({name!r}, inputs, project=\"group/repo\"), "
                          "or run from the folder of a project's qaboard.yaml.")
  body = {"project": project, "name": name, "inputs": members_of(inputs), "shared": bool(shared),
          **({"description": description} if description else {}), **({"notes": notes} if notes else {})}
  created, server = _call(f"create the collection {name!r} in {project}", 'collections', method='POST', json=body, project=project, server=server, token=token)
  return get(f"{created.get('project') or project}:{created.get('name') or name}@1", project=project, server=server, token=token)


def save(collection: Union[Collection, str], inputs: Iterable[Any], *, notes: Optional[str] = None, project: Optional[str] = None,
         server: Optional[str] = None, token: Optional[str] = None) -> Collection:
  """
  Saves `inputs` as the next version of a collection, and returns it. `collection`: a Collection from get() (its
  version must be the latest: nobody's changes are lost), or a reference like "night/hard-cases", whose latest
  version is replaced whatever it is. `inputs`: the whole new list, see create().
  """
  if isinstance(collection, str):
    collection = get(collection, project=project, metadata=False, server=server, token=token)
  if collection.id is None:
    raise CollectionError(f"Can't save a version of {collection.ref!r}: the server didn't say which collection it is.", ref=collection.ref)
  body = {"inputs": members_of(inputs), "base_version": collection.version, **({"notes": notes} if notes else {})}
  try:
    saved, server = _call(f"save a version of {collection.name!r}", f"collections/{collection.public_id or collection.id}/versions", method='POST', json=body,
                          project=collection.project, server=server, token=token)
  except CollectionError as e:
    if e.status == 409:
      latest = getattr(e, 'body', {}).get('latest_version')
      raise CollectionError(
        f"{collection.name} has a newer version{f' ({latest})' if latest else ''} than the one you changed ({collection.version}): "
        "get the collection again, and apply your changes to it.", ref=collection.ref, project=collection.project, status=409) from None
    raise
  version = saved.get('version')
  number = _int_or_none(version.get('version') if isinstance(version, dict) else version) or collection.version + 1
  owner = f"{collection.project}:" if collection.project else ""
  return get(f"{owner}{collection.name}@{number}", project=project or collection.project, server=server, token=token)


@dataclass(frozen=True)
class CollectionInfo:
  """A collection in a list: what it is, not its inputs (`qaboard.collections.get(info.ref)` gives them)"""
  id: Union[int, str]
  project: str
  name: str
  ref: str
  latest_version: int
  size: Optional[int] = None
  description: Optional[str] = None
  shared: bool = True
  archived: bool = False
  public_id: Optional[str] = None


def list_collections(project: Optional[str] = None, *, archived: bool = False, server: Optional[str] = None, token: Optional[str] = None) -> List[CollectionInfo]:
  """
  The collections the project can use: its own and its parent projects', the shared ones and yours.
  `archived`: also the archived ones. `info.ref` is what get() and batches take.
  """
  project = project or current_project()
  if not project:
    raise CollectionError("Which project's collections? qaboard.collections.list(project=\"group/repo\"), or run from the folder of a project's qaboard.yaml.")
  answer, _ = _call(f"list the collections of {project}", 'collections', params={"project": project, **({"archived": "1"} if archived else {})},
                    project=project, server=server, token=token)
  return [
    CollectionInfo(id=c['id'] if is_id(c['id']) else int(c['id']), project=str(c.get('project') or project), name=str(c['name']), ref=str(c.get('ref') or c['name']),
                   latest_version=int(c.get('latest_version') or 1), size=_int_or_none(c.get('size')), description=c.get('description') or None,
                   shared=c.get('shared') is not False, archived=bool(c.get('archived')),
                   public_id=_str_or_none(c.get('public_id')))
    for c in answer.get('collections') or [] if isinstance(c, dict) and 'id' in c and 'name' in c
  ]


def __getattr__(name: str) -> Any:
  # qaboard.collections.list(): not a `def list` here, it would replace the builtin for this module's own code
  if name == 'list':
    return list_collections
  raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


@click.group(name='collections')
def collections():
  """Collections of inputs saved in QA-Board."""
  pass


@collections.command(name='show')
@click.argument('ref')
@click.option('--project', default=None, help="The project to resolve the name from. Default: the project of the current qaboard.yaml.")
@click.option('--json', 'as_json', is_flag=True, help="Print the collection as JSON: {id, ref, project, name, version, inputs: [{id, database, path}]}")
def show(ref, project, as_json):
  """
  Print the inputs of a collection, one "database<TAB>path" per line, e.g. `qa collections show night/hard-cases@2`.
  Regions of inputs also have "<TAB>labels, and their time, size and position". REF: name (the latest version), name@3, name@latest, or project:name@3.
  """
  if not (project or parse_ref(ref)[0] or current_project()):
    raise CollectionError(f"Which project's collection? Write group/repo:{ref}, give --project group/repo, or run from the folder of a project's qaboard.yaml.", ref=ref)
  collection = get(ref, project=project)
  if as_json:
    click.echo(json.dumps(collection.to_dict(), indent=2))
    return
  owner = f"{collection.project}:" if collection.project and collection.project != (project or current_project()) else ""
  click.secho(f"{owner}{collection.pinned_ref}: {len(collection.inputs)} input{'s' if len(collection.inputs) != 1 else ''}", fg='cyan', err=True)
  for i in collection.inputs:
    region = ''
    if is_region(i.region):
      region = '\t' + ' '.join([*filter(None, [', '.join((i.annotation or {}).get('labels') or [])]), region_words(i.region)])
    click.echo(f"{i.database}\t{i.path}{region}")
