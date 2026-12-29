"""
The Inputs page's metadata facets, counted in memory: what metadata_values_sql (backend/inputs/catalog.py) answers, in
~1/10 of the time. The facets group every key and value of every input that matches: in SQL that's a lookup per input
in input_metadata, then grouping their rows (~20 µs per input on PostgreSQL 12, ~0.15 s for 5k inputs, 0.45 s for 20k).

Per scope (projects), a `Store` keeps the scope's rows of input_metadata as arrays (an input, its value, its JSON type,
by key), and what the facets need of each value: its key, its text, its number, its order among the key's values in the
database's collation (ties between values counted as often are broken in that order, like ORDER BY value). It is built
from SQL on a miss (~0.1-0.2 s for 20k inputs with 15 keys, ~2 s for 2M rows, ~350 MB at its peak), and kept while
`version` is the same: the scope's inputs (count, latest id) and the metadata generation (input_catalog.facets_version),
at most FACETS_TTL. One process builds it at a time (a lock in Redis): the others wait for its copy in Redis.

SQL still decides which inputs match: facets_of asks for the ids of the matches and, per input, which metadata filters
it passes (`bits`), in the query that counts the folders. Here we count the inputs that pass every filter (the
facets), and for each filtered key those that pass every filter but the key's own (its facet).

Answers are those of metadata_values_sql: the tests run both (backend/tests/test_input_catalog.py). Not the same:
- log histograms compute ln() with Python's libm, PostgreSQL with its own (musl in the alpine images): a value exactly
  on a bin's edge may fall in the next bin (never seen on the tests' and the benchmark's data);
- facets of keys whose values are searched (`metadata_values`) are counted in SQL only.
Scopes with more than MAX_ROWS rows are counted in SQL (~7 times slower: 1.35 s for 2M rows, against 0.2 s). A store takes
~10 bytes per row, plus ~150 per distinct value: 36 MB for 2M rows with 214k distinct values, in each process.
"""
import logging
import math
import os
import pickle
import threading
import time
from decimal import Decimal
from fractions import Fraction
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np

from .. import cache_values


logger = logging.getLogger(__name__)


# rows of input_metadata (inputs x keys) above which a scope is counted in SQL (QABOARD_METADATA_STORE_MAX_ROWS)
MAX_ROWS = int(os.environ.get('QABOARD_METADATA_STORE_MAX_ROWS', 5_000_000))
# rows kept by a process, all scopes together (~20 bytes per row, plus ~150 per distinct value): the oldest go first
MAX_ROWS_KEPT = 2 * MAX_ROWS
# QABOARD_METADATA_STORE=0: always count in SQL
ENABLED = os.environ.get('QABOARD_METADATA_STORE', '1') not in ('0', 'false', 'no')
# stores are shared by the server's processes through Redis
SHARED = True


class Store:
  def __init__(self, ids, rows, values, keys):
    """
    `ids`: the scope's inputs with metadata, sorted. `rows`: (input's index in ids, value, type), the value a local
    index (1..V) in `values`, sorted by key. `values`: [(key's index, text, number as text or None)] in order (key,
    value) of the database's collation, `keys`: [text] in the database's collation.
    """
    from .catalog import METADATA_TYPES
    self.ids = ids
    self.keys = keys
    n_values = len(values) + 1
    self.value_key = np.array([0] + [v[0] for v in values], dtype=np.int32)
    self.value_text: List[Optional[str]] = [None] + [v[1] for v in values]
    # numbers: as floats, and exactly (`number`, from their text) when floats aren't enough. Not kept as Decimals: ~100
    # bytes each
    numbers = [None] + [None if v[2] is None else Decimal(v[2]) for v in values]
    self.value_is_number = np.array([d is not None for d in numbers], dtype=bool)
    self.value_float = np.array([np.nan if d is None else float(d) for d in numbers], dtype=float)
    self.value_integer = np.array([d is not None and d == d.to_integral_value() for d in numbers], dtype=bool)
    # the numbers' order (within their key), for exact minimums and maximums (floats may tie)
    self.value_number_rank = np.zeros(n_values, dtype=np.int64)
    numbered = sorted((i for i in range(1, n_values) if numbers[i] is not None), key=lambda i: numbers[i])
    self.value_number_rank[numbered] = np.arange(len(numbered))
    row_input, row_value, row_type = rows
    order = np.argsort(self.value_key[row_value], kind='stable')
    self.row_input, self.row_value, self.row_type = row_input[order], row_value[order], row_type[order]
    row_keys = self.value_key[self.row_value]
    self.key_start = np.searchsorted(row_keys, np.arange(len(keys)), side='left')
    self.key_end = np.searchsorted(row_keys, np.arange(len(keys)), side='right')
    self.key_index = {key: i for i, key in enumerate(keys)}
    self.string, self.boolean = METADATA_TYPES['string'], METADATA_TYPES['boolean']

  def number(self, value: int) -> Decimal:
    """A value's number, exactly: its text, as PostgreSQL reads it (metadata_values.number)"""
    return Decimal(self.value_text[value])  # type: ignore

  def positions(self, input_ids: np.ndarray) -> Tuple[np.ndarray, np.ndarray]:
    """(the inputs' indices in `ids`, those of `input_ids` found), for inputs of the scope with metadata"""
    if not len(self.ids) or not len(input_ids):
      return np.zeros(0, dtype=np.int64), np.zeros(len(input_ids), dtype=bool)
    pos = np.searchsorted(self.ids, input_ids)
    pos[pos >= len(self.ids)] = 0
    found = self.ids[pos] == input_ids
    return pos[found], found

  def rows_of(self, selected: np.ndarray, key: Optional[int] = None) -> Tuple[np.ndarray, np.ndarray]:
    """(values, types) of the rows of the inputs `selected` (a mask on `ids`), of every key or of one"""
    if key is None:
      row_input, row_value, row_type = self.row_input, self.row_value, self.row_type
    else:
      s = slice(self.key_start[key], self.key_end[key])
      row_input, row_value, row_type = self.row_input[s], self.row_value[s], self.row_type[s]
    keep = selected[row_input]
    return row_value[keep], row_type[keep]

  def facets(self, values: np.ndarray, types: np.ndarray, limit: Optional[int] = None) -> List[dict]:
    """The rows metadata_values_sql answers, for these rows of input_metadata (values, types)"""
    from .catalog import MAX_METADATA_KEYS, MAX_METADATA_FACET_VALUES
    n = len(self.value_key)
    count = np.bincount(values, minlength=n)
    strings = np.bincount(values[types == self.string], minlength=n)
    booleans = np.bincount(values[types == self.boolean], minlength=n)
    present = np.flatnonzero(count)
    present = present[present > 0]
    if not len(present):
      return []
    present_keys = self.value_key[present]
    key_count = np.bincount(present_keys, weights=count[present], minlength=len(self.keys)).astype(np.int64)
    key_distinct = np.bincount(present_keys, minlength=len(self.keys))
    # the most common keys, then by name (the keys' indices are in the database's collation)
    keys = [k for k in np.lexsort((np.arange(len(self.keys)), -key_count)) if key_distinct[k]][:limit or MAX_METADATA_KEYS]
    # the values by key (present is sorted, and so are the values within a key)
    by_key = np.argsort(present_keys, kind='stable')
    starts = np.searchsorted(present_keys[by_key], np.arange(len(self.keys)), side='left')
    ends = np.searchsorted(present_keys[by_key], np.arange(len(self.keys)), side='right')
    rows = []
    for k in keys:
      idx = present[by_key[starts[k]:ends[k]]]
      c = count[idx]
      is_number = self.value_is_number[idx]
      row = {"key": self.keys[k], "count": int(key_count[k]), "distinct": int(key_distinct[k]), "type": 'mixed',
             "min": None, "max": None, "integers": None, "numbers_as_text": None, "low": None, "high": None, "bins": None,
             "histogram": None, "log_low": None, "log_high": None, "log_histogram": None}
      if is_number.all():
        row['type'] = 'number'
      elif (booleans[idx] == c).all():
        row['type'] = 'boolean'
      elif (strings[idx] == c).all():
        row['type'] = 'string'
      # the most common values, then in the database's collation (their order in `idx`)
      top = np.lexsort((idx, -c))[:MAX_METADATA_FACET_VALUES]
      row['values'] = [{"value": self.value_text[idx[i]], "count": int(c[i])} for i in top]
      if row['type'] == 'number':
        row.update(self.histograms(idx, c, strings))
      rows.append(row)
    return rows

  def histograms(self, idx: np.ndarray, c: np.ndarray, strings: np.ndarray) -> dict:
    """min, max, integers, numbers_as_text, the bins and the log bins of a number key's values `idx` (counts `c`)"""
    from .catalog import METADATA_HISTOGRAM_BINS, METADATA_LOG_RATIO
    ranks = self.value_number_rank[idx]
    low_value = self.number(idx[np.argmin(ranks)])
    high_value = self.number(idx[np.argmax(ranks)])
    integers = bool(self.value_integer[idx].all())
    lo, hi = Fraction(low_value), Fraction(high_value)
    bins = METADATA_HISTOGRAM_BINS
    few = integers and hi - lo < bins
    high = hi + 1 if few else hi
    n_bins = int(hi - lo + 1) if few else bins if hi > lo else 1
    row = {"min": low_value, "max": high_value, "integers": integers, "numbers_as_text": bool((strings[idx] > 0).any()),
           "low": low_value, "high": high_value + 1 if few else high_value, "bins": n_bins}
    if high > lo:
      which = exact_bins(self.value_float[idx], lambda i: self.number(idx[i]), lo, high, n_bins)
    else:
      which = np.ones(len(idx), dtype=np.int64)
    row['histogram'] = bins_of(which, c)
    if lo > 0 and hi >= lo * METADATA_LOG_RATIO and not few:
      # in floats, like PostgreSQL's ln(float8): ((ln(x) - low) * bins) / (high - low)
      log_low, log_high = math.log(float(low_value)), math.log(float(high_value))
      logs = np.array([math.log(x) for x in self.value_float[idx]])
      log_which = np.minimum(np.floor((logs - log_low) * bins / (log_high - log_low)).astype(np.int64) + 1, bins)
      row.update({"log_low": log_low, "log_high": log_high, "log_histogram": bins_of(log_which, c)})
    return row


def exact_bins(floats: np.ndarray, number: Callable[[int], Decimal], low: Fraction, high: Fraction, n_bins: int) -> np.ndarray:
  """
  min(floor((x - low) * n_bins / (high - low)) + 1, n_bins) for each number x, exactly: in floats, and exactly (in
  fractions) those whose float result is too close to an integer to be sure of its floor.
  """
  low_f, high_f = float(low), float(high)
  with np.errstate(all='ignore'):
    q = (floats - low_f) * n_bins / (high_f - low_f)
    # a generous bound of the float error: the operands' rounding, scaled by the division
    error = 8 * np.finfo(float).eps * ((np.abs(floats) + abs(low_f) + abs(high_f)) * n_bins / abs(high_f - low_f) + np.abs(q))
    unsure = ~np.isfinite(q) | ~np.isfinite(error) | (np.abs(q - np.round(q)) <= error)
  which = np.where(unsure, 0, np.floor(np.where(unsure, 0, q))).astype(np.int64)
  span = high - low
  for i in np.flatnonzero(unsure):
    which[i] = (Fraction(number(int(i))) - low) * n_bins // span
  return np.minimum(which + 1, n_bins)


def bins_of(which: np.ndarray, counts: np.ndarray) -> List[dict]:
  totals = np.bincount(which, weights=counts)
  return [{"bin": int(b), "count": int(totals[b])} for b in np.flatnonzero(totals)]


# Building a scope's store: its rows of input_metadata as one array (one aggregate keeps the columns aligned), as text
# (~2 times faster than rows, or than several arrays), then their values and keys. ~0.2-0.3 s for 286k rows.
ROWS_SQL = """
  WITH s AS (SELECT DISTINCT test_input_id FROM input_projects WHERE project_id = ANY(:projects)),
  r AS (
    SELECT im.test_input_id, im.value_id, im.type FROM s JOIN input_metadata im ON im.test_input_id = s.test_input_id
    LIMIT :limit
  )
  SELECT count(*) AS n, array_agg(ARRAY[r.test_input_id, r.value_id, r.type])::text AS rows FROM r
"""
# Their values, as arrays too (the aggregates of a query level see the rows in the same order): `rank` is their order
# by key and text in the database's collation (as JSON rows, or several aggregates with ORDER BY: 3-6 times slower)
VALUES_SQL = """
  SELECT json_build_array(array_agg(d.id), array_agg(d.key_id), json_agg(d.value), array_agg(d.number::text), array_agg(d.rank)) AS values
  FROM (
    SELECT d.id, d.key_id, d.value, d.number, row_number() OVER (ORDER BY d.key_id, d.value) AS rank
    FROM metadata_values d WHERE d.id = ANY(CAST(:ids AS integer[]))
  ) d
"""
KEYS_SQL = "SELECT id, key FROM metadata_keys WHERE id = ANY(CAST(:ids AS integer[])) ORDER BY key"


def build(projects: Sequence[str]) -> Optional[Store]:
  """The scope's store, from SQL. None when it has more than MAX_ROWS rows"""
  from .catalog import rows_of, one_of
  found = one_of(ROWS_SQL, {"projects": list(projects), "limit": MAX_ROWS + 1}) or {}
  n = int(found.get('n') or 0)
  if n > MAX_ROWS:
    return None
  text = (found.get('rows') or '').replace('{', '').replace('}', '')
  table = np.fromstring(text, dtype=np.int64, sep=',').reshape(-1, 3) if n else np.zeros((0, 3), dtype=np.int64)
  ids, row_input = np.unique(table[:, 0], return_inverse=True)
  unique_values, row_value = np.unique(table[:, 1], return_inverse=True)
  # as text: psycopg2 would make 40k ints of a list of 40k ints, slowly
  found_values = one_of(VALUES_SQL, {"ids": "{" + ",".join(str(i) for i in unique_values) + "}"}) if len(unique_values) else None
  value_ids, value_keys, texts, numbers, ranks = (found_values or {}).get('values') or [[]] * 5
  values = sorted(zip(ranks, value_ids, value_keys, texts, numbers)) if value_ids else []
  values = [(value_id, key_id, text, number) for _, value_id, key_id, text, number in values]
  keys = rows_of(KEYS_SQL, {"ids": sorted({v[1] for v in values})}) if values else []
  key_index = {k['id']: i for i, k in enumerate(keys)}
  # local values: 1..V, in the order of `values` (by key id, then their text in the database's collation)
  local = {v[0]: i for i, v in enumerate(values, start=1)}
  to_local = np.array([local[int(i)] for i in unique_values], dtype=np.int32)
  return Store(
    ids=ids,
    rows=(row_input.astype(np.int32).ravel(), to_local[row_value.ravel()], table[:, 2].astype(np.int8)),
    values=[(key_index[key_id], value, number) for _, key_id, value, number in values],
    keys=[k['key'] for k in keys],
  )


# Built stores, by scope: (version, when, store). Shared by the process's threads, and with other processes through Redis
_stores: Dict[tuple, Tuple[tuple, float, Optional[Store]]] = {}
# one build at a time per scope (other threads wait for it), any number of scopes at once
_locks: Dict[tuple, threading.Lock] = {}
_locks_lock = threading.Lock()
# The latest store of a scope in Redis, and its version: one per scope, replaced (a store of 2M rows is ~26 MB). Pickled: when
# `Store` changes or moves, change the number, as the servers of a rolling deploy can't read each other's
REDIS_KEY = "qaboard:inputs:metadata-store:2:{}"
VERSION_SUFFIX = ":version"
# held by the process that builds a scope's store: the others wait for its copy, BUILD_WAIT_S at most
LOCK_SUFFIX = ":building"
BUILD_WAIT_S = 30
# Redis keeps a scope's latest store that long: requests count with it while the next one is built (`last`), also
# those of a page people open once a day
SHARED_TTL = 7 * 24 * 3600


def kept_store(scope: tuple, version: tuple):
  """This process's store of the scope, when it's of this version: (version, when, store), else None"""
  from .catalog import FACETS_TTL
  kept = _stores.get(scope)
  return kept if kept and kept[0] == version and time.monotonic() - kept[1] < FACETS_TTL else None


def keep(scope: tuple, version: tuple, store: Optional[Store]):
  with _locks_lock:
    _stores.pop(scope, None)
    _stores[scope] = (version, time.monotonic(), store)
    # the oldest first, never the one just kept
    while len(_stores) > 1 and sum(len(kept[2].row_value) for kept in _stores.values() if kept[2] is not None) > MAX_ROWS_KEPT:
      oldest = next(iter(_stores))
      _stores.pop(oldest)
      _locks.pop(oldest, None)


def store_of(projects: Sequence[str], version: tuple) -> Optional[Store]:
  """The scope's store, built again when `version` changed, or after FACETS_TTL. None: count in SQL"""
  from ..hybrid_cache import redis_client, redis_available, redis_failed
  from ..server_timing import timed
  if not ENABLED:
    return None
  scope = tuple(projects)
  kept = kept_store(scope, version)
  if kept:
    return kept[2]
  with _locks_lock:
    lock = _locks.setdefault(scope, threading.Lock())
  with timed('store') as span, lock:
    kept = kept_store(scope, version)
    if kept:
      span['desc'] = 'waited for another thread'
      return kept[2]
    key = REDIS_KEY.format(pickle.dumps(scope).hex())
    shared = SHARED and redis_available()
    found, _, store = shared_store(key, version) if shared else (False, None, None)
    span['desc'] = 'from redis'
    if not found:
      # None: this process builds it without the lock (Redis failed)
      building = take_build_lock(key) if shared else None
      if building is False:
        # another process builds it: its copy, when it's there
        found, store = wait_for_store(key, version)
        span['desc'] = 'waited for another process'
      if not found:
        span['desc'] = 'built'
        try:
          store = build_safely(projects)
          if shared:
            try:
              pipeline = redis_client.pipeline(transaction=True)
              pipeline.set(key, cache_values.dumps(key, store), ex=SHARED_TTL)
              pipeline.set(key + VERSION_SUFFIX, cache_values.dumps(key + VERSION_SUFFIX, version), ex=SHARED_TTL)
              pipeline.execute()
            except Exception:
              redis_failed()
        finally:
          if building:
            release_build_lock(key)
    keep(scope, version, store)
    return store


def ready(projects: Sequence[str], version: tuple) -> bool:
  """Whether store_of answers without building: this process has the store of this version, or Redis does"""
  from ..hybrid_cache import redis_client, redis_available, redis_failed
  if not ENABLED:
    return True
  scope = tuple(projects)
  if kept_store(scope, version):
    return True
  if SHARED and redis_available():
    try:
      version_key = REDIS_KEY.format(pickle.dumps(scope).hex()) + VERSION_SUFFIX
      found, shared_version = cache_values.loads(version_key, redis_client.get(version_key))
      return found and shared_version == version
    except Exception:
      redis_failed()
  return False


def last(projects: Sequence[str]) -> Tuple[bool, Optional[Store]]:
  """
  (found, store): the scope's latest store, whatever its version: this process's, else the one in Redis (kept here
  with its version). What requests count with while the store of the scope's current version is built.
  """
  from ..hybrid_cache import redis_available
  if not ENABLED:
    return False, None
  scope = tuple(projects)
  kept = _stores.get(scope)
  if kept:
    return True, kept[2]
  if SHARED and redis_available():
    found, version, store = shared_store(REDIS_KEY.format(pickle.dumps(scope).hex()))
    if found and version is not None:
      keep(scope, version, store)
      return True, store
  return False, None


def shared_store(key: str, version: Optional[tuple] = None) -> Tuple[bool, Optional[tuple], Optional[Store]]:
  """(found, its version, store): the store another process built, from Redis. With `version`: only of this version"""
  from ..hybrid_cache import redis_client, redis_failed
  try:
    shared, shared_version = redis_client.mget([key, key + VERSION_SUFFIX])
    found, found_version = cache_values.loads(key + VERSION_SUFFIX, shared_version)
    if found and (version is None or found_version == version):
      found, store = cache_values.loads(key, shared)
      if found:
        return True, found_version, store
  except Exception:
    redis_failed()
  return False, None, None


def take_build_lock(key: str) -> Optional[bool]:
  """Whether this process builds the store (None: Redis failed, build it)"""
  from ..hybrid_cache import redis_client, redis_failed
  try:
    return bool(redis_client.set(key + LOCK_SUFFIX, os.getpid(), nx=True, ex=BUILD_WAIT_S * 2))
  except Exception:
    redis_failed()
    return None


def release_build_lock(key: str):
  from ..hybrid_cache import redis_client, redis_failed
  try:
    redis_client.delete(key + LOCK_SUFFIX)
  except Exception:
    redis_failed()


def wait_for_store(key: str, version: tuple) -> Tuple[bool, Optional[Store]]:
  """The store the process that holds the lock builds, BUILD_WAIT_S at most (then (False, None): build it here)"""
  from ..hybrid_cache import redis_client
  deadline = time.monotonic() + BUILD_WAIT_S
  while time.monotonic() < deadline:
    time.sleep(0.1)
    found, _, store = shared_store(key, version)
    if found:
      return found, store
    try:
      if not redis_client.exists(key + LOCK_SUFFIX):
        # it's done (another version: it read the scope before a change, or after), it failed or gave up: build it here
        found, _, store = shared_store(key, version)
        return found, store
    except Exception:
      return False, None
  return False, None


def build_safely(projects: Sequence[str]) -> Optional[Store]:
  """build(), in a savepoint: when it fails (a timeout, a bug), the facets are counted in SQL, in the same transaction"""
  from .catalog import execute
  execute("SAVEPOINT metadata_store", {})
  try:
    store = build(projects)
  except Exception:
    execute("ROLLBACK TO SAVEPOINT metadata_store", {})
    logger.exception("could not build the metadata facets' store: counted in SQL", extra={"projects": list(projects)})
    return None
  execute("RELEASE SAVEPOINT metadata_store", {})
  return store


def clear():
  """Forgets the stores: this process's, and those in Redis (e.g. between tests, whose inputs reuse ids)"""
  from ..hybrid_cache import redis_client
  with _locks_lock:
    _stores.clear()
  try:
    keys = list(redis_client.scan_iter(match=REDIS_KEY.format('*')))
    if keys:
      redis_client.delete(*keys)
  except Exception:
    pass


def counted(store: Store, found: Optional[str], n_keys: int, keys: Sequence[str]) -> Tuple[List[dict], Dict[str, Optional[dict]]]:
  """
  (the facets' rows, each filtered key's row): `found` is "id bits id bits ..." of the matches (facets_of's
  `metadata_matches`), bit i set when the input passes the filter of the i-th key of `keys`.
  """
  table = np.fromstring(found or '', dtype=np.int64, sep=' ').reshape(-1, 2) if found else np.zeros((0, 2), dtype=np.int64)
  pos, ok = store.positions(table[:, 0])
  bits = table[ok, 1]
  everything = (1 << n_keys) - 1
  selected = np.zeros(len(store.ids), dtype=bool)
  selected[pos[bits == everything]] = True
  rows = store.facets(*store.rows_of(selected))
  key_rows: Dict[str, Optional[dict]] = {}
  for i, key in enumerate(keys):
    k = store.key_index.get(key)
    if k is None:
      key_rows[key] = None
      continue
    others = np.zeros(len(store.ids), dtype=bool)
    others[pos[(bits | (1 << i)) == everything]] = True
    key_row = store.facets(*store.rows_of(others, k))
    key_rows[key] = key_row[0] if key_row else None
  return rows, key_rows
