"""
What facts about inputs are, without the database (docs/rfcs/input-facts.md, docs/design/annotations.md): validating
what clients send (set names, regions, labels, descriptions, colors, methods), who sees and writes what, and what we answer. The
SQL is in backend/inputs/fact_catalog.py, the API in api/input_facts.py, the tables in models/Fact.py.
Annotations of other apps (read-only sources a site installs) are backend/annotations.py's.

Step 1 writes "boxes" only: facts with a region (a box, or some time of a sound or a video), its main label in `key` ('' for a box without labels), the other
labels, a description (why it's there, what to look at) and a color in `value` ({labels, description, color}, null
without any).
"""
import fnmatch
import json
import re
from typing import Optional, List, Tuple

# is_visible_to: re-exported for the API, like is_shared and is_owner
from ..access.policy import prefixes
from .collections import CollectionError, normalize_name, user_of, iso, is_shared, is_owner, is_visible_to, clean_times, clean_pixels, goes_out, MAX_NAME, REGION_COORDINATES, REGION_TIMES  # noqa: F401
from qaboard.matching import REGION_TYPES
from qaboard.run_annotations import MAX_KEPT


# per input and set, of those not deleted: more answers 413
MAX_FACTS = 10_000
# labels of a box, its key included
MAX_LABELS = 50
MAX_LABEL = 100
MAX_TEXT = 10_000
MAX_MODEL_NAME = 100
MAX_DESCRIPTION = 20_000
# coordinates: images are never this big, and it stays far from integer overflows
MAX_COORDINATE = 1_000_000
METHODS = ('manual', 'script', 'import')
# Who sees a set, by default everyone who can open the input, from any project. Else from a project and those under it, or only its creator
KINDS = ('everyone', 'project', 'personal')
# labels autocomplete
DEFAULT_LABELS = 20
MAX_LABELS_LISTED = 200
MAX_LABEL_QUERY = 100
# what the history keeps, before and after each change
SNAPSHOT = ('region', 'key', 'value', 'method')
# What a region is, `type` in every region (REGION_TYPES): so that clients skip those they don't know when others come (a `span`
# of a text...). Each type has its own keys:
# - bbox: x, y, w, h, in the input's pixels as shown (of a video: during all of it)
# - interval: start, end, in seconds, of a sound or a video. With x, y, w, h too, or none of them for the whole picture
# facts of tools and scripts can say more: {occluded: true, score: 0.9}
MAX_ATTRIBUTES = 50
MAX_ATTRIBUTES_SIZE = 10_000
REGION_SIZE = ('image_width', 'image_height')
REGION_KEYS = {
  'bbox': (*REGION_COORDINATES, *REGION_SIZE),
  'interval': (*REGION_TIMES, *REGION_COORDINATES, *REGION_SIZE),
}


class FactError(CollectionError):
  """What's wrong with what a client sent, and the HTTP status to answer"""


# Set names: like collections'

def normalize_set_name(name) -> str:
  """' review / flare ' => 'review/flare', like collections' names (input_collections.normalize_name)"""
  if not isinstance(name, str) or not name.strip(' /'):
    raise FactError("Sets need a name, e.g. review/flare", reason='invalid_name')
  try:
    return normalize_name(name)
  except CollectionError as e:
    raise FactError(str(e), e.status, e.reason)


def clean_ref(value, name: str):
  """
  An id clients send (a set's, a fact's): its integer id or its public id (backend/public_ids.py), as
  public_ids.parse_ref reads it. The API turns it into the integer id with public_ids.id_of.
  """
  from ..public_ids import parse_ref
  if isinstance(value, dict):
    value = value.get('public_id') or value.get('id')
  parsed = parse_ref(value) if value is not None and not isinstance(value, bool) else None
  if parsed is None or (isinstance(parsed[1], int) and parsed[1] <= 0):
    raise FactError(f"`{name}` must be an id")
  return parsed[1]


def clean_refs(value, name: str = 'sets') -> Optional[list]:
  """'1,abc...' or [1, 'abc...'] => the ids, without duplicates; None when not given"""
  if value is None or value == '':
    return None
  items = value.split(',') if isinstance(value, str) else value
  if not isinstance(items, list):
    raise FactError(f"`{name}` must be a list of ids, e.g. 1,2")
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
    raise FactError(f"`{name}` must be an integer, in the input's pixels", reason='invalid_region')
  if value < minimum or value > MAX_COORDINATE:
    raise FactError(f"`{name}` must be from {minimum} to {MAX_COORDINATE:,}", reason='invalid_region')
  return value


def region_type(value: dict) -> str:
  """A region's type, `bbox` when it isn't said. Raises FactError for those we don't know"""
  kind = value.get('type') or 'bbox'
  if kind not in REGION_TYPES:
    raise FactError(f"`region.type` is one of: {', '.join(REGION_TYPES)}", reason='unknown_region_type')
  return kind


def inside(region: dict, width: Optional[int], height: Optional[int]):
  if width is not None and height is not None and goes_out(region, width, height):
    raise FactError(f"The box goes out of the image ({width}x{height}): x + w and y + h are at most its width and height", reason='invalid_region')


def clean_region(value, current: Optional[dict] = None) -> dict:
  """
  {type: 'bbox', x, y, w, h} (w, h > 0) and {image_width, image_height} (both or none) from `value`: all of x, y, w, h,
  or with `current` (the region edited) those sent; edits keep the size it was drawn on. Inside the image when its
  size is known.
  {type: 'interval', start, end} (seconds) the same way, with or without a box: x, y, w, h all null take it off.
  """
  if not isinstance(value, dict):
    raise FactError("`region` must be {x, y, w, h} in the input's pixels, or an interval's {type, start, end} in seconds", reason='invalid_region')
  kind = region_type(value) if value.get('type') or current is None else current.get('type') or 'bbox'
  if current is not None and kind != (current.get('type') or 'bbox'):
    raise FactError(f"This region is of type {current.get('type') or 'bbox'}: a region's type doesn't change, add another region", reason='invalid_region')
  unknown = [str(k) for k in value if k not in ('type', *REGION_KEYS[kind])]
  if unknown:
    raise FactError(f"`region` has unknown keys: {', '.join(unknown[:5])}. A region of type {kind} has {', '.join(REGION_KEYS[kind])}", reason='invalid_region')
  region: dict = {'type': kind}
  if kind == 'interval':
    region.update(clean_times(value, current, 'region.', FactError))
    sent = [key for key in REGION_COORDINATES if value.get(key) is not None]
    removed = [key for key in REGION_COORDINATES if key in value and value[key] is None]
    if current is not None and removed and len(removed) < len(REGION_COORDINATES):
      raise FactError("Send `x`, `y`, `w`, `h` all null to take the box off, else only those that change", reason='invalid_region')
    if current is not None and (removed or current.get('x') is None):
      current = None  # its box goes, or is new
    if not sent and current is None:
      return region  # the whole picture: no size to say
  for key in REGION_COORDINATES:
    if value.get(key) is not None:
      region[key] = clean_pixels(value[key], key, error=FactError)
    elif current is None:
      raise FactError(f"`region.{key}` is required: x, y, w, h in the input's pixels{', or none of them for the whole picture' if kind == 'interval' else ''}", reason='invalid_region')
    else:
      region[key] = current[key]
  if current is None:
    sizes = {key: integer(value[key], key, 1) for key in REGION_SIZE if value.get(key) is not None}
    if len(sizes) == 1:
      raise FactError("Send both `image_width` and `image_height`, or neither", reason='invalid_region')
  else:
    sizes = {key: current[key] for key in REGION_SIZE if current.get(key) is not None}
  region.update(sizes)
  inside(region, region.get('image_width'), region.get('image_height'))
  return region


def with_input_size(region: dict, width: Optional[int], height: Optional[int]) -> dict:
  """
  A region checked against the input's size as the server recorded it (None: unknown): a region drawn on another size
  (a preview's pixels: a client that didn't convert them) is refused, one without a size gets the input's, and it
  must be inside it. Nothing to check of an interval without a box. Raises FactError.
  """
  if width is None or height is None or region.get('x') is None:
    return region
  sent = (region.get('image_width'), region.get('image_height'))
  if sent != (None, None) and sent != (width, height):
    raise FactError(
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
    raise FactError("`color` is like #e5484d, or a color's name, e.g. tomato", reason='invalid_color')
  return color


def clean_label(item) -> str:
  if not isinstance(item, str):
    raise FactError("Labels are strings", reason='invalid_labels')
  label = re.sub(r'\s+', ' ', item.replace('\x00', '')).strip()
  if len(label) > MAX_LABEL:
    raise FactError(f"Labels have at most {MAX_LABEL} characters: \"{label[:30]}...\"", reason='invalid_labels')
  return label


def clean_attributes(value) -> dict:
  """{name: any JSON value}: what a tool or a script says besides labels, e.g. {occluded: true, score: 0.9}"""
  if value is None:
    return {}
  if not isinstance(value, dict) or not all(key.strip() and len(key) <= MAX_LABEL for key in value):
    raise FactError(f"`value.attributes` is an object, its names of at most {MAX_LABEL} characters", reason='invalid_attributes')
  try:
    # PostgreSQL's JSON has neither NaN, null characters nor lone surrogates
    text = json.dumps(value, allow_nan=False, ensure_ascii=False)
    text.encode()
  except ValueError:
    raise FactError("`value.attributes` must be valid JSON, without NaN nor infinite numbers", reason='invalid_attributes')
  if '\\u0000' in text:
    raise FactError("`value.attributes` can't have null characters", reason='invalid_attributes')
  if len(value) > MAX_ATTRIBUTES or len(text) > MAX_ATTRIBUTES_SIZE:
    raise FactError(f"`value.attributes` has at most {MAX_ATTRIBUTES} names, and {MAX_ATTRIBUTES_SIZE:,} characters as JSON", status=413, reason='too_long')
  return value


def clean_key_value(key, value) -> Tuple[str, Optional[dict]]:
  """
  A box's (key, value): its labels, the main one first, in `key` and value's `labels`; its `description` and `color`.
  Labels are trimmed, without empty ones nor duplicates; the first becomes the key ('' when there's none); value is
  {labels?, description?, color?, attributes?} with what's left, null when nothing is. `attributes`: whatever tools say, kept as sent.
  """
  if key is None:
    key = ''
  if value is None:
    value = {}
  if not isinstance(value, dict):
    raise FactError("`value` is {labels: [...], description: \"...\", color: \"...\"} for boxes, or null", reason='invalid_value')
  unknown = [str(k) for k in value if k not in ('labels', 'description', 'color', 'attributes')]
  if unknown:
    raise FactError(f"`value` has unknown keys: {', '.join(unknown[:5])}. They have labels, a description, a color and attributes", reason='invalid_value')
  extra = value.get('labels') or []
  if not isinstance(extra, list):
    raise FactError("`value.labels` must be a list of strings", reason='invalid_labels')
  labels: List[str] = []
  for item in [key, *extra]:
    label = clean_label(item)
    if label and label not in labels:
      labels.append(label)
  if len(labels) > MAX_LABELS:
    raise FactError(f"Boxes have at most {MAX_LABELS} labels: {len(labels)} were sent", reason='invalid_labels')
  description = value.get('description')
  if description is None:
    description = ''
  if not isinstance(description, str):
    raise FactError("`value.description` must be a string", reason='invalid_value')
  description = description.replace('\x00', '').strip()
  if len(description) > MAX_TEXT:
    raise FactError(f"Descriptions have at most {MAX_TEXT:,} characters", status=413, reason='too_long')
  cleaned = {'labels': labels[1:], 'description': description, 'color': clean_color(value.get('color')), 'attributes': clean_attributes(value.get('attributes'))}
  cleaned = {name: v for name, v in cleaned.items() if v}
  return (labels[0] if labels else ''), (cleaned or None)


def labels_of(row) -> List[str]:
  """All the labels of a fact: its key, then value's labels"""
  value = row.get('value') if isinstance(row.get('value'), dict) else {}
  return [label for label in [row.get('key') or '', *(value.get('labels') or [])] if label]


def is_color(value) -> bool:
  try:
    return clean_color(value) is not None
  except FactError:
    return False


def said_of_box(fact, fact_set) -> dict:
  """What's kept of a box besides its region, when something uses it: {labels, description?, color?, version}. Its color, else its set's"""
  value = fact.get('value') if isinstance(fact.get('value'), dict) else {}
  color = value.get('color') or fact_set.get('color')
  return {'labels': labels_of(fact), **({'description': value['description']} if value.get('description') else {}),
          **({'color': color} if color else {}), 'version': fact['version']}


def changes_since(saved: dict, fact) -> List[str]:
  """
  What changed of a box since a collection saved its region (`saved`, a member's: its `annotation` is what was said of the box
  then): some of moved (or resized), relabeled, described; or deleted. Not its color. Regions saved before QA-Board kept
  what was said of the box only say moved and deleted.
  """
  if fact.get('deleted_at') is not None:
    return ['deleted']
  then, now = saved.get('annotation'), said_of_box(fact, {})
  changes = []
  if any(saved.get(key) != (fact.get('region') or {}).get(key) for key in (*REGION_COORDINATES, *REGION_TIMES)):
    changes.append('moved')
  if isinstance(then, dict):
    if (then.get('labels') or []) != now['labels']:
      changes.append('relabeled')
    if (then.get('description') or '') != (now.get('description') or ''):
      changes.append('described')
  return changes


def annotations_of_run(value) -> List[dict]:
  """
  The annotations a run says it's about ([{id, set, project, labels, description, color, version, region}], `annotations` in qaboard/payloads.py): the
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
    description, color = item.get('description'), item.get('color')
    found.append({
      'id': parsed[1],
      **({'set': set_name[:MAX_NAME]} if isinstance(set_name, str) and set_name else {}),
      **({'project': project[:MAX_NAME]} if isinstance(project, str) and project else {}),
      **({'labels': [label[:MAX_LABEL] for label in labels if isinstance(label, str) and label][:MAX_LABELS]} if isinstance(labels, list) else {}),
      **({'description': description[:MAX_TEXT]} if isinstance(description, str) and description else {}),
      **({'color': color} if is_color(color) else {}),
      **({'version': version} if isinstance(version, int) and not isinstance(version, bool) else {}),
      **({'region': region} if isinstance(region, dict) and isinstance(region.get('type'), str) and len(json.dumps(region)) <= MAX_ATTRIBUTES_SIZE else {}),
    })
  return found


def annotations_used_of_run(value) -> Optional[dict]:
  """{version, digest, count} of all the annotations a run got (`annotations_used`, qaboard/run_annotations.py), None for what isn't"""
  version, digest, count = (value.get(key) for key in ('version', 'digest', 'count')) if isinstance(value, dict) else (None, None, None)
  is_count = lambda n: isinstance(n, int) and not isinstance(n, bool) and n >= 0  # noqa: E731
  if not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{16}', digest) or not is_count(version) or not is_count(count):
    return None
  return {'version': version, 'digest': digest, 'count': count}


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
  raise FactError(f"`method` is one of {', '.join(METHODS)}, or model:<name> (at most {MAX_MODEL_NAME} characters)", reason='invalid_method')


def clean_version(value, required: bool = True) -> Optional[int]:
  """The version an edit starts from"""
  if value is None or value == '':
    if required:
      raise FactError("`version` is required: the version of the fact your change starts from", reason='version_required')
    return None
  if isinstance(value, str) and value.strip().isdigit():
    value = int(value.strip())
  if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > 2**31 - 1:
    raise FactError("`version` must be a version number, from 1")
  return value


# POST /facts/find: how many names, labels and inputs a request asks for, and facts per page
MAX_SETS_ASKED = 200
MAX_LABELS_ASKED = 200
MAX_INPUTS_ASKED = 5_000
MAX_FACTS_FOUND = 5_000
# folders of an input's path, for names_of_file: deeper ones are only looked for as they were sent
MAX_FOLDERS = 40


def clean_strings(value, name: str, most: int) -> Optional[List[str]]:
  """The names people ask for: a list, or a single one. None when they don't ask"""
  if value is None:
    return None
  items = [value] if isinstance(value, str) else value
  if not isinstance(items, list) or not all(isinstance(item, str) and item.strip() and '\x00' not in item for item in items):
    raise FactError(f"`{name}` must be a list of names", reason=f'invalid_{name}')
  if len(items) > most:
    raise FactError(f"`{name}` has at most {most:,} names: {len(items):,} were sent", status=413, reason='too_many')
  return items


def clean_asked_inputs(value) -> Optional[List[Tuple[str, str]]]:
  """[(database, path)] of the inputs asked for, named as runs name them. None when they don't ask for some"""
  if value is None:
    return None
  if not isinstance(value, list) or not all(
    isinstance(i, dict) and isinstance(i.get('database'), str) and isinstance(i.get('path'), str) and i['path'] and '\x00' not in i['database'] + i['path'] for i in value
  ):
    raise FactError("`inputs` must be a list of {database, path}", reason='invalid_inputs')
  if len(value) > MAX_INPUTS_ASKED:
    raise FactError(f"At most {MAX_INPUTS_ASKED:,} inputs per request: {len(value):,} were sent", status=413, reason='too_many')
  return list(dict.fromkeys((i['database'], i['path']) for i in value))


def clean_path(name: str) -> str:
  return '/'.join(part.strip() for part in name.split('/') if part.strip())


def choose_sets(rows: List[dict], names: Optional[List[str]], personal_sets: str = 'all') -> Tuple[List[dict], List[str]]:
  """
  (the sets of `rows` with one of these names, the names that no set has). Without `names`: all but the archived. A name can
  be a pattern, whose * matches / too: `noise/*`. Archived sets only answer to their exact name, when no other set has it. A
  name can give two sets: one restricted to the project can have the name of one that everyone sees.
  `personal_sets`: 'named' leaves out the personal ones, but by their exact name when no shared set has it: what batches ask, for their
  results not to depend on who starts them.
  """
  if personal_sets == 'named':
    shared = {row['name'] for row in rows if row['kind'] != 'personal'}
    asked_names = {clean_path(name) for name in names or []}
    rows = [row for row in rows if row['kind'] != 'personal' or (row['name'] in asked_names and row['name'] not in shared)]
  current = [row for row in rows if row.get('archived_at') is None]
  if names is None:
    return current, []
  chosen: dict = {}
  missing = []
  for asked in names:
    name = clean_path(asked)
    found = ([row for row in current if row['name'] == name] or [row for row in current if fnmatch.fnmatchcase(row['name'], name)]
             or [row for row in rows if row['name'] == name])
    if not found:
      missing.append(asked)
    chosen.update((row['id'], row) for row in found)
  return list(chosen.values()), missing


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


# Who sees and writes what: sets are shared like the inputs they're about, their creator edits them

def sees(fact_set, project_id: str, user_id: Optional[int]) -> bool:
  """
  Whether a set is seen from the project: from everywhere, or from its project and those under it; personal ones by
  their creator only. The same rule as fact_catalog.VISIBLE.
  """
  return (fact_set['project_id'] is None or fact_set['project_id'] in prefixes(project_id)) and is_visible_to(fact_set, user_id)


def can_share(fact_set, user_id: Optional[int], is_admin: bool = False) -> bool:
  """The set itself, its name, color, who sees it, who edits its facts, archiving it: its creator, and the server's admins (its creator may be gone)"""
  return user_id is not None and (is_owner(fact_set, user_id) or is_admin)


def can_edit(fact_set, user_id: Optional[int], is_admin: bool = False) -> bool:
  """Writing facts in a set one sees: who shares it, else everyone if they said so"""
  return can_share(fact_set, user_id, is_admin) or (user_id is not None and is_shared(fact_set) and bool(fact_set.get('others_can_edit')))


def clean_kind(value) -> str:
  if value not in KINDS:
    raise FactError(f"`kind` must be one of {', '.join(KINDS)}: who sees the set")
  return value


def own_set_name(user_name: Optional[str], user_id: int) -> str:
  """The set someone's boxes go to when they didn't pick one, in their own namespace: alice@example.com => alice/annotations"""
  namespace = re.sub(r'[^A-Za-z0-9._-]+', '-', (user_name or '').split('@')[0]).strip('-.')[:MAX_NAME // 2]
  return f"{namespace or f'user-{user_id}'}/annotations"


# What we answer

def serialize_set(row, project_id: Optional[str] = None, user_id: Optional[int] = None, is_admin: bool = False,
                  count: Optional[int] = None) -> dict:
  """
  `row`: fact_catalog.SET_COLUMNS. `project_id`: where it's seen from (`inherited`). `count`: its facts where they're
  counted (on one input), else not in the answer: counting every set's facts for lists cost a scan per request.
  """
  answer = {
    'id': row['id'],
    # what links and calls use (backend/public_ids.py)
    'public_id': row.get('public_id'),
    'project': row['project_id'],
    'name': row['name'],
    # who sees it (KINDS)
    'kind': row['kind'],
    'shared': is_shared(row),
    'others_can_edit': bool(row.get('others_can_edit')),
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
    # write facts in it
    'can_edit': can_edit(row, user_id, is_admin),
    # rename, describe, color, archive it, decide who sees it and who edits its facts
    'can_share': can_share(row, user_id, is_admin),
    # restricted to a parent of the project
    'inherited': bool(project_id) and row['project_id'] not in (None, project_id),
  }
  if count is not None:
    answer['count'] = int(count)
  return answer


def serialize_fact(row, can_edit: bool = False) -> dict:
  """`row`: fact_catalog.FACT_COLUMNS"""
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
    'key': row.get('key') or '',
    'value': row.get('value'),
    'method': row.get('method') or 'manual',
    'output_id': row.get('output_id'),
    'output_public_id': row.get('output_public_id'),
    'created_by': user_of(row),
    'created_at': iso(row.get('created_at')),
    'updated_by': user_of(row, 'updated_by_'),
    'updated_at': iso(row.get('updated_at')),
    'deleted_at': iso(row.get('deleted_at')),
    'version': row['version'],
    'can_edit': bool(can_edit),
  }


def snapshot(row) -> dict:
  """What the history keeps of a fact, before and after a change"""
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
    "fact": serialize_fact(row, can_edit),
  }

