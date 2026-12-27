"""
Runs sent later: `qa sync <folder>` sends a run that `qa run` or `qaboard.start_run()` couldn't tell the server about.

The server may be away, for the whole run or as it ends, or refuse it (an expired token, no role on the project), and
the run may be killed while it sends its files; or it isn't sent on purpose (`QA_OFFLINE=1` and `share=True`). So when
a run ends, it first writes in its folder what it is about to say: `.qaboard/unsent.json`, the request that ends the
run (qa.py `send_results`, `ActiveRun._payload(final=True)`), where to send it, and whether the run's files go with it
(no storage shared with the server: qaboard/upload.py). The file goes once the server has everything, else it says why.
`qa sync` sends it from any machine that has the folder and reaches the server, with that machine's token (never one
saved in the file):
- runs that send their files: the server learns that the run exists (it only takes files of a run it knows), gets
  its files, then how it ended, like the end of start_run() (`ActiveRun._finish_upload`);
- runs in a storage shared with the server: how it ended, the server reads the files where they are.
The run keeps the public id it chose when it started (qaboard/public_ids.py): the address `start_run()` printed for
it works once it is sent. Sending again is harmless.
If another attempt of the run started since, the server keeps that one (Reason.NEWER_ATTEMPT): the file stays, with
`left_alone`, what `qa sync` said about it. It still asks each time (the newer attempt may be deleted), but says it once.

Not events to replay, like the rest of what runs say (qaboard/active_run.py): the run's state at its end.
"""
import datetime
import json
import os
import socket
from pathlib import Path
from typing import Any
from collections.abc import Iterable, Iterator
from urllib.parse import quote, urlencode

# in the run's folder: `.qaboard/` is never an output (utils.outputs_manifest), and the uploader skips this file
FILE = '.qaboard/unsent.json'
VERSION = 1
# folders `qa sync` never looks into for runs
SKIPPED_FOLDERS = ('.git', 'node_modules', '__pycache__', '.venv')


def path_of(run_dir: str | Path) -> Path:
  return Path(run_dir) / FILE


def save(run_dir: str | Path, *, server: str | None, payload: dict[str, Any], uploads_files: bool,
         run_id: int | str | None = None, reason: str | None = None,
         started_at: float | None = None, server_started_at: str | None = None, sending: bool = False) -> Path:
  """
  Writes what to tell the server about the run, for `qa sync`. `run_id`: the run's id if the server knew it (it
  didn't hear how it ended). `reason`: why it isn't sent, said again by `qa sync --dryrun`.
  `started_at`: when the run started, and `server_started_at`: when the server says it did, if it knew the run. They
  tell whether another attempt started since. `sending`: this process is about to send it: `qa sync` leaves it alone
  until the process ends.
  """
  record = {
    'version': VERSION,
    'server': server or None,
    'uploads_files': bool(uploads_files),
    'run_id': run_id,
    'reason': reason,
    'started_at': datetime.datetime.fromtimestamp(started_at, datetime.UTC).isoformat() if started_at else None,
    'server_started_at': server_started_at,
    'saved_at': datetime.datetime.now(datetime.UTC).isoformat(timespec='seconds'),
    'payload': payload,
    'sending': {'host': socket.gethostname(), 'pid': os.getpid()} if sending else None,
  }
  return _write(run_dir, record)


def _write(run_dir: str | Path, record: dict[str, Any]) -> Path:
  path = path_of(run_dir)
  path.parent.mkdir(parents=True, exist_ok=True)
  temporary = path.with_name(f".{path.name}.{os.getpid()}.tmp")
  temporary.write_text(json.dumps(record, sort_keys=True, indent=2, separators=(',', ': ')))
  os.replace(temporary, path)
  return path


def leave_alone(run_dir: str | Path, why: str) -> bool:
  """
  The server has a newer attempt of the run (`why`, its answer): whether that's news, else `qa sync` said it already.
  Remembered in the run's record, which stays. In a folder we can't write in, it is always news.
  """
  try:
    record = read(run_dir)
    if record.get('left_alone') == why:
      return False
    _write(run_dir, {**record, 'left_alone': why})
  except (OSError, ValueError):
    pass
  return True


def discard(run_dir: str | Path) -> None:
  """The server has the run: nothing to send later. Never raises"""
  try:
    path_of(run_dir).unlink()
    path_of(run_dir).parent.rmdir()  # unless something else is there
  except OSError:
    pass


def is_being_sent(record: dict[str, Any]) -> bool:
  """Whether the run's own process still sends it, as far as we can tell from this machine"""
  sending = record.get('sending')
  if not isinstance(sending, dict) or sending.get('host') != socket.gethostname() or not isinstance(sending.get('pid'), int) or os.name == 'nt':
    return False
  try:
    os.kill(sending['pid'], 0)
  except ProcessLookupError:
    return False
  except OSError:
    pass  # someone else's
  return sending['pid'] != os.getpid()


def read(run_dir: str | Path) -> dict[str, Any]:
  """The record of a run to send. Raises ValueError (OSError when unreadable)"""
  record = json.loads(path_of(run_dir).read_text())
  if not isinstance(record, dict) or not isinstance(record.get('payload'), dict):
    raise ValueError(f"{path_of(run_dir)} isn't a run to send")
  if not isinstance(record.get('version'), int) or record['version'] > VERSION:
    raise ValueError(f"{path_of(run_dir)} was written by a newer qaboard: upgrade it (pip install -U qaboard) to send this run")
  return record


def find(paths: Iterable[str | Path]) -> Iterator[Path]:
  """The run folders under `paths` (or that are `paths`) with a run to send, in the order found"""
  seen = set()
  for top in paths:
    top = Path(top)
    if path_of(top).is_file():
      if top.resolve() not in seen:
        seen.add(top.resolve())
        yield top
      continue
    for root, dirs, _ in os.walk(top):
      if path_of(root).is_file():
        dirs[:] = []
        if Path(root).resolve() not in seen:
          seen.add(Path(root).resolve())
          yield Path(root)
        continue
      dirs[:] = sorted(d for d in dirs if d not in SKIPPED_FOLDERS and not (d.startswith('.') and d != '.'))


def url_of(server: str | None, payload: dict[str, Any], run_id: Any = None, public_id: str | None = None) -> str | None:
  """The run's address in the web app, like `Run.url` (qaboard/results.py): known before it is sent, by its public id"""
  from .results import run_filter
  commit, project = payload.get('commit_sha'), payload.get('project')
  if not (server and commit and project):
    return None
  query = urlencode({'batch': payload.get('batch_label'), 'filter': run_filter(run_id, public_id or payload.get('public_id')) or payload.get('input_path')})
  return f"{server.rstrip('/')}/{quote(str(project))}/commit/{quote(str(commit), safe='')}?{query}"


def _sent_later(record: dict[str, Any]) -> dict[str, Any]:
  """When the run started and ended: the server doesn't replace an attempt that started since (backend/attempts.py)"""
  known, known_started_at = record.get('run_id') is not None, record.get('server_started_at')
  dates = {
    # the server knew the run, but we don't know when it says it started (an older server, or an older `qa` wrote the
    # record): by its clock it can be a bit after we did, and that's not another attempt. Only the end is sure
    'started_at': record.get('started_at') if known_started_at or not known else None,
    'ended_at': record.get('saved_at'),
    'known_started_at': known_started_at,
  }
  return {k: v for k, v in dates.items() if v}


class SendError(Exception):
  """The run wasn't sent: why, in words people act on"""


class StillSending(SendError):
  """The run's own process is sending it"""


def send(run_dir: str | Path, *, server: str | None = None, token: str | None = None) -> str | None:
  """
  Sends the run saved in `run_dir` to its server, or `server`. Returns its address in the web app. Raises SendError,
  ValueError and OSError (the record can't be read), ResultsError (the server refused it, is away, or has a newer
  attempt of the run: Reason.NEWER_ATTEMPT).
  """
  from .conventions import Reason, is_id
  from .http_client import FINAL_RETRY_DELAYS
  from .public_ids import is_public_id
  from .reporting import RunReporter
  from .results import ResultsError, _request

  run_dir = Path(run_dir)
  record = read(run_dir)
  if is_being_sent(record):
    raise StillSending(f"the run ended, and its process ({record['sending']['pid']}) is still sending it")
  server = (server or record.get('server') or '').rstrip('/')
  if not server:
    from .credentials import default_server
    server = default_server()[0] or ''
  if not server:
    raise SendError("which server? Sign in with `qa auth login --server <url>`, set QABOARD_URL, or give --server")
  uploads_files = bool(record.get('uploads_files'))
  final: dict[str, Any] = {**record['payload'], 'sent_later': _sent_later(record)}
  if uploads_files:
    # those that were missing when the record was written: we only say how the run ended once the server has them all
    final['data'] = {**(final.get('data') or {}), 'files_missing': None}
  if not uploads_files and final.get('output_directory'):
    # the folder may have moved since, e.g. copied from a machine without network: the server reads it where it is now
    final['output_directory'] = run_dir.resolve().as_posix()

  def post(body: dict[str, Any]) -> dict[str, Any]:
    try:
      return _request(server, 'output/', method='POST', json=body, token=token, retries=FINAL_RETRY_DELAYS, outlast_maintenance=True)
    except ResultsError as e:
      if e.reason != Reason.INVALID_PUBLIC_ID or 'public_id' not in body:
        raise
      # the server doesn't take the public id the run chose: it chooses one
      final.pop('public_id', None)
      return _request(server, 'output/', method='POST', json={k: v for k, v in body.items() if k != 'public_id'}, token=token,
                      retries=FINAL_RETRY_DELAYS, outlast_maintenance=True)

  answer: dict[str, Any] = {}
  if uploads_files:
    known_id = record.get('run_id') if is_id(record.get('run_id')) else None
    # It only takes the files of a run that runs: like start_run() tells it when it starts. A run it knew keeps what it
    # was sent already (keep_previous), a new one starts clean
    running = {**final, 'is_pending': True, 'is_running': True, 'heartbeat': True, **({'keep_previous': True} if known_id is not None else {})}
    running.pop('is_failed', None)

    def create() -> int | str | None:
      nonlocal answer
      answer = post(running)
      return answer.get('id') if is_id(answer.get('id')) else None

    with RunReporter(server, run_dir, token=token, uploads=True, beat_while_running=False) as reporter:
      files_sent = reporter.finish(create=create)
      if reporter.uploader is None:
        raise SendError("the server didn't take the run, so it can't take its files")
      if not files_sent:
        problems = '; '.join(reporter.problems()) or 'some files were not sent'
        raise SendError(f"the server doesn't have all the run's files ({problems}): run `qa sync` again")
      answer = post(final) or answer
  else:
    answer = post(final)
  discard(run_dir)
  public_id = answer.get('public_id') if is_public_id(answer.get('public_id')) else None
  return url_of(server, final, run_id=answer.get('id'), public_id=public_id or final.get('public_id'))
