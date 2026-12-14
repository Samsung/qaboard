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
  with the vectors in memory in each process (Index: float16, 1 KB per input with 512 dimensions, read again
  incrementally as the job adds rows). No pgvector: no extension to install, a brute-force product is ~10 ms for 100k
  inputs. Past a few million inputs, this is where an approximate index would go.
"""
import base64
import datetime
import logging
import os
import threading
import time
from functools import lru_cache
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np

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


def _call(method: str, path: str, payload: Optional[dict] = None) -> dict:
  """A call to the embeddings service, its JSON answer. Raises Unavailable."""
  import requests
  base = url()
  if base is None:
    raise Unavailable("No embeddings service: QABOARD_EMBEDDINGS_URL isn't set.")
  try:
    response = requests.request(method, f"{base}{path}", json=payload, timeout=TIMEOUT_S)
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


@lru_cache(maxsize=512)
def _embed_text(model: str, dim: int, query: str) -> np.ndarray:
  # `model` is in the key: a new model doesn't answer with the old one's vectors
  answer = _call('POST', '/embed/texts', {"texts": [query]})
  vectors = normalized(answer.get('embeddings'), dim)
  if len(vectors) != 1:
    raise Unavailable("The embeddings service must answer one vector per text")
  return vectors[0]


def embed_text(query: str) -> Tuple[str, np.ndarray]:
  """(model, vector) of a search. Raises Unavailable."""
  described = info()
  return described['model'], _embed_text(described['model'], described['dim'], query.strip()[:MAX_QUERY_LENGTH])


def to_bytes(vector: np.ndarray) -> bytes:
  return np.asarray(vector, dtype=DTYPE).tobytes()


def from_bytes(data: bytes) -> np.ndarray:
  return np.frombuffer(bytes(data), dtype=DTYPE)


class Index:
  """
  A model's embeddings in this process: a float16 matrix, a row per input. refresh() reads the rows computed since the
  last read (computed_at), at most every REFRESH_EVERY_S. Inputs deleted since keep their row: the search only ranks
  the ids the filters found in the database.
  """
  def __init__(self, model: str):
    self.model = model
    self.matrix = np.zeros((0, 0), dtype=DTYPE)
    self.ids = np.zeros(0, dtype=np.int64)
    self.rows: Dict[int, int] = {}
    self.since: Optional[datetime.datetime] = None
    self.checked_at = 0.0
    self.lock = threading.Lock()

  def __len__(self):
    return len(self.rows)

  def refresh(self, force: bool = False):
    with self.lock:
      if not force and time.monotonic() - self.checked_at < REFRESH_EVERY_S:
        return
      self.checked_at = time.monotonic()
      self.add(self.read_since(self.since))

  def read_since(self, since: Optional[datetime.datetime]) -> List[tuple]:
    from sqlalchemy import text
    from .database import db_session
    # >=: rows of the same instant as the last ones read may have been committed after
    rows = db_session.execute(text(f"""
      SELECT test_input_id, embedding, computed_at FROM input_embeddings
      WHERE model = :model AND embedding IS NOT NULL {'AND computed_at >= :since' if since else ''}
      ORDER BY computed_at
    """), {"model": self.model, **({"since": since} if since else {})}).fetchall()
    return [tuple(row) for row in rows]

  def add(self, rows: List[tuple]):
    """(input id, bytes, computed_at) rows: new inputs are appended, known ones replaced"""
    if not rows:
      return
    vectors = [from_bytes(data) for _, data, _ in rows]
    dim = len(vectors[0])
    if self.matrix.shape[1] not in (0, dim):
      # rows of another size under the same model name: a service that changed its model but not its name
      logger.warning("embeddings of %s have %s dimensions, not %s: read again", self.model, dim, self.matrix.shape[1])
      self.matrix, self.ids, self.rows = np.zeros((0, dim), dtype=DTYPE), np.zeros(0, dtype=np.int64), {}
    new: Dict[int, np.ndarray] = {}
    for (input_id, _, _), vector in zip(rows, vectors):
      if len(vector) != dim:
        continue
      row = self.rows.get(int(input_id))
      if row is not None:
        self.matrix[row] = vector
      else:
        new[int(input_id)] = vector
    new_ids, new_vectors = list(new), list(new.values())
    if new_ids:
      start = len(self.ids)
      self.matrix = np.concatenate([self.matrix.reshape(-1, dim), np.stack(new_vectors)]) if start else np.stack(new_vectors)
      self.ids = np.concatenate([self.ids, np.asarray(new_ids, dtype=np.int64)])
      self.rows.update({input_id: start + i for i, input_id in enumerate(new_ids)})
    self.since = max(computed_at for _, _, computed_at in rows)

  def vector(self, input_id: int) -> Optional[np.ndarray]:
    row = self.rows.get(int(input_id))
    return None if row is None else self.matrix[row].astype(np.float32)

  def rank(self, candidates: Sequence[int], query: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """(ids, scores) of the candidates that have an embedding, the most similar first (cosine similarity)"""
    rows = np.fromiter((self.rows.get(int(i), -1) for i in candidates), dtype=np.int64, count=len(candidates))
    rows = rows[rows >= 0]
    if not len(rows) or self.matrix.shape[1] != len(query):
      return np.zeros(0, dtype=np.int64), np.zeros(0, dtype=np.float32)
    scores = self.matrix[rows].astype(np.float32) @ np.asarray(query, dtype=np.float32)
    # stable: ties keep the filters' order
    order = np.argsort(-scores, kind='stable')
    return self.ids[rows[order]], scores[order]


_indexes: Dict[str, Index] = {}
_indexes_lock = threading.Lock()


def index_of(model: str) -> Index:
  with _indexes_lock:
    if model not in _indexes:
      # one model in use at a time: the others' vectors aren't kept
      _indexes.clear()
      _indexes[model] = Index(model)
    index = _indexes[model]
  index.refresh()
  return index


def status() -> dict:
  """What the Inputs tab says of smart search: {configured, available, model, error}"""
  if not configured():
    return {"configured": False, "available": False, "model": None, "error": None}
  try:
    return {"configured": True, "available": True, "model": info()['model'], "error": None}
  except Unavailable as e:
    return {"configured": True, "available": False, "model": None, "error": str(e)}
