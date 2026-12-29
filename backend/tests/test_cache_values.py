"""What the backend's processes share in Redis is signed: nothing else is unpickled (backend/cache_values.py)"""
import pickle
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend import cache_values, hybrid_cache
from backend.inputs import metadata_store


class Redis:
  def __init__(self):
    self.values = {}

  def get(self, key):
    return self.values.get(key)

  def mget(self, keys):
    return [self.values.get(key) for key in keys]

  def set(self, key, value, ex=None):
    self.values[key] = value


ran = []


class RunsCode:
  def __reduce__(self):
    return ran.append, ("unpickled",)


@pytest.fixture
def redis(monkeypatch):
  ran.clear()
  fake = Redis()
  monkeypatch.setattr(hybrid_cache, 'redis_client', fake)
  monkeypatch.setattr(hybrid_cache, 'redis_available', lambda: True)
  return fake


@pytest.mark.parametrize('value', [None, 0, b'jpeg', {"a": [1, (2, 3)]}])
def test_round_trip(value):
  assert cache_values.loads('key', cache_values.dumps('key', value)) == (True, value)


def test_only_reads_what_we_wrote(monkeypatch):
  ran.clear()
  forged = pickle.dumps(RunsCode())
  written = cache_values.dumps('key', "value")
  for saved in (None, b'', forged, b'\0' * cache_values.SIGNATURE_BYTES + forged, written[:cache_values.SIGNATURE_BYTES] + forged, written[:-1], written + b'.'):
    assert cache_values.loads('key', saved) == (False, None)
  # another key's value, another server's
  assert cache_values.loads('key 2', written) == (False, None)
  monkeypatch.setattr('backend.flask_app.app', SimpleNamespace(secret_key='another'))
  assert cache_values.loads('key', written) == (False, None)
  assert not ran


def test_hybrid_cache_computes_what_it_cant_trust(redis):
  calls = []

  @hybrid_cache.hybrid_cache(ttl=60)
  def double(x):
    calls.append(x)
    return 2 * x

  assert double(2) == 4
  [key] = redis.values
  redis.values[key] = pickle.dumps(RunsCode())
  hybrid_cache.thread_local.caches.clear()
  assert double(2) == 4 and calls == [2, 2] and not ran
  # and saves its own value there: the next process reads it
  hybrid_cache.thread_local.caches.clear()
  assert double(2) == 4 and calls == [2, 2]


def test_metadata_store_computes_what_it_cant_trust(redis):
  key = metadata_store.REDIS_KEY.format('scope')
  redis.values = {key: pickle.dumps(RunsCode()), key + metadata_store.VERSION_SUFFIX: pickle.dumps(RunsCode())}
  assert metadata_store.shared_store(key) == (False, None, None)
  redis.values[key + metadata_store.VERSION_SUFFIX] = cache_values.dumps(key + metadata_store.VERSION_SUFFIX, (1, 2))
  assert metadata_store.shared_store(key, (1, 2)) == (False, None, None)
  redis.values[key] = cache_values.dumps(key, "the store")
  assert metadata_store.shared_store(key, (1, 2)) == (True, (1, 2), "the store")
  assert not ran


def test_values_are_unpickled_in_one_place():
  """fs_utils reads files written by its own child process, not Redis"""
  backend = Path(cache_values.__file__).parent
  assert sorted(p.name for p in backend.rglob('*.py') if 'pickle.load' in p.read_text()) == ['cache_values.py', 'fs_utils.py']
