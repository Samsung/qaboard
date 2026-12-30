"""
Importing annotations from a file or a script, many at once and as often as it changes (POST /annotations/import), without the
database: reading the request, and planning what changes. The SQL is in backend/inputs/annotation_catalog.py. Design: docs/design/annotations.md, "Imports".

For each input the request lists, it has all that the source says of it: what's new is added, what changed is updated, what the source doesn't
have anymore is deleted. An import only touches what imports made, and only as they left it (`imported_version` is still the
annotation's version): what people drew, changed or deleted since stays as it is.
"""
import hashlib
import json
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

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


def says_the_same(annotation: dict, values: dict) -> bool:
  return where(annotation['region'] or {}) == where(values['region']) and all(annotation[key] == values[key] for key in SAID if key != 'region')


def id_from_what_it_says(values: dict, taken) -> str:
  """
  The id of an annotation the source gave none: from its region and labels, so that importing the same file twice changes nothing. One
  that moved is another annotation then. `taken`: identical ones are numbered
  """
  digest = hashlib.sha256(json.dumps([where(values['region']), values['labels']], sort_keys=True).encode()).hexdigest()[:16]
  return next(name for n in range(1, len(taken) + 2) if (name := f"{AUTO}{digest}{f'-{n}' if n > 1 else ''}") not in taken)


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
  for index, values in without_id:
    external_id = id_from_what_it_says(values, of_input.annotations)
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
  kept: int = 0

  def grows(self) -> Dict[int, int]:
    """{input id: how many more annotations it has}"""
    more: Dict[int, int] = {}
    for input_id, n in (*((new['input_id'], 1) for new in self.add), *((a['input_id'], 1) for a, _ in self.restore), *((a['input_id'], -1) for a in self.delete)):
      more[input_id] = more.get(input_id, 0) + n
    return more


def plan_import(asked: Dict[int, Asked], imported: List[dict]) -> Plan:
  """
  `asked`: by input id. `imported`: what earlier imports made on these inputs in the set, deleted ones too, each with SAID, input_id,
  external_id, version, imported_version and deleted_at
  """
  plan = Plan()
  known = set()
  for annotation in imported:
    of_input, external_id = asked[annotation['input_id']], annotation['external_id']
    known.add((annotation['input_id'], external_id))
    values = of_input.annotations.get(external_id)
    if external_id in of_input.refused_ids:
      continue
    deleted = annotation['deleted_at'] is not None
    same = values is not None and not deleted and says_the_same(annotation, values)
    if annotation['version'] != annotation['imported_version']:
      if same:
        plan.follow.append(annotation)
        plan.unchanged += 1
      elif values is not None or not deleted:
        plan.kept += 1
    elif values is None:
      if not deleted:
        plan.delete.append(annotation)
    elif deleted:
      plan.restore.append((annotation, values))
    elif same:
      plan.unchanged += 1
    else:
      plan.update.append((annotation, values))
  for input_id, of_input in asked.items():
    plan.add.extend({'input_id': input_id, 'external_id': external_id, **values}
                    for external_id, values in of_input.annotations.items() if (input_id, external_id) not in known)
  return plan
