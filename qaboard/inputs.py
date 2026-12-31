"""
Inputs in QA-Board before any run (docs/design/inputs-and-collections.md): projects list them on their Inputs page,
and save collections of them, before runs use them.

    import qaboard
    qaboard.inputs.add(["night/0001.raw", "night/0002.raw"], database="/mnt/data", metadata={"sensor": "imx766"})

    qa inputs add night-captures     # the inputs `qa batch night-captures` would run on, with their metadata()
    qa inputs add 'night/*.raw'      # or paths, with globs, like `qa batch` takes them

    # the project's inputs, filtered like batches filter theirs (`only`, `exclude`), with their metadata
    for item in qaboard.inputs.find(only={"iso": ">=800", "sensor": ["imx-a", "imx-b"]}, exclude={"location": "outdoor"}):
      item.absolute_path, item.metadata

Paths are relative to their database, like runs send theirs: the inputs a run uses later are the same inputs, not
copies. Requests go to the server `qa` sends results to, with the token it uses (qaboard/credentials.py).
"""
import json
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, Dict, Iterable, Iterator, List, Optional, Tuple, Union

import click

from .input_collections import CollectionError, CollectionInput, current_project

if TYPE_CHECKING:
  from .run import RunContext

# inputs per request: the server takes at most 10,000 (backend/inputs/collections.py MAX_ADDED_INPUTS)
CHUNK = 5000
# and characters of JSON per request: nginx takes at most 10 MB (services/nginx/conf.d/qaboard.conf)
CHUNK_SIZE = 5_000_000
# characters of JSON per input: the server refuses the whole request past it (backend/inputs/collections.py MAX_INPUT_METADATA)
MAX_METADATA = 20_000

InputLike = Union[str, Path, Tuple[Any, Any], Dict[str, Any]]


@dataclass
class AddedInputs:
  """What `add()` did: `inputs` in the order they were given (with their ids), and how many the project didn't have"""
  project: str
  inputs: List[CollectionInput] = field(default_factory=list)
  added: int = 0
  known: int = 0

  def __len__(self) -> int:
    return len(self.inputs)

  def __iter__(self):
    return iter(self.inputs)


def as_input(item: InputLike, database: Optional[Union[str, Path]] = None, metadata: Optional[Dict] = None) -> Dict[str, Any]:
  """
  {database, path, metadata} as the server takes it. `item` is a path (relative to `database`, or absolute), a
  (database, path) pair, or a mapping {path, database?, metadata?}. Absolute paths outside `database` are under "/",
  as `qa batch` finds them.
  """
  item_metadata = None
  if isinstance(item, dict):
    if 'path' not in item:
      raise CollectionError(f"An input needs a path: {item!r}")
    database, path, item_metadata = item.get('database', database), item['path'], item.get('metadata')
  elif isinstance(item, tuple) and len(item) == 2:
    database, path = item
  elif isinstance(item, (str, Path)):
    path = item
  else:
    raise CollectionError(f"Inputs are paths, (database, path) pairs or {{path, database, metadata}} mappings, not {item!r}")
  path = Path(path)
  if path.is_absolute():
    if database is not None and Path(database).is_absolute():
      try:
        path = path.relative_to(Path(database))
      except ValueError:
        database, path = Path(path.anchor), path.relative_to(path.anchor)
    else:
      database, path = Path(path.anchor), path.relative_to(path.anchor)
  if database is None:
    raise CollectionError(f"In which database is {path}? Give `database=`, or an absolute path.")
  merged = {**(metadata or {}), **(item_metadata or {})}
  # like runs send it: resolved, with forward slashes (qa run's database.resolve(), iterators.py), else it's another input
  database = Path(database)
  if database.is_absolute():
    database = database.resolve()
  return {"database": database.as_posix(), "path": PurePosixPath(path.as_posix()).as_posix(), "metadata": merged or None}


def _chunks(items: List[Dict[str, Any]]) -> Iterator[List[Dict[str, Any]]]:
  """The items of each request: at most CHUNK, and about CHUNK_SIZE characters of JSON"""
  chunk: List[Dict[str, Any]] = []
  size = 0
  for item in items:
    item_size = len(json.dumps(item, default=str))
    if chunk and (len(chunk) >= CHUNK or size + item_size > CHUNK_SIZE):
      yield chunk
      chunk, size = [], 0
    chunk.append(item)
    size += item_size
  if chunk:
    yield chunk


def _databases_of(project: str, server: Optional[str], token: Optional[str]) -> List[Tuple[str, Path]]:
  """
  Where the project's inputs are, [(as QA-Board names it, its folder here)]: the databases of those QA-Board has, the most used first, then the one of
  the qaboard.yaml here. Relative ones (`database: data`) are folders of the repository: known here only for its project
  """
  from .input_collections import _call
  databases = []
  try:
    answer, _ = _call(f"list the inputs of {project}", 'inputs', params={"project": project, "limit": 1}, project=project, server=server, token=token)
    databases = [str(d['database']) for d in answer.get('databases') or [] if isinstance(d, dict) and d.get('database')]
  except CollectionError as e:
    if e.status is None:
      raise
    # adding them says why it's refused
  root = None
  if project == current_project():
    from .config import config, default_input_type, get_default_database, root_qatools
    from .conventions import get_settings
    root = root_qatools
    databases.append(get_default_database(get_settings(default_input_type, config)).as_posix())
  found = []
  for d in dict.fromkeys(databases):
    if Path(d).is_absolute():
      found += [(d, Path(d))] if d != '/' else []
    elif root and '://' not in d:
      found.append((d, (Path(root) / d).resolve()))
  return found


def _named_in(databases: List[Tuple[str, Path]], path: Path) -> Optional[Tuple[str, str]]:
  """(database, path) of an absolute path as the project's runs name it, None when it's in none of its databases"""
  # as given, or as it is once the links to its folder are followed
  for name, folder in databases:
    for p in (path, path.parent.resolve() / path.name):
      if p.is_relative_to(folder):
        return name, p.relative_to(folder).as_posix()
  return None


def _in_their_databases(items: List[Dict[str, Any]], project: str, server: Optional[str], token: Optional[str]) -> None:
  """
  Absolute paths given without a database: in the project's, like its runs', else they would be other inputs than theirs, under "/".
  Changes `items` ({"database": "/", "path"...}), and says on stderr what it chose.
  """
  databases = _databases_of(project, server, token)
  counts: Dict[str, int] = {}
  for item in items:
    if named := _named_in(databases, Path('/') / item['path']):
      item['database'], item['path'] = named
    counts[item['database']] = counts.get(item['database'], 0) + 1
  for database, count in counts.items():
    inputs = f"{count} input{'s' if count != 1 else ''}"
    click.echo(f"qaboard: {inputs} in {database}, a database of {project}" if database != '/' else
               f"qaboard: {inputs} in the database /, as no database of {project} has {'it' if count == 1 else 'them'}. If its runs use another, give it: database=\"/folder\"", err=True)


def add(inputs: Iterable[InputLike], *, database: Optional[Union[str, Path]] = None, project: Optional[str] = None,
        metadata: Optional[Dict[str, Any]] = None, server: Optional[str] = None, token: Optional[str] = None) -> AddedInputs:
  """
  Adds inputs to the project, before any run: its Inputs page lists them, collections can have them.
  `inputs`: paths relative to `database` (or absolute), (database, path) pairs, or {path, database?, metadata?}.
  Absolute paths without a database are found in those the project uses, so that they're the inputs of its runs.
  `metadata`: for every input, merged into theirs, like runs' input metadata (qaboard.yaml inputs.metadata).
  `project`: by default the project of the current directory's qaboard.yaml. `server`/`token`: by default those `qa` uses.
  Inputs the project already has stay as they are (their metadata is merged). Raises CollectionError when it can't.
  """
  project = project or current_project()
  if not project:
    raise CollectionError("To add inputs, give the project: qaboard.inputs.add(paths, project=\"group/repo\"), "
                          "or run from the folder of a project's qaboard.yaml.")
  inputs = list(inputs)
  items = [as_input(item, database, metadata) for item in inputs]
  result = AddedInputs(project=project)
  if not items:
    return result
  # those as_input() put under "/", which nobody asked for
  asked = (item[0] if isinstance(item, tuple) else item.get('database', database) if isinstance(item, dict) else database for item in inputs)
  if elsewhere := [made for made, asked_for in zip(items, asked, strict=True) if made['database'] == '/' and str(asked_for) != '/']:
    _in_their_databases(elsewhere, project, server, token)
  from .credentials import default_server
  from .results import _request, ResultsError
  server = (server or default_server()[0]).rstrip('/')
  for chunk in _chunks(items):
    try:
      answer = _request(server, 'inputs', None, token, method='POST', json={"project": project, "inputs": chunk})
    except ResultsError as e:
      if e.status is None:
        from .credentials import describe_network_error
        reason = describe_network_error(e.__cause__) if isinstance(e.__cause__, Exception) else str(e)
        raise CollectionError(f"Could not reach QA-Board at {server} to add inputs: {reason}.", project=project) from None
      done = f" ({result.added} added before the error)" if result.added else ""
      raise CollectionError(f"QA-Board could not add inputs to {project}{done}: {e}", project=project, status=e.status) from None
    result.inputs.extend(CollectionInput(id=i.get('id'), database=str(i['database']), path=str(i['path'])) for i in answer.get('inputs') or [])
    result.added += int(answer.get('added') or 0)
    result.known += int(answer.get('known') or 0)
  return result


# inputs per page of find(): the server gives at most 5,000 (backend/inputs/collections.py MAX_LIMIT)
PAGE = 2000


def find(only: Optional[Dict[str, Any]] = None, exclude: Optional[Dict[str, Any]] = None, *, search: Optional[str] = None,
         folder: Optional[str] = None, database: Optional[str] = None, deleted_runs: bool = False, missing_files: bool = False,
         project: Optional[str] = None,
         limit: Optional[int] = None, server: Optional[str] = None, token: Optional[str] = None) -> Iterator[CollectionInput]:
  """
  The project's inputs, those its runs used and those added before any run, sorted by path, with their metadata:

      find(only={"iso": ">=800", "sensor": ["imx-a", "imx-b"]}, exclude={"location": "outdoor"}, folder="/mnt/data/night")

  `only`, `exclude`: filters on the inputs' metadata, written like a batch's `only` and `exclude` and matched the
  same way: inputs that match all of `only`, minus those that match all of `exclude`. A value is a comparison for
  numbers, also written as text (">=800", "<3", "==1"), a wildcard pattern for text ("*night*", any case), or a list
  (any of them).
  Like in batches, `input_path` (the full path) and `rel_input_path` are there to filter on.
  `search`: words that the input's full path must all have. `folder`: a folder the inputs are under.
  `database`: only inputs of this database. `deleted_runs`: also the inputs whose runs were all deleted.
  `missing_files`: also the inputs whose file the server found missing (deleted, or moved), left out by default.
  `project`: by default the project of the current directory's qaboard.yaml. `limit`: at most this many.
  The server filters: it knows the metadata runs and qaboard.inputs.add() sent it.
  A generator: the server is asked page by page, as you iterate. Save the result with qaboard.collections.create().
  """
  from .input_collections import _call, _input_from
  project = project or current_project()
  if not project:
    raise CollectionError("Which project's inputs? qaboard.inputs.find(project=\"group/repo\"), or run from the folder of a project's qaboard.yaml.")
  for name, value in (('only', only), ('exclude', exclude)):
    if value is not None and not isinstance(value, dict):
      raise CollectionError(f"`{name}` is a mapping of metadata keys to values, like in batches: {name}={{\"iso\": \">=800\"}}, not {value!r}")
  params = {"project": project, "sort": "path", "facets": "0", "limit": PAGE, "live": "0" if deleted_runs else "1",
            "missing": "show" if missing_files else "hide",
            **({"q": search} if search else {}), **({"folder": folder} if folder else {}), **({"database": database} if database else {}),
            **({"only": json.dumps(only)} if only else {}), **({"exclude": json.dumps(exclude)} if exclude else {})}
  offset, found = 0, 0
  while limit is None or found < limit:
    answer, server = _call(f"list the inputs of {project}", 'inputs', params={**params, "offset": offset}, project=project, server=server, token=token)
    for name, wanted in (('only', only), ('exclude', exclude)):
      if wanted and name not in (answer.get('matched') or []):
        raise CollectionError(f"QA-Board at {server} doesn't filter inputs by `{name}`: it is older than this qaboard. "
                              "Upgrade the server, or filter without `only` and `exclude`.", project=project)
    page = [i for i in answer.get('inputs') or [] if isinstance(i, dict) and 'path' in i]
    for i in page:
      data: Dict[str, Any] = i['data'] if isinstance(i.get('data'), dict) else {}
      item = _input_from({"id": i.get('id'), "database": i.get('database'), "path": i['path'], "metadata": data.get('metadata')})
      yield item
      found += 1
      if limit is not None and found >= limit:
        return
    offset += len(answer.get('inputs') or [])
    if len(page) < PAGE:
      return


def entrypoint_metadata(contexts: List['RunContext'], config: Dict[str, Any]) -> List[Dict[str, Any]]:
  """
  What the entrypoint's metadata() says of each input, as runs send it ({} without a metadata(), or when it fails:
  that's said on stderr). Inputs of a bucket are downloaded first (iterators.filter_metadata).
  """
  from .iterators import filter_metadata
  from .entrypoint import entrypoint_module
  # asked first: entrypoint_module() reports an error without an entrypoint, and projects that only use the SDK have none
  if not (config.get('project') or {}).get('entrypoint') or not hasattr(entrypoint_module(config), 'metadata'):
    return [{} for _ in contexts]
  from .active_run import jsonable
  from .payloads import sent_input_metadata
  from .ui import echo, warning
  echo(f"Getting the metadata of {len(contexts)} input{'s' if len(contexts) != 1 else ''}...", dim=True)
  metadatas = []
  for context, metadata in zip(contexts, filter_metadata(contexts, config), strict=True):
    metadata = sent_input_metadata(jsonable(metadata))
    if len(json.dumps(metadata)) > MAX_METADATA:
      warning(f"{context.input} is added without its metadata: it's over {MAX_METADATA:,} characters of JSON.")
      metadata = {}
    metadatas.append(metadata)
  return metadatas


@click.group(name='inputs')
def inputs():
  """Inputs in QA-Board, before any run uses them."""
  pass


@inputs.command(name='add', context_settings=dict(ignore_unknown_options=True))
@click.option('--batch', '-b', 'batches', multiple=True, help="A batch whose inputs to add, like `qa batch --batch`.")
@click.option('--batches-file', 'batches_files', type=click.Path(), multiple=True, help="YAML files listing batches. Default: qaboard.yaml's inputs.batches.")
@click.option('--project', default=None, help="Default: the project of the current qaboard.yaml.")
@click.option('--no-metadata', is_flag=True, help="Don't call your entrypoint's metadata(): faster when it's slow, and inputs in a bucket aren't downloaded for it.")
@click.argument('batch_names', nargs=-1)
@click.pass_context
def add_command(ctx, batches, batches_files, project, no_metadata, batch_names):
  """
  Add to QA-Board the inputs `qa batch` would run on, without running: batch names, or paths (with globs) relative
  to the database, e.g. `qa inputs add night-captures` or `qa inputs add 'night/*.raw'`. The project's Inputs page
  lists them, and collections can have them. They get the metadata your entrypoint's metadata() returns, like when
  they run: add them again to update it. With `qa --dryrun`, only prints them.
  """
  from .iterators import iter_inputs
  from .config import default_batches_files, config
  obj = ctx.obj or {}
  names = [*batches, *batch_names]
  if not names:
    raise click.UsageError("Which inputs? Give batch names or paths, e.g. `qa inputs add night-captures`.")
  found: Dict[Tuple[str, str], 'RunContext'] = {}  # once each, in order
  for run_context in iter_inputs(names, list(batches_files) or default_batches_files, obj['database'], obj.get('configurations') or [],
                                 obj['platform'], {}, config, obj.get('inputs_settings')):
    key = (Path(run_context.database).as_posix(), run_context.input)
    found.setdefault(key, run_context)
  if not found:
    raise click.ClickException(f"No inputs found for {' '.join(names)}.")
  if obj.get('dryrun'):
    for database, path in found:
      click.echo(f"{database}\t{path}")
    click.secho(f"{len(found)} input{'s' if len(found) != 1 else ''} would be added.", fg='cyan', err=True)
    return
  metadatas = [{} for _ in found] if no_metadata else entrypoint_metadata(list(found.values()), config)
  result = add([{"database": database, "path": path, "metadata": metadata}
                for (database, path), metadata in zip(found, metadatas, strict=True)], project=project)
  click.secho(f"{result.project}: {result.added} input{'s' if result.added != 1 else ''} added, {result.known} it already had.", fg='green', err=True)
