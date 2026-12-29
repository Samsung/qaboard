"""
Smart search of inputs: images found by what they show ("a pedestrian at night", "lens flare"), or by how much they
look like another input. Design and what's left: docs/design/smart-search.md.

- **The model** runs in an embeddings service, not in the backend: QABOARD_EMBEDDINGS_URL, e.g. http://embeddings:8000,
  the CLIP service of services/embeddings/ (any CLIP-like model of open_clip, a setting of that service), or any
  service that answers the same three calls:

      GET  /info                                  {"model": "ViT-B-32/laion2b_s34b_b79k", "dim": 512}
      POST /embed/images {"images": [base64 JPEG]} {"embeddings": [[float] * dim]}
      POST /embed/texts  {"texts": [str]}          {"embeddings": [[float] * dim]}

  Images and texts in the same space; vectors need not be normalized. Unset: no smart search, nothing runs.
  The server sends it every input's thumbnail: who sets it decides where they go (an environment variable only,
  settings.SERVER_VARIABLES).
- **Embeddings** are made in the background by the `index_inputs` job (jobs/index_inputs.py, scheduled by the worker
  when the service is set), from the inputs' thumbnails (backend/thumbnails.py: made and kept on the way when missing),
  stored in input_embeddings per (input, model). A new model: new rows, the job makes them, the old ones are unused.
- **Search** ranks the inputs the Inputs tab's filters keep by cosine similarity (api/inputs.py, `ask`, `similar`),
  in this process. Up to DIRECT_MAX of them (most projects), their vectors are read from the database for each search
  (`rank`: ~15 ms for 1,000, ~40 ms for 5,000). Past it, with every input's vectors in memory (Index, read again
  incrementally as the job adds rows), loaded in the background: loading them made the first search of each process wait
  (~4 s for 200k inputs, and uwsgi replaces its processes every hour), whatever the project's size. No pgvector: no
  extension to install. Past a few million inputs, this is where an approximate index would go.
"""
import base64
import datetime
import logging
import os
import re
import threading
import time
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

from .hybrid_cache import hybrid_cache

logger = logging.getLogger(__name__)

# the embeddings service's answers: images are batched by the job, a text is one query
TIMEOUT_S = float(os.environ.get('QABOARD_EMBEDDINGS_TIMEOUT_S', '60'))
# how long /info is believed: the service may switch models
INFO_TTL_S = 60.0
# a service that didn't answer is asked again after this long
FAILED_TTL_S = 15.0
# how often a process checks for embeddings the job added
REFRESH_EVERY_S = 10.0
MAX_QUERY_LENGTH = 300
DTYPE = np.dtype('<f2')


class Unavailable(Exception):
  """No embeddings service, or it didn't answer as expected"""


def url() -> Optional[str]:
  value = (os.environ.get('QABOARD_EMBEDDINGS_URL') or '').strip().rstrip('/')
  return value or None


def configured() -> bool:
  return url() is not None


def enabled() -> bool:
  """A service is set, and admins didn't turn smart search off (smart_search.enabled)"""
  if not configured():
    return False
  from .settings import setting
  on = bool(setting('smart_search.enabled'))
  if not on and _indexes:
    # turned off in Admin → Settings: free the vectors' memory
    forget()
  return on


def project_patterns() -> Tuple[Tuple[str, ...], Tuple[str, ...]]:
  """(included, excluded) patterns of smart_search.projects. No included pattern: every project, but the excluded."""
  from .settings import setting
  values = [str(v).strip() for v in (setting('smart_search.projects') or []) if str(v).strip()]
  return (tuple(sorted(v for v in values if not v.startswith('!'))),
          tuple(sorted(v[1:] for v in values if v.startswith('!'))))


def _matches(project_id: str, pattern: str) -> bool:
  return re.fullmatch(re.escape(pattern).replace(r'\*', '.*'), project_id) is not None


def in_projects(project_id: str, patterns=None) -> bool:
  """The project is one of smart_search.projects"""
  included, excluded = patterns or project_patterns()
  if included and not any(_matches(project_id, p) for p in included):
    return False
  return not any(_matches(project_id, p) for p in excluded)


def for_project(project_id: str, patterns=None) -> bool:
  """Smart search is on for this project"""
  return enabled() and in_projects(project_id, patterns)


def _like(pattern: str) -> str:
  return pattern.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_').replace('*', '%')


def projects_filter(column: str, patterns=None) -> Tuple[str, dict]:
  """
  ("AND ..." SQL, params): the rows whose input `column` some project of smart_search.projects sees ("" when every
  project is): what the job indexes and the processes keep in memory.
  """
  included, excluded = patterns or project_patterns()
  if not included and not excluded:
    return "", {}
  where = []
  if included:
    where.append("ip.project_id LIKE ANY(:smart_included)")
  if excluded:
    where.append("NOT ip.project_id LIKE ANY(:smart_excluded)")
  sql = f"AND EXISTS (SELECT 1 FROM input_projects ip WHERE ip.test_input_id = {column} AND {' AND '.join(where)})"
  return sql, {"smart_included": [_like(p) for p in included], "smart_excluded": [_like(p) for p in excluded]}


def _call(method: str, path: str, payload: Optional[dict] = None) -> dict:
  """A call to the embeddings service, its JSON answer. Raises Unavailable."""
  import requests
  base = url()
  if base is None:
    raise Unavailable("No embeddings service: QABOARD_EMBEDDINGS_URL isn't set.")
  try:
    # never through HTTP(S)_PROXY: the service is next to QA-Board, and site images bake in a corporate proxy that
    # can't reach it (NO_PROXY rarely lists it)
    with requests.Session() as session:
      session.trust_env = False
      # which also drops REQUESTS_CA_BUNDLE: kept for services on https with a site's CA
      verify = os.environ.get('REQUESTS_CA_BUNDLE') or True
      response = session.request(method, f"{base}{path}", json=payload, timeout=TIMEOUT_S, verify=verify)
  except requests.RequestException as e:
    raise Unavailable(f"The embeddings service didn't answer: {type(e).__name__}")
  if response.status_code != 200:
    raise Unavailable(f"The embeddings service answered {response.status_code} to {path}: {response.text[:200]}")
  try:
    return response.json()
  except ValueError:
    raise Unavailable(f"The embeddings service didn't answer JSON to {path}")


_info: dict = {"at": 0.0, "value": None, "error": None}
_info_lock = threading.Lock()


def info() -> dict:
  """{model, dim} of the service, believed for INFO_TTL_S (a failure: FAILED_TTL_S). Raises Unavailable."""
  with _info_lock:
    age = time.monotonic() - _info["at"]
    if _info["value"] is not None and age < INFO_TTL_S:
      return _info["value"]
    if _info["error"] is not None and age < FAILED_TTL_S:
      raise Unavailable(_info["error"])
  try:
    answer = _call('GET', '/info')
    model, dim = answer.get('model'), answer.get('dim')
    if not isinstance(model, str) or not model.strip() or len(model) > 200 or not isinstance(dim, int) or not 1 <= dim <= 8192:
      raise Unavailable("The embeddings service's /info must answer {\"model\": <name>, \"dim\": <1-8192>}")
    value = {"model": model.strip(), "dim": dim}
  except Unavailable as e:
    with _info_lock:
      _info.update(at=time.monotonic(), value=None, error=str(e))
    raise
  with _info_lock:
    _info.update(at=time.monotonic(), value=value, error=None)
  return value


def normalized(vectors, dim: int) -> np.ndarray:
  """The service's vectors as float32 rows of norm 1. Raises Unavailable when they aren't `dim` finite numbers."""
  try:
    array = np.asarray(vectors, dtype=np.float32)
  except (TypeError, ValueError):
    raise Unavailable("The embeddings service answered vectors that aren't numbers")
  if array.ndim != 2 or array.shape[1] != dim or not np.all(np.isfinite(array)):
    raise Unavailable(f"The embeddings service answered vectors of shape {array.shape}, not (n, {dim})")
  norms = np.linalg.norm(array, axis=1, keepdims=True)
  return array / np.where(norms > 0, norms, 1)


def embed_images(jpegs: Sequence[bytes]) -> Tuple[str, np.ndarray]:
  """(model, vectors): one normalized row per image. Raises Unavailable."""
  described = info()
  answer = _call('POST', '/embed/images', {"images": [base64.b64encode(j).decode('ascii') for j in jpegs]})
  vectors = normalized(answer.get('embeddings'), described['dim'])
  if len(vectors) != len(jpegs):
    raise Unavailable(f"The embeddings service answered {len(vectors)} vectors for {len(jpegs)} images")
  return described['model'], vectors


# shared by the processes: the next pages of a search, or the same search tomorrow, don't ask the service again
@hybrid_cache(ttl=24 * 3600, maxsize=512)
def _embed_text(model: str, dim: int, query: str) -> np.ndarray:
  # `model` is in the key: a new model doesn't answer with the old one's vectors
  answer = _call('POST', '/embed/texts', {"texts": [query]})
  vectors = normalized(answer.get('embeddings'), dim)
  if len(vectors) != 1:
    raise Unavailable("The embeddings service must answer one vector per text")
  return vectors[0]


# What a search is ranked by (docs/design/smart-search.md, "How a text is ranked"): its caption, minus half the
# direction of blank images. Searches typed as they are ranked near-white images (masks, icons, flat or tiny images)
# above what they asked for: CLIP was trained on captions, and blank images are close to every short text. Measured
# with ViT-B-32/laion2b on CIFAR-100 and 400 near-white images, 10 one-word searches, their top 20: as typed 137/200
# right, 36 near-white, the first 1st to 80th; now 171/200, none, the first 126th to 816th. Subtracting a neutral
# caption ("a photo.") brought them back up (28 in the top 20s): it penalizes what looks like a photo.
# What's subtracted is the caption's projection on BLANK's: as much as the search is close to blank images in the
# model (0.68 for "tree", 0.46 for "a cyclist in the rain" with CLIP), nothing where they're unrelated. A fixed share
# of BLANK's vector ranked by "not BLANK" in models whose texts aren't all alike (toy/colors: "not white").
CAPTION = "a photo of {}."
# searches that already say what kind of image they want are embedded as they are
DESCRIBES_AN_IMAGE = re.compile(r"\b(photos?|pictures?|images?|screenshots?|drawings?|paintings?|scans?|renders?)\b", re.IGNORECASE)
BLANK = "a blank, empty image."
BLANK_WEIGHT = 0.8


def caption_of(query: str) -> str:
  """What the model is given for a search: a caption, like the texts it was trained on"""
  return query if DESCRIBES_AN_IMAGE.search(query) else CAPTION.format(query.rstrip('. '))


def embed_text(query: str) -> Tuple[str, np.ndarray]:
  """
  (model, vector) of a search: the vector its caption's ranking is the dot product with (not a unit vector: scores
  aren't cosine similarities). Raises Unavailable.
  """
  described = info()
  model, dim = described['model'], described['dim']
  caption = _embed_text(model, dim, caption_of(query.strip()[:MAX_QUERY_LENGTH]))
  blank = _embed_text(model, dim, BLANK)
  return model, caption - BLANK_WEIGHT * max(0.0, float(caption @ blank)) * blank


def to_bytes(vector: np.ndarray) -> bytes:
  return np.asarray(vector, dtype=DTYPE).tobytes()


def from_bytes(data: bytes) -> np.ndarray:
  return np.frombuffer(bytes(data), dtype=DTYPE)


class Index:
  """
  A model's embeddings in this process, a row per input: int8 codes and a scale per row (a quarter of float32's memory,
  scores within ~0.002 of exact ones), and the input ids sorted to find rows. refresh() reads the rows computed since
  the last read (computed_at), at most every REFRESH_EVERY_S. Inputs deleted since keep their row: the search only ranks
  the ids the filters found in the database.
  """
  def __init__(self, model: str, patterns=((), ())):
    self.model = model
    # smart_search.projects: the inputs of these projects only
    self.patterns = patterns
    self._reset(0)
    self.since: Optional[datetime.datetime] = None
    self.checked_at = 0.0
    # whether refresh() read every row once
    self.loaded = False
    self.lock = threading.Lock()

  def _reset(self, dim: int):
    self.codes = np.zeros((0, dim), dtype=np.int8)
    self.scales = np.zeros(0, dtype=np.float32)
    self.ids = np.zeros(0, dtype=np.int64)  # by row
    self.sorted_ids = np.zeros(0, dtype=np.int64)
    self.sorted_rows = np.zeros(0, dtype=np.int64)

  def __len__(self):
    return len(self.ids)

  @property
  def dim(self) -> int:
    return self.codes.shape[1]

  def refresh(self, force: bool = False):
    with self.lock:
      if not force and time.monotonic() - self.checked_at < REFRESH_EVERY_S:
        return
      self.checked_at = time.monotonic()
      self.add(self.read_since(self.since))
      self.loaded = True

  def read_since(self, since: Optional[datetime.datetime]) -> List[tuple]:
    from sqlalchemy import text
    from .database import db_session
    # >=: rows of the same instant as the last ones read may have been committed after
    projects, params = projects_filter('e.test_input_id', self.patterns)
    rows = db_session.execute(text(f"""
      SELECT e.test_input_id, e.embedding, e.computed_at FROM input_embeddings e
      WHERE e.model = :model AND e.embedding IS NOT NULL {'AND e.computed_at >= :since' if since else ''} {projects}
      ORDER BY e.computed_at
    """), {"model": self.model, **params, **({"since": since} if since else {})}).fetchall()
    return [tuple(row) for row in rows]

  def rows_of(self, input_ids) -> np.ndarray:
    """The row of each input id, -1 for those without one"""
    input_ids = np.asarray(input_ids, dtype=np.int64)
    if not len(self.sorted_ids) or not len(input_ids):
      return np.full(len(input_ids), -1, dtype=np.int64)
    at = np.minimum(np.searchsorted(self.sorted_ids, input_ids), len(self.sorted_ids) - 1)
    return np.where(self.sorted_ids[at] == input_ids, self.sorted_rows[at], -1)

  @staticmethod
  def quantize(vectors: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    peak = np.abs(vectors).max(axis=1)
    scales = np.where(peak > 0, peak / 127, 1).astype(np.float32)
    return np.round(vectors / scales[:, None]).astype(np.int8), scales

  def add(self, rows: List[tuple]):
    """(input id, bytes, computed_at) rows: new inputs are appended, known ones replaced"""
    if not rows:
      return
    vectors = [from_bytes(data) for _, data, _ in rows]
    dim = len(vectors[0])
    if self.dim not in (0, dim) or not len(self):
      if len(self):
        # rows of another size under the same model name: a service that changed its model but not its name
        logger.warning("embeddings of %s have %s dimensions, not %s: read again", self.model, dim, self.dim)
      self._reset(dim)
    # the last row of an input wins (rows come by computed_at)
    latest = {int(input_id): vector for (input_id, _, _), vector in zip(rows, vectors) if len(vector) == dim}
    if latest:
      ids = np.fromiter(latest, dtype=np.int64, count=len(latest))
      codes, scales = self.quantize(np.stack(list(latest.values())).astype(np.float32))
      known = self.rows_of(ids)
      old = known >= 0
      self.codes[known[old]], self.scales[known[old]] = codes[old], scales[old]
      if (~old).any():
        self.codes = np.concatenate([self.codes, codes[~old]])
        self.scales = np.concatenate([self.scales, scales[~old]])
        self.ids = np.concatenate([self.ids, ids[~old]])
        self.sorted_rows = np.argsort(self.ids, kind='stable')
        self.sorted_ids = self.ids[self.sorted_rows]
    self.since = max(computed_at for _, _, computed_at in rows)

  def vector(self, input_id: int) -> Optional[np.ndarray]:
    row = int(self.rows_of([input_id])[0])
    return None if row < 0 else self.codes[row].astype(np.float32) * self.scales[row]

  def rank(self, candidates: Sequence[int], query: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """(ids, scores) of the candidates that have an embedding, the most similar first (cosine similarity)"""
    rows = self.rows_of(np.fromiter(candidates, dtype=np.int64, count=len(candidates)))
    rows = rows[rows >= 0]
    if not len(rows) or self.dim != len(query):
      return np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.float32)
    scores = (self.codes[rows].astype(np.float32) @ np.asarray(query, dtype=np.float32)) * self.scales[rows]
    # stable: ties keep the filters' order
    order = np.argsort(-scores, kind='stable')
    return self.ids[rows[order]], scores[order]


_indexes: Dict[str, Index] = {}
_indexes_lock = threading.Lock()


def index_of(model: str) -> Index:
  patterns = project_patterns()
  with _indexes_lock:
    if model not in _indexes or _indexes[model].patterns != patterns:
      # one model and one choice of projects at a time: the others' vectors aren't kept
      _indexes.clear()
      _indexes[model] = Index(model, patterns)
    index = _indexes[model]
  index.refresh()
  return index


# candidates whose vectors are read from the database for each search, without ever loading the index
DIRECT_MAX = 5_000
# ...and until the index is loaded: ~0.5 s for 50k. More: the search waits for the index
DIRECT_MAX_WITHOUT_INDEX = 50_000


def read_index(model: str, input_ids: Sequence[int]) -> Index:
  """An index of these inputs only, read from the database: the same codes, so the same scores, as the whole one's"""
  from sqlalchemy import text
  from .database import db_session
  patterns = project_patterns()
  projects, params = projects_filter('e.test_input_id', patterns)
  rows = db_session.execute(text(f"""
    SELECT e.test_input_id, e.embedding, e.computed_at FROM input_embeddings e
    WHERE e.model = :model AND e.embedding IS NOT NULL AND e.test_input_id = ANY(:ids) {projects}
    ORDER BY e.computed_at
  """), {"model": model, "ids": [int(i) for i in input_ids], **params}).fetchall()
  index = Index(model, patterns)
  index.add([tuple(row) for row in rows])
  return index


def loaded_index(model: str) -> Optional[Index]:
  """The index of every input if this process has it, up to date; else None, and it's loaded in the background"""
  with _indexes_lock:
    index = _indexes.get(model)
  if index is not None and index.loaded and index.patterns == project_patterns():
    index.refresh()
    return index
  from . import background
  background.submit(('embeddings-index', model), lambda: index_of(model))
  return None


def index_for(model: str, candidates: Sequence[int]) -> Tuple[Index, str]:
  """(an index that has the candidates' vectors, where they were read)"""
  if len(candidates) <= DIRECT_MAX:
    return read_index(model, candidates), 'database'
  index = loaded_index(model)
  if index is not None:
    return index, 'memory'
  if len(candidates) <= DIRECT_MAX_WITHOUT_INDEX:
    return read_index(model, candidates), 'database, loading the index'
  return index_of(model), 'loaded the index'


def rank(model: str, candidates: Sequence[int], query: np.ndarray) -> Tuple[np.ndarray, np.ndarray, str]:
  """(ids, scores) of the candidates that have an embedding, the most similar first, and where the vectors were read"""
  index, where = index_for(model, candidates)
  return (*index.rank(candidates, query), where)


def count(model: str, candidates: Sequence[int]) -> int:
  """How many of the candidates `rank` ranks: those with an embedding. Their vectors aren't read"""
  if not len(candidates):
    return 0
  from sqlalchemy import text
  from .database import db_session
  projects, params = projects_filter('e.test_input_id')
  return db_session.execute(text(f"""
    SELECT count(*) FROM input_embeddings e
    WHERE e.model = :model AND e.embedding IS NOT NULL AND e.test_input_id = ANY(:ids) {projects}
  """), {"model": model, "ids": [int(i) for i in candidates], **params}).scalar() or 0


def vector_of(model: str, input_id: int) -> Optional[np.ndarray]:
  """The input's vector, None when it has none"""
  return read_index(model, [input_id]).vector(input_id)


def forget():
  """Frees the vectors' memory: smart search was turned off"""
  with _indexes_lock:
    _indexes.clear()


def preview_arrived(input_id: int):
  """A run sent a preview of the input: the index_inputs job forgets why it skipped it, and embeds the preview"""
  from sqlalchemy import text
  from .database import db_session
  db_session.execute(text("DELETE FROM input_embeddings WHERE test_input_id = :id AND embedding IS NULL"), {"id": input_id})
  db_session.commit()


def status() -> dict:
  """What the Inputs tab says of smart search: {configured, available, model, error}"""
  if not configured():
    return {"configured": False, "available": False, "model": None, "error": None}
  try:
    return {"configured": True, "available": True, "model": info()['model'], "error": None}
  except Unavailable as e:
    return {"configured": True, "available": False, "model": None, "error": str(e)}
