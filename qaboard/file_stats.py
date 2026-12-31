"""
The stats of many files. On network filesystems (NFS...) each is a round trip, up to a millisecond: thousands of files
take seconds one after the other. Ask once per file, and here for many.
"""
import os
import time
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from itertools import islice

THREADS = 8
# We time these first ones: on local disks, where a stat takes microseconds, threads only slow things down
TIMED = 32
SLOW_S = 100e-6


def stat_of(path, follow_symlinks=True) -> os.stat_result | None:
  """None when there is nothing at the path (also broken links), or nothing we can know"""
  try:
    return os.stat(path, follow_symlinks=follow_symlinks)
  except (OSError, ValueError):
    return None


def in_threads(function, items: Iterable, timed=TIMED, slow_s=SLOW_S) -> list:
  """
  [function(item)...], several at a time when the first ones (`timed`) take more than `slow_s` seconds each. For
  functions that wait for the filesystem
  """
  items = iter(items)
  start = time.perf_counter()
  results = [function(item) for item in islice(items, timed)]
  if len(results) == timed and time.perf_counter() - start > timed * slow_s:
    rest = list(items)
    if len(rest) > THREADS:
      with ThreadPoolExecutor(THREADS) as pool:
        results.extend(pool.map(function, rest))
      return results
    items = iter(rest)
  results.extend(function(item) for item in items)
  return results


def stat_many(paths: Iterable, follow_symlinks=True) -> list[os.stat_result | None]:
  """stat_of() each path"""
  return in_threads(lambda path: stat_of(path, follow_symlinks), paths)
