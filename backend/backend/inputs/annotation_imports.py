"""
Importing annotations from a file or a script, many at once and as often as it changes (POST /annotations/import), without the
database: reading the request, and planning what changes. The SQL is in backend/inputs/annotation_catalog.py. Design: docs/design/annotations.md, "Imports".

For each input the request lists, it has all that the source says of it: what's new is added, what changed is updated, what the source doesn't
have anymore is deleted. An import only touches what imports made, and only as they left it (`imported_version` is still the
annotation's version): what people drew, changed or deleted since stays as it is.

Which annotation is which: tools give new ids at each export (CVAT's COCO files number the boxes from 1, one more in the first image shifts all the
next ones). So what an annotation says comes before its id: `pair`.
"""
import hashlib
import json
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Set, Tuple

from .annotations import AnnotationError, MAX_ANNOTATIONS, REGION_SIZE, clean_method, clean_ref, clean_region, clean_said

# per request. One input's annotations are always in one request: as many as an input can have
MAX_IMPORTED = MAX_ANNOTATIONS
MAX_IMPORTED_INPUTS = 5_000
MAX_EXTERNAL_ID = 200
# the ids we give to those that came without
AUTO = 'auto:'
# what an import writes
SAID = ('region', 'labels', 'description', 'color', 'attributes')
SENT = {'id', *SAID}


def clean_external_id(value) -> Optional[str]:
  """What the source calls an annotation: text, or a whole number (COCO's ids)"""
  if value is None:
    return None
  if isinstance(value, bool) or not isinstance(value, (str, int)):
    raise AnnotationError("`id` is text or a whole number: what your file or tool calls the annotation", reason='invalid_id')
  text = str(value).strip()
  if not text or len(text) > MAX_EXTERNAL_ID or not text.isprintable():
    raise AnnotationError(f"`id` has 1 to {MAX_EXTERNAL_ID} characters: what your file or tool calls the annotation", reason='invalid_id')
  return text


def where(region: dict) -> dict:
  """The region without its input's size, that the server can learn later"""
  return {key: value for key, value in region.items() if key not in REGION_SIZE}


# written as they are: most of what annotations say. An import reads each value of thousands of them, several times
PLAIN = frozenset({int, str, bool, type(None)})


def canonical(value):
  """The same number is written the same way (3.0 and 3, not True and 1)"""
  if isinstance(value, dict):
    return {key: item if type(item) in PLAIN else canonical(item) for key, item in value.items()}
  if isinstance(value, list):
    return [item if type(item) in PLAIN else canonical(item) for item in value]
  return int(value) if isinstance(value, float) and value.is_integer() else value


# json.dumps(value, sort_keys=True), which makes an encoder at each call
encode = json.JSONEncoder(sort_keys=True).encode


def as_text(value) -> str:
  return encode(canonical(value))


def place(values: dict) -> str:
  return as_text(where(values['region'] or {}))


def content(values: dict) -> str:
  """All that an annotation says. The order of its labels doesn't mean anything"""
  return as_text([where(values['region'] or {}), sorted(values.get('labels') or []), values.get('description') or '', values.get('color'), values.get('attributes') or None])


def id_from_what_it_says(values: dict, given: Dict[str, int]) -> str:
  """
  The id of an annotation the source gave none: from its region and labels, so that importing the same file twice changes nothing.
  `given`: how many had it already, identical ones are numbered
  """
  digest = hashlib.sha256(as_text([where(values['region']), sorted(values['labels'])]).encode()).hexdigest()[:16]
  given[digest] = n = given.get(digest, 0) + 1
  return f"{AUTO}{digest}{f'-{n}' if n > 1 else ''}"


@dataclass
class Asked:
  """What the source says of an input"""
  input_ref: object
  # {external id: {region, labels, description, color, attributes}}
  annotations: Dict[str, dict] = field(default_factory=dict)
  # where they are in the request
  indexes: Dict[str, int] = field(default_factory=dict)
  # those that aren't valid, [{input, id, index, error}]: they're not saved, and what QA-Board has of them stays
  refused: List[dict] = field(default_factory=list)
  refused_ids: Set[str] = field(default_factory=set)

  def refuse(self, external_id: Optional[str], index: int, error: str):
    if external_id is not None:
      self.refused_ids.add(external_id)
    said = None if external_id is None or external_id.startswith(AUTO) else external_id
    self.refused.append({"input": self.input_ref, "id": said, "index": index, "error": error})

  def refuse_annotation(self, external_id: str, error: str):
    del self.annotations[external_id]
    self.refuse(external_id, self.indexes[external_id], error)


def clean_import(body: dict) -> Tuple[List[Asked], str]:
  """([what's asked of each input], the method). Raises AnnotationError when it isn't readable; one annotation that's wrong is only refused"""
  items = body.get('inputs')
  if not isinstance(items, list) or not all(isinstance(item, dict) and isinstance(item.get('annotations'), list) for item in items):
    raise AnnotationError("`inputs` must be a list of {input, annotations: [...]}, with all the annotations of each input", reason='invalid_inputs')
  total = sum(len(item['annotations']) for item in items)
  if total > MAX_IMPORTED or len(items) > MAX_IMPORTED_INPUTS:
    raise AnnotationError(f"At most {MAX_IMPORTED:,} annotations of {MAX_IMPORTED_INPUTS:,} inputs per request: {total:,} of {len(items):,} were sent. Import the inputs in several requests", status=413, reason='too_many')
  asked: Dict[object, Asked] = {}
  for item in items:
    ref = clean_ref(item.get('input'), 'input')
    if ref in asked:
      raise AnnotationError(f"The input {ref} is there twice: send all its annotations together", reason='invalid_inputs')
    asked[ref] = clean_annotations(ref, item['annotations'])
  return list(asked.values()), clean_method(body.get('method') or 'import')


def clean_annotations(ref, items: list) -> Asked:
  of_input = Asked(ref)
  without_id = []
  for index, item in enumerate(items):
    external_id = None
    try:
      if not isinstance(item, dict):
        raise AnnotationError("Annotations are objects: {id, region, labels, description, color, attributes}")
      external_id = clean_external_id(item.get('id'))
      if unknown := [str(key) for key in item if key not in SENT]:
        raise AnnotationError(f"Unknown keys: {', '.join(unknown[:5])}. Annotations have {', '.join(sorted(SENT))}")
      values = {'labels': [], 'description': '', 'color': None, 'attributes': None, **clean_said(item), 'region': clean_region(item.get('region'))}
    except AnnotationError as e:
      of_input.refuse(external_id, index, str(e))
      continue
    if external_id is None:
      without_id.append((index, values))
    elif external_id in of_input.annotations:
      raise AnnotationError(f"The input {ref} has two annotations with the id {external_id}: ids must be unique for an input", reason='duplicate_id')
    else:
      of_input.annotations[external_id], of_input.indexes[external_id] = values, index
  given: Dict[str, int] = {}
  for index, values in without_id:
    external_id = id_from_what_it_says(values, given)
    of_input.annotations[external_id], of_input.indexes[external_id] = values, index
  return of_input


@dataclass
class Plan:
  add: List[dict] = field(default_factory=list)       # {input_id, external_id, **SAID}
  # (the annotation as it is, its new values)
  update: List[Tuple[dict, dict]] = field(default_factory=list)
  restore: List[Tuple[dict, dict]] = field(default_factory=list)
  delete: List[dict] = field(default_factory=list)
  # people changed them to what the source says now: the next imports follow the source again
  follow: List[dict] = field(default_factory=list)
  unchanged: int = 0
  # people changed or deleted them since they were imported
  kept: List[dict] = field(default_factory=list)
  # (annotation id, what the source calls it now)
  new_ids: List[Tuple[int, str]] = field(default_factory=list)

  def grows(self) -> Dict[int, int]:
    """{input id: how many more annotations it has}"""
    more: Dict[int, int] = {}
    for input_id, n in (*((new['input_id'], 1) for new in self.add), *((a['input_id'], 1) for a, _ in self.restore), *((a['input_id'], -1) for a in self.delete)):
      more[input_id] = more.get(input_id, 0) + n
    return more


def is_edited(annotation: dict) -> bool:
  """Someone changed or deleted it since the last import"""
  return annotation['version'] != annotation['imported_version']


def as_imported(annotation: dict) -> dict:
  return (annotation.get('as_imported') if is_edited(annotation) else None) or annotation


def content_once() -> Callable[[dict], str]:
  """content(), computed once for each dict: for the time of an import, which keeps them all and changes none"""
  known: Dict[int, str] = {}

  def of(values: dict) -> str:
    said = known.get(id(values))
    if said is None:
      known[id(values)] = said = content(values)
    return said
  return of


def pair(asked: Dict[str, dict], imported: List[dict], content: Callable[[dict], str] = content) -> List[Tuple[dict, str]]:
  """
  [(annotation, id)]: which annotations of an input (`imported`) are those of the source (`asked`: {id: what it says}). In this order:
  1. what the source still says the same, whatever its id: compared with what the last import said, not with what people made of it
  2. people already changed it to what the source says now
  3. at the same place, with other labels...
  4. with the same id: moved. Not when 1 to 3 found ids that went from an annotation to another: the source gives new ones at each export
  In each, the one with the same id first, then those that aren't deleted.
  """
  pairs: List[Tuple[dict, str]] = []
  left, waiting = dict(asked), sorted(imported, key=lambda a: a['deleted_at'] is not None)
  ids = {annotation['external_id'] for annotation in imported}

  def matching(of_annotation, of_values):
    nonlocal waiting
    if not waiting or not left:
      return
    keys = [(annotation, of_annotation(annotation)) for annotation in waiting]
    key_of = {external_id: of_values(values) for external_id, values in left.items()}
    others = []
    for annotation, key in keys:
      if key is not None and key_of.get(annotation['external_id']) == key:
        del left[annotation['external_id']], key_of[annotation['external_id']]
        pairs.append((annotation, annotation['external_id']))
      else:
        others.append((annotation, key))
    by_key: Dict[str, List[str]] = {}
    for external_id, key in reversed(key_of.items()):
      by_key.setdefault(key, []).append(external_id)
    waiting = []
    # those whose id the source still has could be there, moved: of identical ones, the others first
    for annotation, key in sorted(others, key=lambda other: other[0]['external_id'] in asked):
      if key is not None and by_key.get(key):
        external_id = by_key[key].pop()
        del left[external_id]
        pairs.append((annotation, external_id))
      else:
        waiting.append(annotation)

  matching(lambda a: content(as_imported(a)), content)
  matching(lambda a: content(a) if is_edited(a) and a['deleted_at'] is None else None, content)
  matching(lambda a: place(as_imported(a)) if a['deleted_at'] is None else None, place)
  if not any(annotation['external_id'] != external_id and (external_id in ids or annotation['external_id'] in asked) for annotation, external_id in pairs):
    pairs.extend((annotation, annotation['external_id']) for annotation in waiting if annotation['external_id'] in left)
  return pairs


def plan_import(asked: Dict[int, Asked], imported: List[dict]) -> Plan:
  """
  `asked`: by input id. `imported`: what earlier imports made on these inputs in the set, deleted ones too, each with SAID, input_id,
  external_id, version, imported_version, deleted_at, and as_imported when it changed since
  """
  plan = Plan()
  content = content_once()
  of_inputs: Dict[int, List[dict]] = {input_id: [] for input_id in asked}
  for annotation in imported:
    of_inputs[annotation['input_id']].append(annotation)
  for input_id, of_input in asked.items():
    paired = {annotation['id']: external_id for annotation, external_id in pair(of_input.annotations, of_inputs[input_id], content)}
    known = set(paired.values())
    for annotation in of_inputs[input_id]:
      old_id, external_id = annotation['external_id'], paired.get(annotation['id'])
      values = None if external_id is None else of_input.annotations[external_id]
      if external_id is not None and external_id != old_id:
        plan.new_ids.append((annotation['id'], external_id))
      elif external_id is None and old_id in of_input.annotations:
        # another one has its id now. We still remember it, for people's changes
        plan.new_ids.append((annotation['id'], f"was:{annotation['id']}"))
      if external_id is None and old_id in of_input.refused_ids:
        continue
      deleted = annotation['deleted_at'] is not None
      same = values is not None and not deleted and content(annotation) == content(values)
      if is_edited(annotation):
        if same:
          plan.follow.append(annotation)
          plan.unchanged += 1
        elif values is not None or not deleted:
          plan.kept.append(annotation)
      elif values is None:
        if not deleted:
          plan.delete.append(annotation)
      elif deleted:
        plan.restore.append((annotation, values))
      elif same:
        plan.unchanged += 1
      else:
        plan.update.append((annotation, values))
    plan.add.extend({'input_id': input_id, 'external_id': external_id, **values}
                    for external_id, values in of_input.annotations.items() if external_id not in known)
  return plan
