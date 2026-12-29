import os
import functools
import time
import threading
from collections import OrderedDict

import redis

from . import cache_values

redis_client = redis.Redis(
    host=os.environ.get("REDIS_HOST", "localhost"),
    port=int(os.environ.get("REDIS_PORT", "6379")),
    password=os.environ.get("REDIS_PASSWORD") or None,
    db=0,
    # Don't block requests for long if redis is unreachable
    socket_connect_timeout=2,
    socket_timeout=2,
)

# Once Redis failed (down, or unreachable: the client retries for seconds), it's not asked again for a while
REDIS_RETRY_AFTER = 30
redis_down_until = [0.0]


def redis_available() -> bool:
    return time.monotonic() >= redis_down_until[0]


def redis_failed():
    redis_down_until[0] = time.monotonic() + REDIS_RETRY_AFTER


# Thread-local cache
thread_local = threading.local()


class LocalCache:
    """A small LRU cache whose entries expire after `ttl` seconds"""
    def __init__(self, ttl, maxsize):
        self.ttl, self.maxsize = ttl, maxsize
        self.entries = OrderedDict()  # key => (expires_at, value)

    def get(self, key):
        """(True, value) if the key is cached and fresh, else (False, None)"""
        entry = self.entries.get(key)
        if entry is None:
            return False, None
        expires_at, value = entry
        if expires_at <= time.monotonic():
            del self.entries[key]
            return False, None
        self.entries.move_to_end(key)
        return True, value

    def set(self, key, value):
        self.entries[key] = (time.monotonic() + self.ttl, value)
        self.entries.move_to_end(key)
        while len(self.entries) > self.maxsize:
            self.entries.popitem(last=False)


def get_many(keys) -> dict:
    """{key: value} of the keys the processes share in Redis, in one round-trip. Empty if Redis is down."""
    if not keys or not redis_available():
        return {}
    try:
        saved = redis_client.mget(keys)
    except redis.RedisError:
        redis_failed()
        return {}
    values = {}
    for key, value in zip(keys, saved):
        try:
            found, value = cache_values.loads(key, value)
        except Exception:  # e.g. pickled by another version
            continue
        if found:
            values[key] = value
    return values


def set_many(values: dict, ttl) -> None:
    """Shares {key: value} in Redis for `ttl` seconds, in one round-trip. Redis is only a cache: this never fails."""
    if not values or not redis_available():
        return
    try:
        pipeline = redis_client.pipeline(transaction=False)
        for key, value in values.items():
            pipeline.set(key, cache_values.dumps(key, value), ex=ttl)
        pipeline.execute()
    except redis.RedisError:
        redis_failed()


def hybrid_cache(ttl=60, maxsize=128):
    """Hybrid cache: thread-local (fast, at most `maxsize` entries per function and thread) + Redis (shared).
    Both keep results for `ttl` seconds."""

    def decorator(func):
        name = f"{func.__module__}.{func.__qualname__}"

        def local_cache():
            # Ensure thread has its own cache instance
            caches = getattr(thread_local, "caches", None)
            if caches is None:
                caches = thread_local.caches = {}
            if name not in caches:
                caches[name] = LocalCache(ttl, maxsize)
            return caches[name]

        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            cache = local_cache()
            cache_key = f"{name}:{args}:{kwargs}"

            # 1️⃣ Check thread-local cache
            found, result = cache.get(cache_key)
            if found:
                return result

            # 2️⃣ Check Redis cache
            # Redis is only a cache: if it's down we compute the result instead of failing the request
            result = None
            if redis_available():
                try:
                    result = redis_client.get(cache_key)
                except redis.RedisError:
                    redis_failed()
            if result is not None:
                try:
                    found, result = cache_values.loads(cache_key, result)
                    if found:
                        # what's left of its TTL in redis would be better, it's another round-trip
                        cache.set(cache_key, result)
                        return result
                except Exception:
                    pass

            # 3️⃣ Compute result and store in both caches
            result = func(*args, **kwargs)

            cache.set(cache_key, result)
            if redis_available():
                try:
                    redis_client.set(cache_key, cache_values.dumps(cache_key, result), ex=ttl)  # Store in Redis
                except redis.RedisError:
                    redis_failed()

            return result

        def cache_clear():
            """Forgets the results of the function: this thread's, and those in Redis (e.g. between tests)"""
            caches = getattr(thread_local, "caches", None)
            if caches is not None:
                caches.pop(name, None)
            try:
                keys = list(redis_client.scan_iter(match=f"{name}:*"))
                if keys:
                    redis_client.delete(*keys)
            except redis.RedisError:
                pass

        setattr(wrapper, 'cache_clear', cache_clear)
        return wrapper

    return decorator
