"""
What inputs and collections are, without the database (docs/design/inputs-and-collections.md): validating what
clients send (names, references, lists of inputs, pages, searches), the projects a reference looks in, and what we
answer. The SQL is in backend/inputs/catalog.py, the API in api/inputs.py and api/collections.py, the tables in
models/Collection.py.

Not named collections.py: migrate.sh runs Python from this folder, where it would hide the standard library's.
"""
import re
import datetime
from typing import Optional, Tuple, List, NamedTuple, Iterable, Dict
from urllib.parse import quote, urlencode

import yaml
from qaboard.matching import MAX_TIME

from ..access.policy import prefixes, is_valid_project_id
from .metadata_sync import numeric_sql


MAX_NAME = 200
MAX_DESCRIPTION = 20_000
MAX_NOTES = 20_000
# inputs in a version: more answers 413
MAX_INPUTS = 50_000
# pages of inputs
DEFAULT_LIMIT = 100
MAX_LIMIT = 5000
MAX_OFFSET = 10_000_000
# searches
MAX_QUERY = 500
MAX_TOKENS = 10
# the input runs shown with an input
MAX_RUNS = 50
# thumbnails' sizes: a few, so that they're cached
THUMBNAIL_SIZES = (64, 128, 256, 512, 1024)
DEFAULT_THUMBNAIL_SIZE = 256

NAME_SEGMENT = re.compile(r'^[A-Za-z0-9._ -]+$')
SORTS = ('last_run', 'first_run', 'runs', 'path', 'path_desc', 'name', 'recorded', 'modified', 'owner')
# ...and by a key of the metadata: `meta:iso`, `meta_desc:iso` (input_catalog.order_sql)
META_SORTS = ('meta', 'meta_desc')
MAX_SORT_KEY_LENGTH = 200


class CollectionError(ValueError):
  """What's wrong with what a client sent, and the HTTP status to answer"""
  def __init__(self, message: str, status: int = 400, reason: Optional[str] = None):
    super().__init__(message)
    self.status = status
    self.reason = reason


# Names

def normalize_name(name) -> str:
  """' night / hard ' => 'night/hard', like milestone groups. Raises CollectionError if it's not a valid name."""
  if not isinstance(name, str):
    raise CollectionError("`name` must be a string, e.g. night/hard-cases", reason='invalid_name')
  segments = [re.sub(' +', ' ', part.strip(' ')) for part in name.split('/')]
  segments = [part for part in segments if part]
  normalized = '/'.join(segments)
  if not normalized:
    raise CollectionError("Collections need a name, e.g. night/hard-cases", reason='invalid_name')
  if len(normalized) > MAX_NAME:
    raise CollectionError(f"The name is too long (at most {MAX_NAME} characters)", reason='invalid_name')
  for part in segments:
    if not NAME_SEGMENT.fullmatch(part) or part in ('.', '..'):
      raise CollectionError(
        f"Invalid name: \"{part}\". Use letters, digits, spaces, dots, dashes and underscores, with / for groups.",
        reason='invalid_name')
  return normalized


def clean_text(value, max_length: int, name: str) -> str:
  if value is None:
    return ''
  if not isinstance(value, str):
    raise CollectionError(f"`{name}` must be a string")
  value = value.replace('\x00', '').strip()
  if len(value) > max_length:
    raise CollectionError(f"`{name}` is too long (at most {max_length} characters)", status=413, reason='too_long')
  return value


# A member of a version: an input's integer id, and the region of it the member is about (a crop), or None
Member = Tuple[int, Optional[dict]]

# A region's keys: `type` (`bbox` or `interval`, like annotations': annotations.REGION_TYPES), x, y, w, h in the input's pixels (as shown: EXIF orientation applied), the input's size they're in,
# an interval's start and end in seconds (its box is optional), and `annotation`, the box it came from: {id, labels, description, color, attributes, set, project, version},
# as it was when the member was saved. Clients send its `id` (integer or public). The server writes the rest once it checked that the user sees it
# (api/collections.py check_regions). Versions are frozen: clients that send members back send it all, only its id is read
REGION_COORDINATES = ('x', 'y', 'w', 'h')
REGION_TIMES = ('start', 'end')
REGION_KEYS = {
  'bbox': ('type', *REGION_COORDINATES, 'image_width', 'image_height', 'annotation'),
  'interval': ('type', *REGION_TIMES, *REGION_COORDINATES, 'image_width', 'image_height', 'annotation'),
}
MAX_COORDINATE = 1_000_000


def clean_times(value: dict, current: Optional[dict] = None, where: str = '', error=CollectionError) -> dict:
  """An interval's {start, end}, in seconds, 0 <= start < end, kept to the microsecond: those sent, else those of `current`"""
  times = {}
  for key in REGION_TIMES:
    item = value.get(key)
    if item is None:
      if current is None:
        raise error(f"`{where}{key}` is required: an interval has a start and an end, in seconds from the start of the file", reason='invalid_region')
      item = current[key]
    # not NaN either: it's between no numbers
    if isinstance(item, bool) or not isinstance(item, (int, float)) or not 0 <= item <= MAX_TIME:
      raise error(f"`{where}{key}` must be a number of seconds from 0 to {MAX_TIME:,}", reason='invalid_region')
    # always floats (+ 0.0: not -0.0 either): the same interval is always written the same way
    times[key] = round(float(item), 6) + 0.0
  if times['start'] >= times['end']:
    raise error(f"`{where}end` must be after `{where}start`: {times['start']:g} to {times['end']:g} s is empty", reason='invalid_region')
  return times


def clean_pixels(item, key: str, where: str = '', error=CollectionError):
  """
  x, y, w or h: a number of pixels, w and h > 0, kept to 1/100th: boxes of datasets (COCO...) and of models aren't on whole pixels.
  Always written the same way: 12, never 12.0
  """
  # not NaN either: it's between no numbers
  if isinstance(item, bool) or not isinstance(item, (int, float)) or not 0 <= item <= MAX_COORDINATE:
    raise error(f"`{where}{key}` must be a number of the input's pixels from 0 to {MAX_COORDINATE:,}", reason='invalid_region')
  pixels: float = round(float(item), 2)
  if key in ('w', 'h') and not pixels:
    raise error(f"`{where}{key}` must be more than 0", reason='invalid_region')
  return int(pixels) if pixels == int(pixels) else pixels


def goes_out(region: dict, width: float, height: float) -> bool:
  """Whether a box goes out of an image of this size. Each number is rounded: their sum can be 1/100th more"""
  return round(region['x'] + region['w'] - width, 2) > 0.01 or round(region['y'] + region['h'] - height, 2) > 0.01


def clean_region(value, where: str = 'region') -> Optional[dict]:
  """
  A member's region: {x, y, w, h} (w, h > 0) and optionally image_width, image_height (both: x + w and
  y + h within them), or an interval's {start, end}, whose box is optional; and annotation ({id}: the box it came from).
  None for none. Raises CollectionError.
  """
  from ..public_ids import parse_ref
  if value is None:
    return None
  if not isinstance(value, dict):
    raise CollectionError(f"`{where}` must be {{x, y, w, h}} in the input's pixels, or an interval's {{type, start, end}} in seconds", reason='invalid_region')
  from .annotations import REGION_TYPES
  kind = value.get('type') or 'bbox'
  if kind not in REGION_TYPES:
    raise CollectionError(f"`{where}.type` is one of: {', '.join(REGION_TYPES)}", reason='unknown_region_type')
  keys = REGION_KEYS[kind]
  unknown = [str(k) for k in value if k not in keys]
  if unknown:
    raise CollectionError(f"`{where}` has unknown keys: {', '.join(unknown[:5])}. A region of type {kind} has {', '.join(keys)}", reason='invalid_region')
  region: dict = {'type': kind}
  if kind == 'interval':
    region.update(clean_times(value, where=f"{where}."))
  has_box = kind == 'bbox' or any(value.get(key) is not None for key in REGION_COORDINATES)
  # (without a box there's no size to say)
  for key in (*REGION_COORDINATES, 'image_width', 'image_height') if has_box else ():
    item = value.get(key)
    if item is None:
      if key in REGION_COORDINATES:
        raise CollectionError(f"`{where}.{key}` is required: x, y, w, h in the input's pixels{', or none of them for the whole picture' if kind == 'interval' else ''}", reason='invalid_region')
      continue
    if key in REGION_COORDINATES:
      region[key] = clean_pixels(item, key, f"{where}.")
      continue
    if isinstance(item, float) and item.is_integer():
      item = int(item)
    if isinstance(item, bool) or not isinstance(item, int) or not 1 <= item <= MAX_COORDINATE:
      raise CollectionError(f"`{where}.{key}` must be an integer from 1 to {MAX_COORDINATE:,}", reason='invalid_region')
    region[key] = item
  if ('image_width' in region) != ('image_height' in region):
    raise CollectionError(f"`{where}`: send both image_width and image_height, or neither", reason='invalid_region')
  if 'image_width' in region and goes_out(region, region['image_width'], region['image_height']):
    raise CollectionError(f"`{where}` goes out of the image ({region['image_width']}x{region['image_height']})", reason='invalid_region')
  if value.get('annotation') is not None:
    ref = value['annotation'].get('id') if isinstance(value['annotation'], dict) else None
    parsed = parse_ref(ref) if ref is not None and not isinstance(ref, bool) else None
    if parsed is None:
      raise CollectionError(f"`{where}.annotation` must be {{id}}, an annotation's", reason='invalid_region')
    region['annotation'] = {'id': parsed[1]}
  return region


def annotation_id(region: Optional[dict]):
  """The id of the annotation a region came from, None when it came from none"""
  return ((region or {}).get('annotation') or {}).get('id')


def region_key(region: Optional[dict]) -> Optional[tuple]:
  """
  What makes two regions of an input the same member: x, y, w, h, and start, end for intervals (the web app's member_key in
  src/inputs/api.js), not where they came from nor the size they were sent with
  """
  return None if region is None else tuple(region.get(k) for k in (*REGION_COORDINATES, *REGION_TIMES))


def clean_members(value) -> List[Member]:
  """
  The members of a version, in their order, without duplicates: [(integer id, region or None)]. The client sends
  input ids (integer or public, backend/public_ids.py), or {input, region} for a region of an input (a crop): the same
  input with two regions is two members. Public ids no input has become 0, an input that doesn't exist.
  """
  from ..public_ids import is_public_id, MISSING
  if not isinstance(value, list):
    raise CollectionError("`inputs` must be a list of input ids, or of {input, region}")
  if len(value) > MAX_INPUTS:
    raise CollectionError(f"Collections have at most {MAX_INPUTS:,} inputs: this one has {len(value):,}.", status=413, reason='too_many_inputs')
  def is_id(item):
    # True is an int in Python, not an id
    return is_public_id(item) or (not isinstance(item, bool) and isinstance(item, int) and 0 < item <= 2**31 - 1)
  items = []
  for index, item in enumerate(value):
    if isinstance(item, dict):
      ref = item.get('input', item.get('id'))
      if not is_id(ref):
        raise CollectionError(f"inputs[{index}].input must be an input id", reason='invalid_inputs')
      items.append((ref, clean_region(item.get('region'), f"inputs[{index}].region")))
    elif is_id(item):
      items.append((item, None))
    else:
      raise CollectionError("`inputs` must be a list of input ids, or of {input, region}")
  public = [ref for ref, _ in items if isinstance(ref, str)]
  found = public_input_ids(public) if public else {}
  members: List[Member] = []
  seen = set()
  for ref, region in items:
    input_id = found.get(ref, MISSING) if isinstance(ref, str) else ref
    key = (input_id, region_key(region))
    if key not in seen:
      seen.add(key)
      members.append((input_id, region))
  return members


def clean_input_ids(value) -> List[int]:
  """
  The integer ids of the inputs of a version, in their order, without duplicates. The client sends their integer or
  public ids (backend/public_ids.py); public ids no input has become 0, an input that doesn't exist.
  """
  return list(dict.fromkeys(input_id for input_id, _ in clean_members(value)))


def public_input_ids(public_ids: List[str]) -> Dict[str, int]:
  """{public id: integer id} of the inputs that have these public ids"""
  from ..database import db_session
  from sqlalchemy import text
  rows = db_session.execute(text("SELECT public_id, id FROM test_inputs WHERE public_id = ANY(:ids)"), {"ids": list(set(public_ids))})
  return {public_id: id for public_id, id in rows}


# inputs added in one request (POST /inputs): `qa inputs add` sends them by chunks of this many
MAX_ADDED_INPUTS = 10_000
MAX_INPUT_PATH = 2000
MAX_INPUT_METADATA = 20_000


def clean_new_inputs(value) -> List[dict]:
  """
  The inputs to add (POST /inputs): [{database, path, metadata?}], without duplicates, in their order.
  `path` is relative to `database`, like runs send them (`qa run`'s input, and the database it was found in).
  """
  import json
  if not isinstance(value, list) or not value:
    raise CollectionError("`inputs` must be a list of {database, path, metadata?}", reason='invalid_inputs')
  if len(value) > MAX_ADDED_INPUTS:
    raise CollectionError(f"Add at most {MAX_ADDED_INPUTS:,} inputs at a time: {len(value):,} were sent.", status=413, reason='too_many_inputs')
  inputs, seen = [], set()
  for index, item in enumerate(value):
    where = f"inputs[{index}]"
    if not isinstance(item, dict):
      raise CollectionError(f"{where} must be {{database, path, metadata?}}", reason='invalid_inputs')
    database, path = item.get('database'), item.get('path')
    if not isinstance(database, str) or not database.strip() or len(database) > MAX_INPUT_PATH:
      raise CollectionError(f"{where}.database must be the folder the input is in, like runs send it (e.g. /mnt/data)", reason='invalid_inputs')
    if not isinstance(path, str) or not path.strip() or len(path) > MAX_INPUT_PATH:
      raise CollectionError(f"{where}.path must be the input's path, relative to its database", reason='invalid_inputs')
    path = path.strip().replace('\\', '/').lstrip('/')
    # like runs send it (database.resolve().as_posix()): /mnt//data/ is /mnt/data, not another input
    # (keeping the // of Windows shares: //server/share)
    database = database.strip().replace('\\', '/')
    share = '/' if database.startswith('//') and not database.startswith('///') else ''
    database = (share + re.sub(r'/+', '/', database)).rstrip('/') or '/'
    if not path or any(part == '..' for part in path.split('/')):
      raise CollectionError(f"{where}.path must stay in its database: {item.get('path')!r}", reason='invalid_inputs')
    metadata = item.get('metadata')
    if metadata is not None and not isinstance(metadata, dict):
      raise CollectionError(f"{where}.metadata must be a mapping", reason='invalid_inputs')
    if metadata and len(json.dumps(metadata, default=str)) > MAX_INPUT_METADATA:
      raise CollectionError(f"{where}.metadata is too big: at most {MAX_INPUT_METADATA:,} characters of JSON", status=413, reason='invalid_inputs')
    key = (database, path)
    if key in seen:
      continue
    seen.add(key)
    inputs.append({"database": key[0], "path": key[1], "metadata": metadata or None})
  return inputs


def clean_version(value, name: str = 'version') -> Optional[int]:
  """A version number, None for the latest ("latest" or nothing)"""
  if value is None or value == '' or value == 'latest':
    return None
  if isinstance(value, bool):
    raise CollectionError(f"`{name}` must be a version number")
  try:
    version = int(value)
  except (TypeError, ValueError):
    raise CollectionError(f"`{name}` must be a version number, or \"latest\"")
  if version < 1 or version > 2**31 - 1:
    raise CollectionError(f"`{name}` must be a version number, from 1")
  return version


def clean_project(value) -> str:
  if not isinstance(value, str) or not value.isprintable() or not value.strip('/') or not is_valid_project_id(value):
    raise CollectionError("Which project? Send ?project=group/repo", reason='invalid_project')
  return value.strip('/')


# References: name, name@3, name@latest, project:name@2

class Ref(NamedTuple):
  name: str
  version: Optional[int]
  # the project named explicitly, None to look in the project and its ancestors
  project: Optional[str]


def parse_ref(ref) -> Ref:
  if not isinstance(ref, str) or not ref.strip():
    raise CollectionError("Which collection? e.g. night/hard-cases, night/hard-cases@2 or group/repo:night/hard-cases", reason='invalid_ref')
  ref = ref.strip()
  if len(ref) > 2 * MAX_NAME + 1000:
    raise CollectionError("This reference is too long", reason='invalid_ref')
  rest, at, version = ref.rpartition('@')
  if not at:
    rest, version = ref, None
  elif not version.strip():
    raise CollectionError(f"Missing version after @ in \"{ref}\": e.g. @2, or @latest", reason='invalid_ref')
  # names have no colon: what's before the last one is the project
  project, colon, name = rest.rpartition(':')
  if colon:
    project = project.strip()
    if not project or ':' in project or not is_valid_project_id(project):
      raise CollectionError(f"Invalid project in the reference: \"{project}\"", reason='invalid_ref')
    project = project.strip('/')
  else:
    project = None
  try:
    version = clean_version(version.strip() if version is not None else None)
  except CollectionError:
    raise CollectionError(f"Invalid version in \"{ref}\": use a number, e.g. @2, or @latest", reason='invalid_ref')
  return Ref(normalize_name(name), version, project)


def lookup_projects(project_id: str, ref: Ref) -> List[str]:
  """Where a reference made from `project_id` looks, in order: the project named, else the project then its ancestors"""
  if ref.project:
    return [ref.project]
  return prefixes(project_id)


def is_visible_from(collection_project: str, project_id: str) -> bool:
  """A project's collections are seen from it and its subprojects (a sees nothing of a/b, a/bc nothing of a/b)"""
  collection_project = (collection_project or '').strip('/')
  project_id = (project_id or '').strip('/')
  return bool(collection_project) and (project_id == collection_project or project_id.startswith(collection_project + '/'))


def ref_of(name: str, collection_project: str, project_id: Optional[str] = None, version: Optional[int] = None) -> str:
  """How `project_id` names the collection: its name, or project:name when it's another project's (an ancestor's)"""
  ref = name if not project_id or project_id == collection_project else f"{collection_project}:{name}"
  return f"{ref}@{version}" if version else ref


# Searches and pages

def search_tokens(q) -> List[str]:
  """Words a path must all contain, case-insensitively"""
  if not isinstance(q, str):
    return []
  return [token for token in q[:MAX_QUERY].split() if token][:MAX_TOKENS]


def normalize_folder(folder) -> str:
  """
  The folder to list, '' for all. Absolute: a prefix of the inputs' full paths (database/path), ' /a//b/ ' => '/a/b'.
  Relative (links from before full paths): a prefix of their path in their database, 'a//b/' => 'a/b'.
  """
  if not isinstance(folder, str):
    return ''
  folder = folder.strip()
  if folder.startswith('s3://'):
    # inputs in a bucket: their full path is their URL
    return 's3://' + '/'.join(part for part in folder[5:].split('/') if part)
  parts = '/'.join(part for part in folder.split('/') if part)
  return f"/{parts}" if folder.startswith('/') and parts else parts


# metadata filters: {key: [values]}, values compared as text (what jsonb ->> answers: 3, true, rain),
# {key: {"min": 200, "max": 800}}: JSON numbers in the range, inclusive (either bound can be left out),
# or {key: {"text": "tunnel -rain"}}: values that contain the words (text_terms)
MAX_METADATA_FILTERS = 10
MAX_METADATA_VALUES = 100
MAX_METADATA_TEXT = 200


def clean_range(key: str, bounds: dict) -> dict:
  """{"min": 200, "max": 800} => {"min": 200, "max": 800}, a bound None when left out"""
  import math
  if not bounds or set(bounds) - {'min', 'max'}:
    raise CollectionError(f'The range of `{key}` is {{"min": number, "max": number}}, either can be left out')
  cleaned = {}
  for bound in ('min', 'max'):
    value = bounds.get(bound)
    if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)):
      raise CollectionError(f'The range of `{key}` has numbers: "{bound}": {value!r}')
    cleaned[bound] = value
  if cleaned['min'] is not None and cleaned['max'] is not None and cleaned['min'] > cleaned['max']:
    raise CollectionError(f"The range of `{key}` has its min above its max")
  return cleaned


TEXT_TERM = re.compile(r'(-?)"([^"]*)(?:"|$)|(\S+)')


def text_terms(text) -> List[Tuple[bool, str]]:
  """
  The words of a search in a metadata key's values, [(kept, words)]: 'night "wet road" -rain' => (True, 'night'),
  (True, 'wet road'), (False, 'rain'). Values contain all those kept and none of the others, in any case and order;
  `*` stands for any text. A quote that isn't closed yet goes to the end, a "-" alone is nothing: people are typing.
  """
  terms = []
  for match in TEXT_TERM.finditer(text if isinstance(text, str) else ''):
    minus, phrase, word = match.groups()
    kept = not minus
    if word is not None:
      kept = not word.startswith('-')
      phrase = word if kept else word[1:]
    if phrase.strip():
      terms.append((kept, phrase))
  return terms[:MAX_TOKENS]


def text_sql(value: str, terms: List[Tuple[bool, str]], name: str) -> Tuple[str, dict]:
  """
  (SQL, its parameters, `name`_0...): whether `value`, an SQL text, has the terms of text_terms. Without a value (NULL),
  only when no word is needed: leaving values out keeps the inputs without the key, like {not: [values]}.
  """
  from ..search import escape_like
  params = {f"{name}_{i}": f"%{escape_like(words).replace('*', '%')}%" for i, (_, words) in enumerate(terms)}
  clauses = [f"coalesce({value} {'ILIKE' if kept else 'NOT ILIKE'} :{name}_{i} ESCAPE '\\', {'FALSE' if kept else 'TRUE'})"
             for i, (kept, _) in enumerate(terms)]
  return " AND ".join(clauses) or "TRUE", params


def clean_metadata_filters(meta) -> dict:
  """
  `meta`, JSON {key: value or [values] or {min, max} or {not: [values]} or {text: words}} => {key: [values as text] or
  {min, max} or {not: [values as text]} or {text: words}}: inputs whose data.metadata[key] is one of the values, a
  number in the range, none of the values (the inputs without the key too), or has the words (text_terms)
  """
  import json
  if meta in (None, ''):
    return {}
  if isinstance(meta, str):
    try:
      meta = json.loads(meta)
    except ValueError:
      raise CollectionError('`meta` is JSON, e.g. {"weather": ["rain", "snow"]}')
  if not isinstance(meta, dict):
    raise CollectionError('`meta` is a JSON object, e.g. {"weather": ["rain", "snow"]}')
  if len(meta) > MAX_METADATA_FILTERS:
    raise CollectionError(f"At most {MAX_METADATA_FILTERS} metadata filters")
  cleaned = {}
  for key, values in meta.items():
    if isinstance(values, dict):
      if not key or len(key) > MAX_METADATA_TEXT:
        raise CollectionError(f"Metadata filters have keys of 1-{MAX_METADATA_TEXT} characters")
      if 'not' in values:
        excluded = values['not'] if isinstance(values['not'], list) else [values['not']]
        if set(values) != {'not'} or len(excluded) > MAX_METADATA_VALUES:
          raise CollectionError(f'To leave out values of `{key}`: {{"not": [values]}}, at most {MAX_METADATA_VALUES}')
        as_text = [v if isinstance(v, str) else json.dumps(v) for v in excluded if v is not None]
        if as_text:
          cleaned[key] = {'not': as_text}
        continue
      if 'text' in values:
        if set(values) != {'text'} or not isinstance(values['text'], str) or len(values['text']) > MAX_METADATA_TEXT:
          raise CollectionError(f'To search the values of `{key}`: {{"text": "words"}}, at most {MAX_METADATA_TEXT} characters')
        if text_terms(values['text']):
          cleaned[key] = {'text': values['text'].strip()}
        continue
      cleaned[key] = clean_range(key, values)
      continue
    values = values if isinstance(values, list) else [values]
    if not key or len(key) > MAX_METADATA_TEXT or len(values) > MAX_METADATA_VALUES:
      raise CollectionError(f"Metadata filters have keys of 1-{MAX_METADATA_TEXT} characters and at most {MAX_METADATA_VALUES} values")
    as_text = [v if isinstance(v, str) else json.dumps(v) for v in values if v is not None]
    if as_text:
      cleaned[key] = as_text
  return cleaned


# `only` and `exclude`: the filters of batch files (qaboard/iterators.py `match`), as SQL. One engine for scripts
# (qaboard.inputs.find) and, later, for the web app's filters: tests/test_match_sql.py and
# backend/integration_tests/test_input_filters.py check that both give the same inputs.
MAX_MATCH_LEAVES = 100
MAX_MATCH_DEPTH = 4
# what the SQL is written against: replaced by the expressions of the query it goes in (input_catalog.InputFilters)
META, FULL_PATH, PATH = '@META@', '@FULL_PATH@', '@PATH@'
COMPARISON = re.compile(r'(==?|<=?|>=?)(.*)', re.DOTALL)


def clean_match(value, name: str) -> Optional[dict]:
  """`only` or `exclude` from a request: JSON, a mapping of metadata keys to filters, like in batch files. None: no filter"""
  import json
  if value in (None, ''):
    return None
  if isinstance(value, str):
    try:
      value = json.loads(value)
    except ValueError:
      raise CollectionError(f'`{name}` is JSON, like a batch\'s: {{"iso": ">=800", "sensor": ["imx-a", "imx-b"]}}')
  if not isinstance(value, dict):
    raise CollectionError(f'`{name}` is a JSON object, like a batch\'s: {{"iso": ">=800", "sensor": ["imx-a", "imx-b"]}}')
  return value or None


def wildcard_regex(pattern: str) -> str:
  """
  The PostgreSQL regular expression of an fnmatch pattern, for `~*` (any case, like batches' filters): `*` any
  text, `?` any character, `[abc]` and `[!abc]` sets. The whole value must match.
  """
  out, i = [], 0
  while i < len(pattern):
    c = pattern[i]
    i += 1
    if c == '*':
      out.append('.*')
    elif c == '?':
      out.append('.')
    elif c == '[':
      j = i
      if j < len(pattern) and pattern[j] == '!':
        j += 1
      if j < len(pattern) and pattern[j] == ']':
        j += 1
      while j < len(pattern) and pattern[j] != ']':
        j += 1
      if j >= len(pattern):
        out.append('\\[')
        continue
      inside = pattern[i:j].replace('\\', '\\\\')
      i = j + 1
      if inside.startswith('!'):
        inside = '^' + inside[1:]
      elif inside.startswith('^'):
        inside = '\\' + inside
      out.append(f'[{inside}]')
    else:
      out.append('\\' + c if c in '\\.^$+{}()|[]*?' else c)
  return '^(?:' + ''.join(out) + ')$'


def match_sql(filters: dict, prefix: str, name: str = 'only') -> Tuple[str, dict]:
  """
  (SQL, its parameters): true for the inputs whose metadata matches all of `filters`, like qaboard.iterators.match:
  a list matches any of its filters; text is a comparison (">=800", "<3", "==1": of numbers, and text that reads as
  one) or a wildcard pattern in any case ("*night*"); a mapping filters the keys of a nested mapping; other values
  (numbers, true, false) are equal.
  A key the input doesn't have is "" for patterns. `input_path` and `rel_input_path` are the input's full path and
  its path in its database. The SQL names the metadata @META@ (jsonb), and the paths @FULL_PATH@ and @PATH@.
  Never NULL: `NOT (sql)` is what `exclude` needs.
  """
  import json
  params: dict = {}
  leaves = [0]

  def param(value) -> str:
    key = f"{prefix}_{len(params)}"
    params[key] = value
    return f":{key}"

  def leaf() -> None:
    leaves[0] += 1
    if leaves[0] > MAX_MATCH_LEAVES:
      raise CollectionError(f"`{name}` has more than {MAX_MATCH_LEAVES} filters")

  def text(value: str) -> str:
    if len(value) > MAX_METADATA_TEXT * 5:
      raise CollectionError(f"`{name}` has a filter of more than {MAX_METADATA_TEXT * 5} characters")
    return value

  def of(value: str, wanted, depth: int) -> str:
    """`value`: a jsonb expression, NULL when the input doesn't have the key"""
    if depth > MAX_MATCH_DEPTH:
      raise CollectionError(f"`{name}` is nested more than {MAX_MATCH_DEPTH} levels")
    if isinstance(wanted, list):
      return "(" + " OR ".join(of(value, w, depth + 1) for w in wanted) + ")" if wanted else "FALSE"
    if isinstance(wanted, dict):
      keys = [of(f"({value} -> {param(text(str(k)))})", w, depth + 1) for k, w in wanted.items()]
      if not keys:
        return "TRUE"
      # an input without the mapping doesn't match (`if value_filter and not value: return False`)
      return f"(coalesce(jsonb_typeof({value}) = 'object' AND {value} <> '{{}}'::jsonb, FALSE) AND " + " AND ".join(keys) + ")"
    leaf()
    if isinstance(wanted, str):
      comparison = COMPARISON.match(text(wanted))
      if comparison:
        operator, number = comparison.groups()
        try:
          number = float(number)
        except ValueError:
          raise CollectionError(f"`{name}`: {wanted!r} compares with something that isn't a number. Patterns can't start with =, < or >.")
        if number != number or number in (float('inf'), float('-inf')):
          raise CollectionError(f"`{name}`: {wanted!r} isn't a number to compare with")
        operator = '=' if operator == '==' else operator
        text_value = f"({value} #>> '{{}}')"
        return f"coalesce({numeric_sql(value, text_value)} {operator} CAST({param(number)} AS numeric), FALSE)"
      return f"(coalesce({value} #>> '{{}}', '') ~* {param(wildcard_regex(wanted))})"
    try:
      return f"coalesce({value} = CAST({param(json.dumps(wanted))} AS jsonb), FALSE)"
    except (TypeError, ValueError):
      raise CollectionError(f"`{name}` has a filter that isn't JSON: {wanted!r}")

  clauses = []
  for key, wanted in filters.items():
    key = text(str(key))
    value = f"to_jsonb({FULL_PATH})" if key == 'input_path' else f"to_jsonb({PATH})" if key == 'rel_input_path' else f"({META} -> {param(key)})"
    clauses.append(of(value, wanted, 1))
  return ("(" + " AND ".join(clauses) + ")" if clauses else "TRUE"), params


def clean_page(limit, offset, default_limit: int = DEFAULT_LIMIT, max_limit: int = MAX_LIMIT) -> Tuple[int, int]:
  def number(value, default):
    if value is None or value == '':
      return default
    try:
      return int(value)
    except (TypeError, ValueError):
      raise CollectionError("`limit` and `offset` must be numbers")
  limit, offset = number(limit, default_limit), number(offset, 0)
  return max(1, min(limit, max_limit)), max(0, min(offset, MAX_OFFSET))


def clean_sort(sort) -> str:
  if sort in (None, ''):
    return 'last_run'
  if not isinstance(sort, str):
    raise CollectionError(f"`sort` is one of {', '.join(SORTS)}, or meta:<key>, meta_desc:<key>")
  kind, _, key = sort.partition(':')
  if kind in META_SORTS and key and len(key) <= MAX_SORT_KEY_LENGTH and '\0' not in key:
    return sort
  if sort not in SORTS:
    raise CollectionError(f"`sort` is one of {', '.join(SORTS)}, or meta:<key>, meta_desc:<key>")
  return sort


def flag(value, default: bool) -> bool:
  if value is None or value == '':
    return default
  return str(value).lower() in ('1', 'true', 'yes', 'on')


def thumbnail_size(value) -> int:
  """The smallest size we make that is at least what's asked"""
  try:
    size = int(value) if value not in (None, '') else DEFAULT_THUMBNAIL_SIZE
  except (TypeError, ValueError):
    size = DEFAULT_THUMBNAIL_SIZE
  for candidate in THUMBNAIL_SIZES:
    if size <= candidate:
      return candidate
  return THUMBNAIL_SIZES[-1]


# What we answer

def iso(date: Optional[datetime.datetime]) -> Optional[str]:
  if date is None:
    return None
  if isinstance(date, str):
    return date
  if date.tzinfo is not None:
    date = date.astimezone(datetime.timezone.utc).replace(tzinfo=None)
  return date.isoformat() + 'Z'


def full_path(database: str, path: str) -> str:
  """
  What users see and copy: the database and the path joined, '/data/night' + 'a.png' => '/data/night/a.png'. Like
  input_catalog.FULL_PATH, which the folders and the search read.
  """
  database, path = str(database or ''), str(path or '')
  if database in ('', '.'):
    return path
  return database.rstrip('/') + '/' + path.lstrip('/')


def input_file(database: str, path: str) -> Optional[str]:
  """
  The absolute path of an input, None if its database isn't an absolute path. An input in a bucket connected for
  inputs (database s3://...): the path that names it for the code that reads files (bucket_inputs.virtual_path),
  where no file is: readers go through `api/files.py` `readable_file` or `bucket_files.local_copy`.
  """
  database, path = str(database or ''), str(path or '')
  if not database.startswith('/'):
    from .. import bucket_inputs
    if bucket_inputs.is_url(database) and bucket_inputs.server_reads(database, path):
      return bucket_inputs.virtual_path(database, path)
    return None
  return (database.rstrip('/') + '/' + path.lstrip('/')) if path else database


def thumbnail_url(input_id, project_id: str, size: Optional[int] = None) -> str:
  """The thumbnail endpoint of an input seen from a project: it needs the project (the ids are sequential)"""
  query = {'project': project_id, **({'size': size} if size is not None else {})}
  return f"/api/v1/inputs/{input_id}/thumbnail?{urlencode(query)}"


def serialize_input(row, project_id: str) -> dict:
  """
  `row`: a mapping with id, database, path, data, and maybe runs, first_run_at, last_run_at, position.
  `project_id`: the project the input is seen from, that its thumbnail_url asks for.
  """
  path = str(row['path'] or '')
  folder, slash, name = path.rpartition('/')
  absolute = input_file(row['database'], path)
  answer = {
    'id': row['id'],
    # what links and calls use (backend/public_ids.py): null for inputs from before public ids
    'public_id': row.get('public_id'),
    'database': row['database'],
    'path': path,
    'name': name if slash else path,
    'folder': folder if slash else '',
    # database/path: the absolute path when the database is one
    'full_path': full_path(row['database'], path),
    'data': row.get('data') or {},
    'runs': int(row.get('runs') or 0),
    'first_run_at': iso(row.get('first_run_at')),
    'last_run_at': iso(row.get('last_run_at')),
    # when the server found its file missing (backend/inputs/files.py), None if it's there or wasn't checked
    'file_missing_since': iso(row.get('file_missing_since')),
    # its dates (backend/inputs/dates.py), None when unknown. No Z: when it was recorded is what the clock said there.
    # Without it, `file_created_at` stands for it, else `first_run_at`
    'recorded_at': row['recorded_at'].isoformat() if row.get('recorded_at') else None,
    'file_created_at': iso(row.get('file_created_at')),
    'file_modified_at': iso(row.get('file_modified_at')),
    # who owns its file, None when the server can't tell or hasn't looked yet
    'file_owner': row.get('file_owner') or None,
    'thumbnail_url': thumbnail_url(row.get('public_id') or row['id'], project_id),
    # the file, under /s/ like runs' output_dir_url: the image viewer and file browser read it from there
    'url': quote(f"/s{absolute}") if absolute else None,
    # the size of its image as shown (EXIF applied), when the server knows it: annotations and regions are in its pixels
    'image_width': row.get('image_width'),
    'image_height': row.get('image_height'),
  }
  if 'position' in row and row['position'] is not None:
    answer['position'] = row['position']
  if row.get('region') is not None:
    # a collection's member about a region of the input (a crop)
    answer['region'] = row['region']
  return answer


def user_of(row, prefix: str = 'created_by_') -> Optional[dict]:
  if row.get(f'{prefix}id') is None:
    return None
  return {'id': row[f'{prefix}id'], 'public_id': row.get(f'{prefix}public_id'), 'user_name': row.get(f'{prefix}user_name'), 'full_name': row.get(f'{prefix}full_name')}


def serialize_collection(row, project_id: Optional[str] = None, favorite: bool = False, pins: Iterable[dict] = (),
                         user_group_ids: Iterable[int] = (), can_edit: bool = False, can_pin_everyone: bool = False,
                         user_id: Optional[int] = None) -> dict:
  """
  `row`: a collection with its latest version's size, its creator, and who saved its latest version (input_catalog.COLLECTION_COLUMNS).
  `project_id`: where it's seen from, for its `ref`. `pins`: [{id, name}], id None for everyone.
  Who can't edit it (e.g. anonymous readers of a public project) only sees the pins for everyone and for their groups:
  the names of the other groups are not theirs to see.
  """
  groups = set(user_group_ids)
  pins = [pin for pin in pins if can_edit or pin['id'] is None or pin['id'] in groups]
  return {
    'id': row['id'],
    # what links and calls use (backend/public_ids.py): null for collections from before public ids
    'public_id': row.get('public_id'),
    'project': row['project_id'],
    'name': row['name'],
    'description': row.get('description') or '',
    'created_by': user_of(row),
    # who saved the latest version
    'updated_by': user_of(row, 'updated_by_'),
    'created_at': iso(row.get('created_at')),
    'updated_at': iso(row.get('updated_at')),
    'archived': row.get('archived_at') is not None,
    'archived_at': iso(row.get('archived_at')),
    'latest_version': row['latest_version'],
    'size': int(row.get('size') or 0),
    'favorite': bool(favorite),
    'pinned_for': pins,
    # pinned for everyone, or for one of the user's groups: listed first in the sidebar
    'pinned': any(pin['id'] is None or pin['id'] in groups for pin in pins),
    'can_edit': bool(can_edit),
    # false: personal, only its creator sees it (`mine`)
    'shared': is_shared(row),
    'mine': is_owner(row, user_id),
    # owners of its project pin it for everyone; developers (can_edit) for their own groups
    'can_pin_everyone': bool(can_pin_everyone),
    'ref': ref_of(row['name'], row['project_id'], project_id),
    'inherited': bool(project_id) and project_id != row['project_id'],
  }


# Personal collections: seen and edited by their creator only, like personal milestones. Shared ones belong to the
# project: developers edit them (collections.write).

def is_shared(row) -> bool:
  return bool(row.get('shared', True))


def is_owner(row, user_id: Optional[int]) -> bool:
  return user_id is not None and row.get('created_by_id') == user_id


def is_visible_to(row, user_id: Optional[int]) -> bool:
  return is_shared(row) or is_owner(row, user_id)


def name_taken_message(project_id: str, name: str, taken: Optional[dict], user_id: Optional[int]) -> Tuple[str, bool]:
  """
  (what to say, whether the user sees the collection that has the name). Names are unique per project, personal
  collections included: of someone else's personal one, we say the name is taken, not by which, nor that it's theirs.
  """
  if taken is not None and not is_visible_to(taken, user_id):
    return f"The name {name} is taken in {project_id}, by a collection you don't see (someone's personal one): pick another.", False
  return f"{project_id} already has a collection named {name}.", True


def serialize_version(row, changes: Optional[dict] = None) -> dict:
  """`changes`: {version: catalog.version_changes'}"""
  return {
    'version': row['version'],
    'created_by': user_of(row),
    'created_at': iso(row.get('created_at')),
    'notes': row.get('notes') or '',
    'size': int(row.get('size') or 0),
    **((changes or {}).get(row['version']) or {}),
  }


def batch_name(name: str) -> str:
  """A `qa batch` name for a collection: its last segment, e.g. night/hard cases => hard-cases"""
  last = name.split('/')[-1]
  return re.sub(r'[^A-Za-z0-9._-]+', '-', last).strip('-') or 'collection'


def export_yaml(name: str, collection_project: str, project_id: Optional[str], version: Optional[int], size: int,
                latest_version: Optional[int] = None) -> str:
  """A batch that runs on the collection, as the web app shows it: for a batch file (listed in qaboard.yaml's inputs.batches)"""
  ref = ref_of(name, collection_project, project_id or collection_project, version)
  if version:
    about = f"version {version}, {size:,} input{'s' if size != 1 else ''}"
  else:
    about = f"the latest version when the batch starts (now {latest_version or '?'}, {size:,} input{'s' if size != 1 else ''})"
  body = yaml.safe_dump({batch_name(name): {'collections': [ref]}}, sort_keys=False, default_flow_style=False, allow_unicode=True)
  return (
    f"# The collection {name} of {collection_project}: {about}.\n"
    f"# In a batch file that qaboard.yaml lists in inputs.batches, then: qa batch {batch_name(name)}\n"
    f"{body}"
  )


def stale_error(base_version: Optional[int], latest_version: int) -> dict:
  return {
    "error": f"Someone saved version {latest_version} meanwhile: reload to see it, or save anyway.",
    "reason": "stale_version",
    "base_version": base_version,
    "latest_version": latest_version,
  }


def clean_group_id(value) -> Optional[int]:
  """
  The group of a pin: its integer or public id (backend/public_ids.py), None for everyone. Query strings send it as
  text ('' or 'null': everyone). Public ids no group has are 0: no group.
  """
  from ..public_ids import parse_ref, id_of, MISSING
  if value is None or value in ('', 'null', 'everyone'):
    return None
  parsed = parse_ref(value)
  if parsed is None or parsed == ('id', 0):
    raise CollectionError("`group` must be a group id, or null for everyone")
  if parsed[0] == 'id':
    return int(parsed[1])
  from ..models import Group
  found = id_of(Group, value)
  return MISSING if found is None else found
