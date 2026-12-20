"""
Where a request's time went, in its answer's `Server-Timing` header: browsers show it in their developer tools
(Network, a request's Timing tab), next to the time they waited for a connection and for the answer.

    with timed('page'):
      rows = ...
    with timed('store') as span:
      span['desc'] = 'built'      # optional: what happened

Every answer has `total`, the time the server took. Outside a request (jobs, background threads, tests), `timed`
measures nothing. The cost is two clock reads per span.
"""
import re
import time
from contextlib import contextmanager
from typing import List, Optional

from flask import g, has_request_context

# spans kept per request: a loop that times each of its turns doesn't make a header nginx refuses
MAX_SPANS = 30


def spans() -> Optional[List[dict]]:
  if not has_request_context():
    return None
  if 'server_timing' not in g:
    g.server_timing = []
  return g.server_timing


@contextmanager
def timed(name: str, desc: Optional[str] = None):
  """Times its block as `name` in the request's Server-Timing. Yields the span: set its 'desc' to say what happened."""
  span = {"name": name, "desc": desc, "dur": 0.0}
  started = time.perf_counter()
  try:
    yield span
  finally:
    span["dur"] = (time.perf_counter() - started) * 1000
    recorded = spans()
    if recorded is not None and len(recorded) < MAX_SPANS:
      recorded.append(span)


def recorded(name: str) -> bool:
  """Whether a span of this name was timed in the request"""
  return any(span["name"] == name for span in spans() or [])


def header(total_ms: Optional[float] = None) -> str:
  parts = []
  if total_ms is not None:
    parts.append(f"total;dur={total_ms:.1f}")
  for span in spans() or []:
    # names are tokens, descriptions quoted strings (RFC 7230): ours are, whatever a caller passes
    part = f"{re.sub(r'[^A-Za-z0-9_-]', '_', span['name'])};dur={span['dur']:.1f}"
    if span.get("desc"):
      desc = re.sub(r'[^A-Za-z0-9 _.,:/-]', '', str(span['desc']))[:60]
      part += f';desc="{desc}"'
    parts.append(part)
  return ", ".join(parts)


def register(app):
  """After backend/monitoring.py's hooks: `total` is the time since the request started (g.metrics_started)"""
  @app.after_request
  def add_server_timing(response):
    try:
      started = g.get('metrics_started')
      value = header((time.perf_counter() - started) * 1000 if started is not None else None)
      if value:
        # endpoints that time themselves (api/image.py) keep theirs, with ours
        own = response.headers.get('Server-Timing')
        response.headers['Server-Timing'] = f"{value}, {own}" if own else value
    except Exception:
      pass
    return response
