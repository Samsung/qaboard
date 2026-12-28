"""
QA-Board's API called from inside the server, as whoever sent the request, for qaboard/evidence/answers.py to read through it
(api/point_of_view.py).

Each call is a request of its own to this app, in this process, with the caller's own credentials (their cookie or
their token): the same routes check the same rights as when their browser asks, and nothing is minted or stored.

A request's end closes its thread's database session: `in_thread` calls from another thread than the request's. End the
request's transaction first (db_session.remove()), else requests that each hold a connection wait for a second one.
"""
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, Optional, TypeVar
from urllib.parse import urlencode

from flask import request

from qaboard.evidence import answers as evidence
from qaboard.http_client import ResultsError

T = TypeVar('T')


def in_thread(work: Callable[[], T]) -> T:
  """The work's result, from a thread of its own: its database session isn't ours"""
  with ThreadPoolExecutor(1) as pool:
    return pool.submit(work).result()


class CallerApi(evidence.Api):
  """The API as the user who sent the current request: only GETs. Files aren't read through it."""
  in_checkout = False
  keep_cookies = False

  def __init__(self):
    self.base_url = request.host_url
    super().__init__(self.base_url, token='unused')
    self.headers = {name: request.headers[name] for name in ('Cookie', 'Authorization') if name in request.headers}

  def get(self, path: str, params: Optional[Dict[str, Any]] = None) -> Any:
    from backend.flask_app import app
    query = urlencode({k: v for k, v in (params or {}).items() if v is not None})
    response = app.test_client(use_cookies=False).get(f"/api/v1/{path.lstrip('/')}?{query}", headers=self.headers, base_url=self.base_url)
    data = response.get_json(silent=True)
    if response.status_code >= 400:
      error = data.get('error') if isinstance(data, dict) else None
      raise ResultsError(str(error or f"{path} answered {response.status_code}"), status=response.status_code)
    return data

  def post(self, path: str, body: Dict[str, Any]) -> Any:
    raise NotImplementedError("CallerApi only reads")

  def fetch(self, *args, **kwargs) -> bytes:
    raise NotImplementedError("CallerApi doesn't read files")
