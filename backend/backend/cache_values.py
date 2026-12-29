"""
The values the backend's processes share in Redis (hybrid_cache.py, inputs/metadata_store.py): pickled, and signed.

Unpickling runs what the pickle says. Redis only has the network between it and the other services: whoever reaches it
writes there. So we only unpickle what a process with the server's secret key wrote, for that key of the cache: a value
copied from another key isn't read either. Anything else, like the unsigned values of older versions, isn't cached.
Nothing else in the backend unpickles what it reads from Redis (tests/test_cache_values.py).
"""
import hashlib
import hmac
import pickle
from typing import Any, Tuple

SIGNATURE_BYTES = hashlib.sha256().digest_size


def _signature(key: str, value) -> bytes:
  from backend.flask_app import app
  secret = app.secret_key if isinstance(app.secret_key, bytes) else str(app.secret_key).encode()
  signing_key = hmac.digest(secret, b'qaboard-cache-values', 'sha256')
  # the key's digest: a fixed length, so that no key ends with the start of another's value
  signature = hmac.new(signing_key, hashlib.sha256(key.encode()).digest(), 'sha256')
  signature.update(value)
  return signature.digest()


def dumps(key: str, value: Any) -> bytes:
  """What to save in Redis at `key`"""
  pickled = pickle.dumps(value, protocol=pickle.HIGHEST_PROTOCOL)
  return _signature(key, pickled) + pickled


def loads(key: str, saved: Any) -> Tuple[bool, Any]:
  """(True, the value) read from Redis at `key`, or (False, None) if there's none that we wrote"""
  if not saved or len(saved) <= SIGNATURE_BYTES:
    return False, None
  # not a copy: the metadata's stores take tens of MB
  signature, pickled = saved[:SIGNATURE_BYTES], memoryview(saved)[SIGNATURE_BYTES:]
  if not hmac.compare_digest(signature, _signature(key, pickled)):
    return False, None
  return True, pickle.loads(pickled)
