"""
Annotations from Python: the regions people marked on inputs, in sets (docs/design/annotations.md).

    import qaboard
    # like the items of a collection, one per region: a test set of what a set marks
    missed = qaboard.annotations.find("dana/missed", label="car")
    qaboard.collections.create("street/missed-cars", missed)

    for item in qaboard.annotations.find("dana/missed"):
      item.absolute_path, item.region["annotation"]["labels"], [item.region[key] for key in "xywh"]
      # a region of a sound or a video is some time of it: item.region["start"], item.region["end"], in seconds

Only reads. To write them: the HTTP API, `/inputs/<id>/facts`.
"""
from typing import Any, Dict, Iterator, Optional

from .input_collections import CollectionError, CollectionInput, CollectionNotFound, _call, _input_from, current_project

# inputs per page: at most 5,000 (backend/inputs/collections.py MAX_LIMIT)
PAGE = 2000


def find(name: str, *, label: Optional[str] = None, project: Optional[str] = None, server: Optional[str] = None,
         token: Optional[str] = None) -> Iterator[CollectionInput]:
  """
  The regions of the set `name`, on the project's inputs: items like those of collections, by input, each with its `region`:
  {type: 'bbox', x, y, w, h} in the input's pixels, or {type: 'interval', start, end} in seconds of a sound or a video (with x, y, w, h
  when it's also a box in the picture), and `annotation`: {labels, description, color, set, version}.
  `label`: only the regions that have it. `project`: by default the project of the current directory's qaboard.yaml.
  A generator, with a request per annotated input. Raises CollectionNotFound when the project sees no such set.
  """
  project = project or current_project()
  if not project:
    raise CollectionError(f"Which project's inputs? qaboard.annotations.find({name!r}, project=\"group/repo\"), or run from the folder of a project's qaboard.yaml.")
  wanted = '/'.join(part.strip() for part in name.split('/') if part.strip())
  answer, server = _call(f"list the sets of annotations of {project}", 'fact-sets', params={"project": project, "archived": "1"}, project=project, server=server, token=token)
  sets = answer.get('sets') or []
  named = [s for s in sets if s['name'] == wanted]
  # maybe two: one restricted to the project can have the name of one that everyone sees
  found = [s for s in named if not s.get('archived')] or named
  if not found:
    known = ', '.join(sorted({s['name'] for s in sets if not s.get('archived')})[:20])
    raise CollectionNotFound(f"No set of annotations {name!r} on the inputs of {project}. {f'There are: {known}.' if known else 'There are none.'}", ref=name, project=project, status=404)
  for fact_set in found:
    yield from _regions(fact_set, label, project, server, token)


def _regions(fact_set: Dict[str, Any], label: Optional[str], project: str, server: str, token: Optional[str]) -> Iterator[CollectionInput]:
  set_id, offset = fact_set.get('public_id') or fact_set['id'], 0
  while True:
    page, _ = _call(f"list the inputs of {project}", 'inputs', project=project, server=server, token=token, params={
      "project": project, "sort": "path", "facets": "0", "limit": PAGE, "offset": offset, "live": "0", "fact_set": set_id, **({"label": label} if label else {})})
    inputs = page.get('inputs') or []
    for i in inputs:
      metadata = i['data'].get('metadata') if isinstance(i.get('data'), dict) else None
      facts, _ = _call(f"read the annotations of {i['path']}", f"inputs/{i.get('public_id') or i['id']}/facts", params={"project": project, "sets": set_id},
                       project=project, server=server, token=token)
      for fact in facts.get('facts') or []:
        value = fact.get('value') or {}
        labels = [text for text in (fact.get('key'), *(value.get('labels') or [])) if text]
        if not fact.get('region') or (label and label not in labels):
          continue
        color = value.get('color') or fact_set.get('color')
        # as collections keep it with a region (said_of_box in backend/inputs/facts.py)
        annotation = {"set": fact_set['name'], "labels": labels, **({"description": value['description']} if value.get('description') else {}),
                      **({"color": color} if color else {}), "version": fact.get('version')}
        yield _input_from({**i, "data": None, "metadata": metadata, "region": {**fact['region'], "fact": fact.get('public_id') or fact['id'], "annotation": annotation}})
    offset += len(inputs)
    if len(inputs) < PAGE:
      return
