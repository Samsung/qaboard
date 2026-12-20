"""
Exports that `qa agent run --export-to NAME=FOLDER` writes on this machine: people choose "A folder on <agent>'s
machine" in the web app's export dialog, the agent claims the export like a batch (backend/export_agents.py).

The server says what to write: the export's files (the plan), each fetched with the claim's token (it only reaches
this export's files, as who asked), and the report's files. Here we decide where: always inside the folder named
NAME, never outside it, in a new folder (`<user>/<project>/<export>`). Files are written as `.part` then renamed.
What failed is said to the server, which writes it in 0.export-errors.txt like for its own exports. Meanwhile a
heartbeat says how far we are every REPORT_EVERY seconds, even during a long download: the server fails exports
whose agent says nothing (backend/backend/export_destinations/agent.py), and answers `stop` when the export was
deleted (cancelled: we remove what we wrote) or failed. The names both sides use are in qaboard/conventions.py.
"""
from __future__ import annotations

import errno
import logging
import os
import shutil
import threading
from pathlib import Path, PurePosixPath
from typing import Any, Callable

import click

from .conventions import EXPORT_ROOT_NAME, ExportFailure

logger = logging.getLogger(__name__)

# when the first files all fail, the others would too: we stop
GIVE_UP_AFTER = 50
# how often we tell the server how far we are (and learn whether to stop), in seconds
REPORT_EVERY = 10
# the server's names for what went wrong with a file it serves (backend/api/export_agents.py, error_of)
STATUS_CODES = {403: ExportFailure.REFUSED_FILE, 404: ExportFailure.GONE}


class ExportRefused(Exception):
  """The agent doesn't write this export: said to who asked"""


class Stopped(Exception):
  """The export was deleted or failed on the server meanwhile (it knows), or the agent is stopping (it doesn't)"""
  def __init__(self, message: str, by_agent: bool = False):
    super().__init__(message)
    self.by_agent = by_agent


def offered_by(server: str, token: str) -> bool | None:
  """
  Whether the server offers exports to team machines: its admins turn them on (storage.export_destinations), and
  /api/v1/config's exports.destinations says so. None when it doesn't say (an older server, or it can't be reached)
  """
  from . import http_client
  try:
    config = http_client.request_json(server, 'config', token=token, timeout=(5, 10))
  except Exception:
    return None
  destinations = (config.get('exports') or {}).get('destinations') if isinstance(config, dict) else None
  return 'agent' in destinations if isinstance(destinations, list) else None


def parse_export_roots(values: tuple[str, ...] | list[str]) -> dict[str, Path]:
  """--export-to NAME=FOLDER options: {name: the existing folder}"""
  roots: dict[str, Path] = {}
  for value in values:
    name, sep, folder = value.partition('=')
    name = name.strip()
    if not sep or not folder.strip():
      raise click.BadParameter(f"{value!r}: NAME=FOLDER, e.g. results=/data/qaboard-exports", param_hint='--export-to')
    if not EXPORT_ROOT_NAME.match(name):
      raise click.BadParameter(f"{name!r}: names are letters, digits, '.', '_' and '-' (64 at most)", param_hint='--export-to')
    if name in roots:
      raise click.BadParameter(f"{name!r} is given twice", param_hint='--export-to')
    path = Path(folder.strip()).expanduser()
    if not path.is_dir():
      raise click.BadParameter(f"{folder!r} isn't a folder here", param_hint='--export-to')
    roots[name] = path.resolve()
  return roots


def inside(root: Path, relative: str) -> Path:
  """root/relative, for names from the server: relative, without '..', and still in root once links are resolved"""
  if not isinstance(relative, str) or not relative or '\\' in relative or '\0' in relative:
    raise ExportRefused(f"{relative!r} isn't a name this agent writes.")
  parts = PurePosixPath(relative).parts
  if PurePosixPath(relative).is_absolute() or any(part in ('', '.', '..') for part in parts) or (os.name == 'nt' and ':' in relative):
    raise ExportRefused(f"{relative!r} isn't a name this agent writes.")
  path = root.joinpath(*parts)
  if not path.resolve().is_relative_to(root.resolve()):
    raise ExportRefused(f"{relative!r} would be outside {root}.")
  return path


def error_code(e: Exception) -> tuple[str, str]:
  """(step, code) of a file that failed, in the server's terms (backend/export_problems.py)"""
  from .http_client import ResultsError
  if isinstance(e, ResultsError):
    from .conventions import Reason
    if e.reason == Reason.BUCKET_REFUSED:
      return 'download', 'Unreachable' if e.status is None else f"HTTP{e.status}"
    code = e.body.get('code') if isinstance(e.body, dict) else None
    if e.status == 422:
      return 'crop', str(code or 'ValueError')
    if e.status in STATUS_CODES:
      return 'copy', STATUS_CODES[e.status]
    return 'download', str(code or ('Unreachable' if e.status is None else f"HTTP{e.status}"))
  code = errno.errorcode.get(e.errno) if isinstance(e, OSError) and e.errno is not None else None
  if code:
    return 'copy', code
  return 'copy', type(e).__name__


def describe(request: dict[str, Any], settings) -> str:
  """How the agent's output names an export: its project, its name, who asked, its folder"""
  root = settings.export_roots.get(request.get('root'))
  folder = f"{root if root is not None else request.get('root')}/{request.get('folder')}"
  name = request.get('name')
  return f"{request.get('project')}: export{f' {name!r}' if name else ''} for {request.get('requested_by')} → {folder}"


class Writer:
  """One export: its plan, its files, what we tell the server"""
  def __init__(self, request: dict[str, Any], settings, api, should_stop: Callable[[], bool]):
    self.request, self.settings, self.api, self.should_stop = request, settings, api, should_stop
    self.id, self.token = request['id'], str(request.get('token') or '')
    self.done = self.failed = self.bytes = 0
    self.created: Path | None = None
    # why the server wants us to stop, learned by the heartbeat
    self.stop_reason: str | None = None
    self._beating = threading.Event()

  def _server(self, path: str, **kwargs):
    from . import http_client
    return http_client.request(self.settings.server, f"agents/exports/{self.id}/{path}", token=self.token, keep_cookies=False,
                               retries=http_client.RETRY_DELAYS, **kwargs)

  def folder(self) -> Path:
    """The export's new folder, inside the root it was asked for"""
    root = self.settings.export_roots.get(self.request.get('root'))
    if root is None:
      raise ExportRefused(f"This agent doesn't export to {self.request.get('root')!r}: its folders are {', '.join(self.settings.export_roots) or 'none'} (--export-to).")
    folder = inside(root, str(self.request.get('folder') or ''))
    if folder.exists() and (not folder.is_dir() or any(folder.iterdir())):
      raise ExportRefused(f"{folder} already exists: exports go to new folders.")
    return folder

  def check(self) -> None:
    """Raises Stopped when the agent stops, or the server said to stop"""
    if self.should_stop():
      raise Stopped("the agent is stopping", by_agent=True)
    if self.stop_reason is not None:
      raise Stopped(self.stop_reason)

  def fetch(self, f: dict[str, Any], to: Path) -> str | None:
    """Writes one planned file at `to`. Returns its crop's box, for crops. Leaves nothing behind when it fails"""
    from . import http_client
    params = {"item": f['item'], "file": f['file'], **({"region": f['region']} if f.get('region') is not None else {})}
    part = to.with_name(to.name + '.part')
    to.parent.mkdir(parents=True, exist_ok=True)
    try:
      with self._server('file', params=params, stream=True, timeout=http_client.FILE_TIMEOUT) as r:
        box = r.headers.get('X-QABoard-Crop')
        if r.headers.get('X-QABoard-Bucket'):
          # a file runs keep in their project's bucket: we get it from there, with the URL the server signed for it
          url = r.json().get('url')
          if not isinstance(url, str):
            raise http_client.ResultsError("The server didn't sign the file's URL.", status=502)
          http_client.download_from_storage(url, part, retries=http_client.RETRY_DELAYS)
        else:
          with open(part, 'wb') as out:
            for chunk in r.iter_content(http_client.CHUNK):
              out.write(chunk)
              self.check()
      os.replace(part, to)
    except BaseException:
      part.unlink(missing_ok=True)
      raise
    self.bytes += to.stat().st_size
    return box

  def report(self, status: str, **more: Any) -> dict[str, Any]:
    return self.api.report(self.request, status, done=self.done, failed=self.failed, **more)

  def beat(self) -> None:
    """Says how far we are; learns whether to stop"""
    try:
      answer = self.report('running')
    except Exception as e:  # the server is away: we go on, and say how it went at the end
      logger.warning("could not report on the export %s: %s", self.id, e)
      return
    if answer.get('stop'):
      self.stop_reason = f"the export is {answer.get('state')} on QA-Board"

  def heartbeat(self) -> threading.Thread:
    """beat() every REPORT_EVERY seconds until `self._beating` is cleared: also while one big file downloads"""
    def run():
      while not self._beating.wait(REPORT_EVERY) and self.stop_reason is None:
        self.beat()
    self._beating.clear()
    thread = threading.Thread(target=run, name=f"qa-export-{self.id}", daemon=True)
    thread.start()
    return thread

  def where(self) -> str:
    return describe(self.request, self.settings)

  def write(self) -> str:
    folder = self.folder()
    plan = self._server('plan', method='POST').json()
    files = plan.get('files') or []
    click.echo(f"{self.where()}: {len(files)} files")
    folder.mkdir(parents=True, exist_ok=True)
    self.created = folder
    failures: list[dict[str, Any]] = []
    crops: dict[str, str] = {}
    for f in files:
      self.check()
      try:
        box = self.fetch(f, inside(folder, f['to']))
        if box:
          crops[f['to']] = box
        self.done += 1
      except Stopped:
        raise
      except (ExportRefused, KeyError) as e:
        self.failed += 1
        failures.append({"to": str(f.get('to')), "file": str(f.get('file')), "step": 'copy', "code": ExportFailure.UNSAFE_PATH, "error": str(e)})
      except Exception as e:
        step, code = error_code(e)
        self.failed += 1
        failures.append({"to": f['to'], "file": f['file'], "step": step, "code": code, "error": str(e)[:500]})
      if self.failed >= GIVE_UP_AFTER and not self.done:
        raise ExportRefused(f"The first {self.failed} files failed: {failures[0]['error']}")
    report = self._server('report-files', method='POST', json={"digest": plan.get('digest'), "failed": failures, "crops": crops}).json()
    written = 0
    for name, text in (report.get('files') or {}).items():
      path = inside(folder, name)
      path.write_text(str(text), encoding='utf-8')
      self.bytes += path.stat().st_size
      written += 1
    self.check()
    return self.finish(folder, written)

  def finish(self, folder: Path, written: int) -> str:
    """Every file is written: we say so, trying for a while. Whatever the server answers, the files stay, but if the
    export was deleted meanwhile (cancelled)"""
    self._beating.set()
    failed = f", {self.failed} failed: 0.export-errors.txt says why" if self.failed else ''
    click.echo(f"{self.where()}: {self.done} files written{failed}")
    try:
      answer = self.api.report_end(self.request, 'done', done=self.done, failed=self.failed, files=self.done + written, bytes=self.bytes,
                                   path=str(folder))
    except Exception as e:
      self.created = None
      click.secho(f"{self.where()}: QA-Board didn't hear that the export is written ({e}). The files stay in {folder}.", fg='yellow', err=True)
      return 'done'
    if answer.get('state') == 'deleted':
      raise Stopped("the export was deleted on QA-Board")
    self.created = None
    return str(answer.get('state') or 'done')

  def remove(self) -> None:
    if self.created is not None:
      shutil.rmtree(self.created, ignore_errors=True)


def handle_export(request: dict[str, Any], settings, api, should_stop: Callable[[], bool] = lambda: False) -> str:
  """
  Writes one export the agent claimed, and reports how it went. Returns its final status. Never raises.
  Stopped before it is written (deleted on QA-Board: cancelled, or the agent stops), the export's folder is removed.
  """
  writer = Writer(request, settings, api, should_stop)
  writer.heartbeat()
  try:
    return writer.write()
  except Stopped as e:
    writer.remove()
    click.echo(f"{writer.where()}: stopped ({e}).")
    if e.by_agent:
      _quietly(writer, 'failed', message="The agent was stopped while it wrote the export. Export again.")
    return 'stopped'
  except ExportRefused as e:
    writer.remove()
    _quietly(writer, 'failed', message=str(e))
    return 'failed'
  except Exception as e:
    logger.exception("export %s failed", request.get('id'))
    writer.remove()
    reason = (str(e).strip().splitlines() or [type(e).__name__])[0][:300]
    _quietly(writer, 'failed', message=f"The agent couldn't write the export: {reason}. The full error is in its output.")
    return 'failed'
  finally:
    writer._beating.set()


def _quietly(writer: Writer, status: str, **more: Any) -> None:
  try:
    writer.report(status, **more)
  except Exception as e:
    logger.warning("could not report that the export %s %s: %s", writer.id, status, e)
