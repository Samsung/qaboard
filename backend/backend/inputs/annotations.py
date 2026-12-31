"""
What annotations of inputs are, without the database (docs/rfcs/input-annotations.md, docs/design/annotations.md): validating
what clients send (set names, regions, labels, descriptions, colors, methods), who sees and writes what, and what we answer. The
SQL is in backend/inputs/annotation_catalog.py, the API in api/input_annotations.py, the tables in models/Annotation.py.
Annotations of other apps (read-only sources a site installs) are backend/annotations.py's.

An annotation is about a region of an input (a box, or some time of a sound or a video), and says {labels, description (why it's there,
what to look at), color, attributes (what tools and scripts say)}. The same names everywhere: the API, qaboard.annotations, run()'s context.
"""
import datetime
import fnmatch
import json
import re
from typing import Dict, Optional, List, Sequence, Tuple

# is_visible_to: re-exported for the API, like is_shared and is_owner
from ..access.policy import prefixes
from ..clock import utcnow
from .collections import CollectionError, normalize_name, user_of, iso, is_shared, is_owner, is_visible_to, clean_times, clean_pixels, goes_out, MAX_NAME, REGION_COORDINATES, REGION_TIMES  # noqa: F401
from qaboard.conventions import is_id
from qaboard.matching import REGION_TYPES
from qaboard.run_annotations import MAX_ATTRIBUTES_KEPT, MAX_KEPT, MAX_SETS_USED


# per input and set, of those not deleted: more answers 413
MAX_ANNOTATIONS = 10_000
# labels of a box
MAX_LABELS = 50
MAX_LABEL = 100
MAX_TEXT = 10_000
MAX_MODEL_NAME = 100
MAX_DESCRIPTION = 20_000
# coordinates: images are never this big, and it stays far from integer overflows
MAX_COORDINATE = 1_000_000
METHODS = ('manual', 'script', 'import')
# Who sees a set, by default everyone who can open the input, from any project. Else from a project and those under it, or only its creator
VISIBILITIES = ('everyone', 'project', 'personal')
# Who writes annotations in it: its creator, or everyone who sees it
EDITORS = ('creator', 'everyone')
# what they were called, and what scripts may still send: ignored, a set would be seen by more people than they ask
RENAMED = {'kind': '`visibility`: ' + ', '.join(VISIBILITIES), 'others_can_edit': '`editors`: ' + ' or '.join(EDITORS)}
# labels autocomplete
DEFAULT_LABELS = 20
MAX_LABELS_LISTED = 200
MAX_LABEL_QUERY = 100
# what the history keeps, before and after each change
SNAPSHOT = ('region', 'labels', 'description', 'color', 'attributes', 'method')
# What a region is, `type` in every region (REGION_TYPES): so that clients know what they can't read when others come (a `span` of a
# text...): batches stop, instead of scoring without them. So a key that narrows a region (an angle, a frame) comes with a new type. Each type has its own keys:
# - bbox: x, y, w, h, in the input's pixels as shown (of a video: during all of it)
# - interval: start, end, in seconds, of a sound or a video. With x, y, w, h too, or none of them for the whole picture
# annotations of tools and scripts can say more: {occluded: true, score: 0.9}
MAX_ATTRIBUTES = 50
MAX_ATTRIBUTES_SIZE = 10_000
REGION_SIZE = ('image_width', 'image_height')
REGION_KEYS = {
  'bbox': (*REGION_COORDINATES, *REGION_SIZE),
  'interval': (*REGION_TIMES, *REGION_COORDINATES, *REGION_SIZE),
}


class AnnotationError(CollectionError):
  """What's wrong with what a client sent, and the HTTP status to answer"""


# Set names: like collections'

def normalize_set_name(name) -> str:
  """' review / flare ' => 'review/flare', like collections' names (input_collections.normalize_name)"""
  if not isinstance(name, str) or not name.strip(' /'):
    raise AnnotationError("Sets need a name, e.g. review/flare", reason='invalid_name')
  try:
    return normalize_name(name)
  except CollectionError as e:
    raise AnnotationError(str(e), e.status, e.reason)


def clean_ref(value, name: str):
  """
  An id clients send (a set's, an annotation's): its integer id or its public id (backend/public_ids.py), as
  public_ids.parse_ref reads it. The API turns it into the integer id with public_ids.id_of.
  """
  from ..public_ids import parse_ref
  if isinstance(value, dict):
    value = value.get('public_id') or value.get('id')
  parsed = parse_ref(value) if value is not None and not isinstance(value, bool) else None
  if parsed is None or (isinstance(parsed[1], int) and parsed[1] <= 0):
    raise AnnotationError(f"`{name}` must be an id")
  return parsed[1]


def clean_refs(value, name: str = 'sets') -> Optional[list]:
  """'1,abc...' or [1, 'abc...'] => the ids, without duplicates; None when not given"""
  if value is None or value == '':
    return None
  items = value.split(',') if isinstance(value, str) else value
  if not isinstance(items, list):
    raise AnnotationError(f"`{name}` must be a list of ids, e.g. 1,2")
  refs: list = []
  for item in items:
    if isinstance(item, str):
      item = item.strip()
      if not item:
        continue
    item = clean_ref(item, name)
    if item not in refs:
      refs.append(item)
  return refs[:1000]


# Regions

def integer(value, name: str, minimum: int) -> int:
  # True is an int in Python, not a coordinate; 3.0 is fine
  if isinstance(value, float) and value.is_integer():
    value = int(value)
  if isinstance(value, bool) or not isinstance(value, int):
    raise AnnotationError(f"`{name}` must be an integer, in the input's pixels", reason='invalid_region')
  if value < minimum or value > MAX_COORDINATE:
    raise AnnotationError(f"`{name}` must be from {minimum} to {MAX_COORDINATE:,}", reason='invalid_region')
  return value


def region_type(value: dict) -> str:
  """A region's type, `bbox` when it isn't said. Raises AnnotationError for those we don't know"""
  kind = value.get('type') or 'bbox'
  if kind not in REGION_TYPES:
    raise AnnotationError(f"`region.type` is one of: {', '.join(REGION_TYPES)}", reason='unknown_region_type')
  return kind


def inside(region: dict, width: Optional[int], height: Optional[int]):
  if width is not None and height is not None and goes_out(region, width, height):
    raise AnnotationError(f"The box goes out of the image ({width}x{height}): x + w and y + h are at most its width and height", reason='invalid_region')


def clean_region(value, current: Optional[dict] = None) -> dict:
  """
  {type: 'bbox', x, y, w, h} (w, h > 0) and {image_width, image_height} (both or none) from `value`: all of x, y, w, h,
  or with `current` (the region edited) those sent; edits keep the size it was drawn on. Inside the image when its
  size is known.
  {type: 'interval', start, end} (seconds) the same way, with or without a box: x, y, w, h all null take it off.
  """
  if not isinstance(value, dict):
    raise AnnotationError("`region` must be {x, y, w, h} in the input's pixels, or an interval's {type, start, end} in seconds", reason='invalid_region')
  kind = region_type(value) if value.get('type') or current is None else current.get('type') or 'bbox'
  if current is not None and kind != (current.get('type') or 'bbox'):
    raise AnnotationError(f"This region is of type {current.get('type') or 'bbox'}: a region's type doesn't change, add another region", reason='invalid_region')
  unknown = [str(k) for k in value if k not in ('type', *REGION_KEYS[kind])]
  if unknown:
    raise AnnotationError(f"`region` has unknown keys: {', '.join(unknown[:5])}. A region of type {kind} has {', '.join(REGION_KEYS[kind])}", reason='invalid_region')
  region: dict = {'type': kind}
  if kind == 'interval':
    region.update(clean_times(value, current, 'region.', AnnotationError))
    sent = [key for key in REGION_COORDINATES if value.get(key) is not None]
    removed = [key for key in REGION_COORDINATES if key in value and value[key] is None]
    if current is not None and removed and len(removed) < len(REGION_COORDINATES):
      raise AnnotationError("Send `x`, `y`, `w`, `h` all null to take the box off, else only those that change", reason='invalid_region')
    if current is not None and (removed or current.get('x') is None):
      current = None  # its box goes, or is new
    if not sent and current is None:
      return region  # the whole picture: no size to say
  for key in REGION_COORDINATES:
    if value.get(key) is not None:
      region[key] = clean_pixels(value[key], key, error=AnnotationError)
    elif current is None:
      raise AnnotationError(f"`region.{key}` is required: x, y, w, h in the input's pixels{', or none of them for the whole picture' if kind == 'interval' else ''}", reason='invalid_region')
    else:
      region[key] = current[key]
  if current is None:
    sizes = {key: integer(value[key], key, 1) for key in REGION_SIZE if value.get(key) is not None}
    if len(sizes) == 1:
      raise AnnotationError("Send both `image_width` and `image_height`, or neither", reason='invalid_region')
  else:
    sizes = {key: current[key] for key in REGION_SIZE if current.get(key) is not None}
  region.update(sizes)
  inside(region, region.get('image_width'), region.get('image_height'))
  return region


def with_input_size(region: dict, width: Optional[int], height: Optional[int]) -> dict:
  """
  A region checked against the input's size as the server recorded it (None: unknown): a region drawn on another size
  (a preview's pixels: a client that didn't convert them) is refused, one without a size gets the input's, and it
  must be inside it. Nothing to check of an interval without a box. Raises AnnotationError.
  """
  if width is None or height is None or region.get('x') is None:
    return region
  sent = (region.get('image_width'), region.get('image_height'))
  if sent != (None, None) and sent != (width, height):
    raise AnnotationError(
      f"The input is {width}x{height}, not {sent[0]}x{sent[1]}: send the box in the input's own pixels (a preview's"
      " pixels are scaled by the input's size over the preview's).", reason='image_size_mismatch')
  region = {**region, 'image_width': width, 'image_height': height}
  inside(region, width, height)
  return region


# Labels, descriptions, colors, method

COLOR = re.compile(r'#(?:[0-9a-f]{3}|[0-9a-f]{6})')


def clean_color(value) -> Optional[str]:
  """"#E5484D" => "#e5484d", "Tomato" => "tomato": a color CSS knows, None for the automatic one"""
  if value is None or value == '':
    return None
  from PIL import ImageColor
  color = value.strip().lower() if isinstance(value, str) else ''
  if not COLOR.fullmatch(color) and color not in ImageColor.colormap:
    raise AnnotationError("`color` is like #e5484d, or a color's name, e.g. tomato", reason='invalid_color')
  return color


def is_text(value: str) -> bool:
  """Whether PostgreSQL can keep it: not half of an emoji (a lone surrogate, which JSON can have)"""
  try:
    value.encode()
  except UnicodeEncodeError:
    return False
  return True


def clean_label(item) -> str:
  if not isinstance(item, str) or not is_text(item):
    raise AnnotationError("Labels are strings" + (", of valid characters" if isinstance(item, str) else ""), reason='invalid_labels')
  label = re.sub(r'\s+', ' ', item.replace('\x00', '')).strip()
  if len(label) > MAX_LABEL:
    raise AnnotationError(f"Labels have at most {MAX_LABEL} characters: \"{label[:30]}...\"", reason='invalid_labels')
  return label


def clean_attributes(value) -> Optional[dict]:
  """{name: any JSON value}: what a tool or a script says besides labels, e.g. {occluded: true, score: 0.9}"""
  if value is None:
    return None
  if not isinstance(value, dict) or not all(key.strip() and len(key) <= MAX_LABEL for key in value):
    raise AnnotationError(f"`attributes` is an object, its names of at most {MAX_LABEL} characters", reason='invalid_attributes')
  try:
    # PostgreSQL's JSON has neither NaN, null characters nor lone surrogates
    text = json.dumps(value, allow_nan=False, ensure_ascii=False)
    text.encode()
  except ValueError:
    raise AnnotationError("`attributes` must be valid JSON, without NaN nor infinite numbers", reason='invalid_attributes')
  if '\\u0000' in text:
    raise AnnotationError("`attributes` can't have null characters", reason='invalid_attributes')
  if len(value) > MAX_ATTRIBUTES or len(text) > MAX_ATTRIBUTES_SIZE:
    raise AnnotationError(f"`attributes` has at most {MAX_ATTRIBUTES} names, and {MAX_ATTRIBUTES_SIZE:,} characters as JSON", status=413, reason='too_long')
  return value or None


def clean_labels(value) -> List[str]:
  """The labels, as they were given: trimmed, without empty ones nor duplicates"""
  if value is None:
    return []
  if not isinstance(value, list):
    raise AnnotationError("`labels` must be a list of strings", reason='invalid_labels')
  labels = [label for label in dict.fromkeys(clean_label(item) for item in value) if label]
  if len(labels) > MAX_LABELS:
    raise AnnotationError(f"Annotations have at most {MAX_LABELS} labels: {len(labels)} were sent", reason='invalid_labels')
  return labels


def clean_description(value) -> str:
  if value is None:
    return ''
  if not isinstance(value, str) or not is_text(value):
    raise AnnotationError("`description` must be a string" + (", of valid characters" if isinstance(value, str) else ""), reason='invalid_description')
  description = value.replace('\x00', '').strip()
  if len(description) > MAX_TEXT:
    raise AnnotationError(f"Descriptions have at most {MAX_TEXT:,} characters", status=413, reason='too_long')
  return description


def clean_said(body: dict) -> dict:
  """What clients say of an annotation besides its region: those of {labels, description, color, attributes} that they sent. An edit keeps the others"""
  unknown = [name for name in ('key', 'value') if name in body]
  if unknown:
    # what an older script sends would be lost without a word
    raise AnnotationError(f"`{unknown[0]}` doesn't exist: send labels, description, color and attributes", reason='unknown_field')
  clean = {'labels': clean_labels, 'description': clean_description, 'color': clean_color, 'attributes': clean_attributes}
  return {name: cleaner(body[name]) for name, cleaner in clean.items() if name in body}


def is_color(value) -> bool:
  try:
    return clean_color(value) is not None
  except AnnotationError:
    return False


def said_of_box(annotation, annotation_set) -> dict:
  """
  What's kept of a box besides its region, when something uses it: {id, labels, description?, color?, attributes?, version}. Its color, else its set's.
  Like the items of qaboard.annotations.find()
  """
  color = annotation.get('color') or annotation_set.get('color')
  return {'id': annotation.get('public_id') or annotation['id'], 'labels': list(annotation.get('labels') or []),
          **({'description': annotation['description']} if annotation.get('description') else {}), **({'color': color} if color else {}),
          **({'attributes': annotation['attributes']} if annotation.get('attributes') else {}), 'version': annotation['version']}


def changes_since(saved: dict, annotation) -> List[str]:
  """
  What changed of a box since a collection saved its region (`saved`, a member's: its `annotation` is what was said of the box
  then): some of moved (or resized), relabeled, described; or deleted. Not its color. Regions saved before QA-Board kept
  what was said of the box only say moved and deleted.
  """
  if annotation.get('deleted_at') is not None:
    return ['deleted']
  then, now = saved.get('annotation'), said_of_box(annotation, {})
  changes = []
  if any(saved.get(key) != (annotation.get('region') or {}).get(key) for key in (*REGION_COORDINATES, *REGION_TIMES)):
    changes.append('moved')
  if isinstance(then, dict) and 'labels' in then:
    if then['labels'] != now['labels']:
      changes.append('relabeled')
    if (then.get('description') or '') != (now.get('description') or ''):
      changes.append('described')
  return changes


def annotations_of_run(value) -> List[dict]:
  """
  The annotations a run says it's about ([{id, set, project, labels, description, color, attributes, version, region}], `annotations` in qaboard/payloads.py): the
  entries that look like one, with what we know of them. Of a region we keep any type: clients skip those they don't know
  """
  from ..public_ids import parse_ref
  found = []
  for item in value[:MAX_KEPT] if isinstance(value, list) else []:
    ref = item.get('id') if isinstance(item, dict) else None
    parsed = parse_ref(ref) if ref is not None and not isinstance(ref, bool) else None
    if parsed is None:
      continue
    set_name, project, labels, version, region = (item.get(key) for key in ('set', 'project', 'labels', 'version', 'region'))
    description, color, attributes = item.get('description'), item.get('color'), item.get('attributes')
    found.append({
      'id': parsed[1],
      **({'set': set_name[:MAX_NAME]} if isinstance(set_name, str) and set_name else {}),
      **({'project': project[:MAX_NAME]} if isinstance(project, str) and project else {}),
      **({'labels': [label[:MAX_LABEL] for label in labels if isinstance(label, str) and label][:MAX_LABELS]} if isinstance(labels, list) else {}),
      **({'description': description[:MAX_TEXT]} if isinstance(description, str) and description else {}),
      **({'color': color} if is_color(color) else {}),
      **({'attributes': attributes} if isinstance(attributes, dict) and attributes and len(json.dumps(attributes)) <= 2 * MAX_ATTRIBUTES_KEPT else {}),
      **({'version': version} if isinstance(version, int) and not isinstance(version, bool) else {}),
      **({'region': region} if isinstance(region, dict) and isinstance(region.get('type'), str) and len(json.dumps(region)) <= MAX_ATTRIBUTES_SIZE else {}),
    })
  return found


def annotations_used_of_run(value) -> Optional[dict]:
  """
  {version, digest, count, sets?, at?} of all the annotations a run got (`annotations_used`, qaboard/run_annotations.py), None for what isn't.
  `sets`: the public ids of their sets. `at`: when the server gave them. Not in the digest, what comparisons read
  """
  version, digest, count = (value.get(key) for key in ('version', 'digest', 'count')) if isinstance(value, dict) else (None, None, None)
  is_count = lambda n: isinstance(n, int) and not isinstance(n, bool) and n >= 0  # noqa: E731
  if not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{16}', digest) or not is_count(version) or not is_count(count):
    return None
  sets, at = value.get('sets'), value.get('at')
  return {'version': version, 'digest': digest, 'count': count,
          **({'sets': sets[:MAX_SETS_USED]} if isinstance(sets, list) and sets and all(isinstance(s, str) and is_id(s) for s in sets) else {}),
          **({'at': at} if isinstance(at, str) and re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d{1,6})?Z', at) else {})}


def clean_method(value) -> str:
  """manual (default), script, import, or model:<name>"""
  if value is None or value == '':
    return 'manual'
  if isinstance(value, str):
    value = value.strip()
    if value in METHODS:
      return value
    if value.startswith('model:'):
      name = value[len('model:'):].strip()
      if name and len(name) <= MAX_MODEL_NAME and name.isprintable():
        return f"model:{name}"
  raise AnnotationError(f"`method` is one of {', '.join(METHODS)}, or model:<name> (at most {MAX_MODEL_NAME} characters)", reason='invalid_method')


def clean_version(value, required: bool = True) -> Optional[int]:
  """The version an edit starts from"""
  if value is None or value == '':
    if required:
      raise AnnotationError("`version` is required: the version of the annotation your change starts from", reason='version_required')
    return None
  if isinstance(value, str) and value.strip().isdecimal():
    value = int(value.strip())
  if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > 2**31 - 1:
    raise AnnotationError("`version` must be a version number, from 1")
  return value


# POST /annotations/find: how many names, labels and inputs a request asks for, and annotations per page
MAX_SETS_ASKED = 200
MAX_LABELS_ASKED = 200
MAX_INPUTS_ASKED = 5_000
MAX_ANNOTATIONS_FOUND = 5_000
# folders of an input's path, for names_of_file: deeper ones are only looked for as they were sent
MAX_FOLDERS = 40


def clean_strings(value, name: str, most: int) -> Optional[List[str]]:
  """The names people ask for: a list, or a single one. None when they don't ask"""
  if value is None:
    return None
  items = [value] if isinstance(value, str) else value
  if not isinstance(items, list) or not all(isinstance(item, str) and item.strip() and '\x00' not in item for item in items):
    raise AnnotationError(f"`{name}` must be a list of names", reason=f'invalid_{name}')
  if len(items) > most:
    raise AnnotationError(f"`{name}` has at most {most:,} names: {len(items):,} were sent", status=413, reason='too_many')
  return items


def clean_asked_inputs(value) -> Optional[List[Tuple[str, str]]]:
  """[(database, path)] of the inputs asked for, named as runs name them. None when they don't ask for some"""
  if value is None:
    return None
  if not isinstance(value, list) or not all(
    isinstance(i, dict) and isinstance(i.get('database'), str) and isinstance(i.get('path'), str) and i['path'] and '\x00' not in i['database'] + i['path'] for i in value
  ):
    raise AnnotationError("`inputs` must be a list of {database, path}", reason='invalid_inputs')
  if len(value) > MAX_INPUTS_ASKED:
    raise AnnotationError(f"At most {MAX_INPUTS_ASKED:,} inputs per request: {len(value):,} were sent", status=413, reason='too_many')
  return list(dict.fromkeys((i['database'], i['path']) for i in value))


def clean_path(name: str) -> str:
  return '/'.join(part.strip() for part in name.split('/') if part.strip())


# `labels/cars@2027-09-01`: the names of sets have no @ (collections.normalize_name)
SET_DATE = re.compile(r'\d{4}-\d\d-\d\d([T ]\d\d:\d\d(:\d\d(\.\d{1,6})?)?(Z|[+-]\d\d:?\d\d)?)?')


def name_and_date(asked: str, now: datetime.datetime) -> Tuple[str, Optional[datetime.datetime]]:
  """
  What `sets` asks for: ('labels/cars', None), or with the time (UTC, without a time zone like the database's) whose annotations are wanted: `labels/cars@2027-09-01`,
  all of that day, or `labels/cars@2027-09-01T14:05Z`. UTC when no time zone is said. Only the past: what's asked for always gives the same
  """
  name, at_sign, text = asked.partition('@')
  name, text = clean_path(name), text.strip()
  if not at_sign:
    return name, None
  try:
    if not SET_DATE.fullmatch(text):
      raise ValueError(text)
    at = datetime.datetime.fromisoformat(text)
    if at.tzinfo is not None:
      at = at.astimezone(datetime.timezone.utc).replace(tzinfo=None)
    if len(text) == len('2027-09-01'):
      at += datetime.timedelta(days=1, microseconds=-1)
  except (ValueError, OverflowError):
    raise AnnotationError(f"{asked}: after the @, write a date, {name}@2027-09-01 (all of that day, UTC), or a time, {name}@2027-09-01T14:05Z", reason='invalid_date') from None
  if at > now:
    example = f"{name}@{now.strftime('%Y-%m-%dT%H:%MZ')}"
    raise AnnotationError(f"{asked}: that day isn't over yet (UTC), its annotations can still change. Write the time: {example}" if at.date() == now.date() and len(text) == len('2027-09-01')
                          else f"{asked}: that's in the future. To keep the annotations of now: {example}", reason='invalid_date')
  return name, at


def name_then(annotation_set: dict, at: datetime.datetime, names: Sequence[dict]) -> str:
  """The set's name at that time. `names`: annotation_catalog.names_ever()"""
  had = [row for row in names if row['set_id'] == annotation_set['id'] and row['since'] <= at]
  return max(had, key=lambda row: (row['since'], row['id']))['name'] if had else annotation_set['name']


def choose_sets(rows: List[dict], asked: Optional[List[str]], personal_sets: str = 'all', old_names: Optional[Dict[str, int]] = None,
                names: Sequence[dict] = (), now: Optional[datetime.datetime] = None) -> Tuple[List[dict], List[str]]:
  """
  (the sets of `rows` that are asked for, the names that no set has). Without `asked`: all but the archived. A name can
  be a set's public id, a name it had before it was renamed (`old_names`: {name: set id}), or a pattern, whose * matches / too: `noise/*`.
  Archived sets only answer to their exact name, or their id.
  `personal_sets`: 'named' leaves out the personal ones, but by their exact name: what batches ask, for their results not to depend on
  who starts them.
  With a date (name_and_date), sets have `at`, and are those of then (`names`: annotation_catalog.names_ever()): a name leads to the set it led to, and a pattern leaves out
  the sets made since, and keeps those renamed or archived since. Who sees them is always as now.
  """
  shared = rows if personal_sets != 'named' else [row for row in rows if row['visibility'] != 'personal']
  current = [row for row in shared if row.get('archived_at') is None]
  if asked is None:
    return current, []
  now = now or utcnow()
  # where namespaces have their own names, theirs comes before the server's
  by_name = {row['name']: row for row in sorted(rows, key=lambda row: bool(row.get('scope')))}
  by_id = {row['id']: row for row in rows}
  by_public_id = {row['public_id']: row for row in rows if row.get('public_id')}

  def exactly(name: str, at: Optional[datetime.datetime]) -> Tuple[Optional[dict], bool]:
    """(the set with this name, whether the name is known: maybe of a set that isn't seen)"""
    led_to = [] if at is None else [n for n in names if n['name'] == name and n['since'] <= at and (n['until'] is None or n['until'] > at)]
    if led_to:
      return by_id.get(max(led_to, key=lambda n: bool(n['scope']))['set_id']), True
    # a name that looks like an id is a name
    return by_name.get(name) or by_id.get((old_names or {}).get(name)) or by_public_id.get(name), False

  chosen: Dict[int, dict] = {}
  by_pattern: Dict[int, dict] = {}
  missing = []
  def choose(into: Dict[int, dict], row: dict, at: Optional[datetime.datetime]):
    before = into.setdefault(row['id'], row if at is None else {**row, 'at': at})
    if before.get('at') != at:
      raise AnnotationError(f"{row['name']} is asked for at two dates in `sets`: keep one", reason='invalid_sets')

  for text in asked:
    name, at = name_and_date(text, now)
    exact, is_a_name = exactly(name, at)
    if exact:
      if at is not None and exact['created_at'] > at:
        raise AnnotationError(f"{text}: {exact['name']} didn't exist yet, it was made on {exact['created_at']:%Y-%m-%d at %H:%M} (UTC)", reason='invalid_date')
      choose(chosen, exact, at)
      continue
    found = [] if is_a_name else [row for row in current if fnmatch.fnmatchcase(row['name'], name)] if at is None else [
      row for row in shared if row['created_at'] <= at and (row.get('archived_at') is None or row['archived_at'] > at) and fnmatch.fnmatchcase(name_then(row, at, names), name)]
    if not found:
      missing.append(text)
    for row in found:
      choose(by_pattern, row, at)
  # what's said of one set wins over a pattern's date
  return [*chosen.values(), *(row for set_id, row in by_pattern.items() if set_id not in chosen)], missing


def names_of_file(database: str, path: str) -> List[Tuple[str, str]]:
  """
  Every (database, path) that names the same file: ('/data', 'a/b.raw'), ('/data/a', 'b.raw'), ('/', 'data/a/b.raw')...
  A file ran from two databases is two inputs, and people annotated one of them. Files of the repository and URLs: only as sent.
  """
  parts = [part for part in f"{database}/{path}".split('/') if part]
  if not database.startswith('/') or len(parts) > MAX_FOLDERS:
    return [(database, path)]
  return list(dict.fromkeys([(database, path), *(('/' + '/'.join(parts[:i]), '/'.join(parts[i:])) for i in range(len(parts)))]))


def clean_label_query(value) -> str:
  if not isinstance(value, str):
    return ''
  return re.sub(r'\s+', ' ', value.replace('\x00', '')).strip()[:MAX_LABEL_QUERY]


def clean_label_filter(value) -> Optional[str]:
  """The Inputs page's label filter"""
  label = clean_label_query(value)
  return label or None


def scope_of(project_id: str) -> str:
  """Whose names a project's sets share: like its inputs in shared folders (inputs/scopes.py)"""
  from . import scopes
  return scopes.scope_of(project_id, '/')


# Who sees and writes what: sets are shared like the inputs they're about, their creator edits them

def sees(annotation_set, project_id: str, user_id: Optional[int]) -> bool:
  """
  Whether a set is seen from the project: from everywhere, or from its project and those under it; personal ones by
  their creator only. Where namespaces don't share their inputs, only from its namespace. The same rule as annotation_catalog.VISIBLE.
  """
  return annotation_set.get('scope', '') in ('', scope_of(project_id)) and (annotation_set['project_id'] is None or annotation_set['project_id'] in prefixes(project_id)) and is_visible_to(annotation_set, user_id)


def can_share(annotation_set, user_id: Optional[int], is_admin: bool = False) -> bool:
  """The set itself, its name, color, who sees it, who edits its annotations, archiving it: its creator, and the server's admins (its creator may be gone)"""
  return user_id is not None and (is_owner(annotation_set, user_id) or is_admin)


def can_edit(annotation_set, user_id: Optional[int], is_admin: bool = False) -> bool:
  """Writing annotations in a set one sees: who shares it, else everyone if they said so"""
  return can_share(annotation_set, user_id, is_admin) or (user_id is not None and is_shared(annotation_set) and annotation_set.get('editors') == 'everyone')


def clean_visibility(value) -> str:
  if value not in VISIBILITIES:
    raise AnnotationError(f"`visibility` is one of {', '.join(VISIBILITIES)}: who sees the set", reason='invalid_visibility')
  return value


def clean_editors(value) -> str:
  if value not in EDITORS:
    raise AnnotationError(f"`editors` is one of {', '.join(EDITORS)}: who writes annotations in the set", reason='invalid_editors')
  return value


def refuse_renamed(body: dict):
  if renamed := [name for name in RENAMED if name in body]:
    raise AnnotationError(f"`{renamed[0]}` doesn't exist: send {RENAMED[renamed[0]]}", reason='unknown_field')


def own_set_name(user_name: Optional[str], user_id: int) -> str:
  """The set someone's boxes go to when they didn't pick one, in their own namespace: alice@example.com => alice/annotations"""
  namespace = re.sub(r'[^A-Za-z0-9._-]+', '-', (user_name or '').split('@')[0]).strip('-.')[:MAX_NAME // 2]
  return f"{namespace or f'user-{user_id}'}/annotations"


# What we answer

def serialize_set(row, project_id: Optional[str] = None, user_id: Optional[int] = None, is_admin: bool = False,
                  count: Optional[int] = None) -> dict:
  """
  `row`: annotation_catalog.SET_COLUMNS. `project_id`: where it's seen from (`inherited`). `count`: its annotations where they're
  counted (on one input), else not in the answer: counting every set's annotations for lists cost a scan per request.
  """
  answer = {
    'id': row['id'],
    # what links and calls use (backend/public_ids.py)
    'public_id': row.get('public_id'),
    'project': row['project_id'],
    'name': row['name'],
    # who sees it (VISIBILITIES), and who writes annotations in it (EDITORS)
    'visibility': row['visibility'],
    'editors': row.get('editors') or 'creator',
    'mine': is_owner(row, user_id),
    'description': row.get('description') or '',
    'color': row.get('color'),
    # which of the web app's colors it has without one: the same everywhere, and sets made one after the other differ
    'color_index': row['id'] % 10,
    'created_by': user_of(row),
    'created_at': iso(row.get('created_at')),
    'updated_at': iso(row.get('updated_at')),
    'archived': row.get('archived_at') is not None,
    'archived_at': iso(row.get('archived_at')),
    # write annotations in it
    'can_edit': can_edit(row, user_id, is_admin),
    # rename, describe, color, archive it, decide who sees it and who edits its annotations
    'can_share': can_share(row, user_id, is_admin),
    # restricted to a parent of the project
    'inherited': bool(project_id) and row['project_id'] not in (None, project_id),
  }
  if count is not None:
    answer['count'] = int(count)
  return answer


def serialize_annotation(row, can_edit: bool = False) -> dict:
  """`row`: annotation_catalog.ANNOTATION_COLUMNS"""
  return {
    'id': row['id'],
    'public_id': row.get('public_id'),
    # its set and its input: their ids, next to their public ids (servers that hide integer ids send those as the ids,
    # like the sets' `id`: backend/integer_ids.py)
    'set_id': row['set_id'],
    'set_public_id': row.get('set_public_id'),
    'input_id': row['input_id'],
    'input_public_id': row.get('input_public_id'),
    'region': row.get('region'),
    'labels': list(row.get('labels') or []),
    'description': row.get('description') or '',
    # its own: null for its set's
    'color': row.get('color'),
    'attributes': row.get('attributes'),
    'method': row.get('method') or 'manual',
    'output_id': row.get('output_id'),
    'output_public_id': row.get('output_public_id'),
    'created_by': user_of(row),
    'created_at': iso(row.get('created_at')),
    'updated_by': user_of(row, 'updated_by_'),
    'updated_at': iso(row.get('updated_at')),
    'deleted_at': iso(row.get('deleted_at')),
    'version': row['version'],
    # what the file or tool it was imported from calls it
    'external_id': row.get('external_id'),
    'can_edit': bool(can_edit),
  }


def snapshot(row) -> dict:
  """What the history keeps of an annotation, before and after a change"""
  return {key: row.get(key) for key in SNAPSHOT}


def serialize_change(row) -> dict:
  return {
    'version': row['version'],
    'action': row['action'],
    'changed_by': user_of(row, 'changed_by_'),
    'changed_at': iso(row.get('changed_at')),
    'before': row.get('before'),
    'after': row.get('after'),
  }


def stale_error(row, can_edit: bool = False) -> dict:
  return {
    "error": f"Someone changed this annotation meanwhile (version {row['version']}): reload it, or apply your change to it.",
    "reason": "stale_version",
    "version": row['version'],
    "annotation": serialize_annotation(row, can_edit),
  }

