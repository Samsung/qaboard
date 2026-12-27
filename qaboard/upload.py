"""
Sends a run's files to the server, for runs that don't save them in a storage shared with it (`storage: upload`
in qaboard.yaml, or no storage at all): GitHub-hosted CI, a laptop, a cluster without the shared volume.

The run writes its files in a local folder, like a run that isn't shared. An `Uploader` sends that folder to the
server (PUT /api/v1/output/<id>/files/<path>, backend/uploads.py), which saves it where it serves runs' files from.
`qa run` and `qaboard.start_run()` both use it, through their run's reporter (qaboard/reporting.py):

    uploader = Uploader(server, run_id, output_dir)
    uploader.start()            # a thread sends the run's log, series and metrics as it goes: uploader.sync()
    ...
    uploader.finish()           # when it ends: everything, uploader.sync(final=True)

Like the rest of what runs tell the server (qaboard/active_run.py), it sends the folder's state, not events:
`sync()` compares the files with what it sent and sends what differs. Nothing to replay when a request fails: the
next `sync()` sends what is missing, and the last one sends everything.

While the run goes on, only what people look at then is sent: the files that grow (log.txt, series.jsonl,
media.jsonl) by what was added, the small files the run rewrites (series.json, system.series.json, run.json), the
media it logged (those that the new lines of media.jsonl list, before these lines: qaboard/media.py), and the files
matching the project's `outputs.live` patterns. The rest goes at the end, when we list the whole folder.

When the project connected a bucket (its Admin → Storage page, backend/buckets.py), the server keeps the run's log,
metrics, manifest and small files, and the others go straight from here to the bucket: before sending whole files we
ask the server where (`_plan`, POST /api/v1/output/<id>/upload-plan), and get for each a URL signed for that file,
its size and its SHA-256. We never hold the bucket's credentials. Servers without buckets say so once per run.
Files from 100 MiB (the server says which) are sent in parts (`_put_parts`, S3's multipart uploads): the threads
send a file's parts at once, each read from the file at its offset and tried again alone, with URLs the server
signs as we go; then the server completes the file with the parts' ETags. Their SHA-256 is still computed for the
plan (one more read of the file), but the storage doesn't check it: S3 has no SHA-256 of whole files sent in parts.
"""
import hashlib
import json
import logging
import os
import stat as stat_module
import time
from concurrent.futures import Future, ThreadPoolExecutor, wait
from fnmatch import fnmatchcase
from pathlib import Path
from threading import Event, Lock, Thread, current_thread
from typing import TypeVar
from collections.abc import Callable, Iterable, Iterator, Sequence

from .conventions import Reason, RUN_FILES_REFUSALS
from .http_client import ResultsError, FILE_TIMEOUT, FINAL_RETRY_DELAYS, RETRY_DELAYS, file_body, put_file, put_to_storage, request, request_json
from .unsent import FILE as UNSENT_FILE
from . import left_out

# Files runs add to, at the root of their folder: we send what was added
APPENDED_FILES = ('log.txt', 'series.jsonl', 'media.jsonl')
# The media runs log at each step and their index: media.FOLDER and media.INDEX (qaboard/media.py, not imported here so
# that `qa` doesn't load it). Sent as they come: people look at them while the run goes on
MEDIA_FOLDER = 'media'
MEDIA_INDEX = 'media.jsonl'
# A table is <step>_<index>.table.json, the media in its cells are in <step>_<index>.cells/: the index lists only the table
TABLE_SUFFIX, CELLS_SUFFIX = '.table.json', '.cells'
# Small files runs rewrite as they go, at the root of their folder
LIVE_FILES = ('series.json', 'run.json')
# What the run uses of its machine (qaboard/system_metrics.py), rewritten every 30 seconds: sent as it goes too. The
# server keeps it until the run ends; older servers want it in the project's bucket, so we ask where it goes (_plan)
SYSTEM_SERIES = 'system.series.json'
# What we read and send of a growing file per request
APPEND_CHUNK = 4 * 1024 * 1024
# How many files are sent at once when the run ends
WORKERS = 4
# How often the files that changed are sent while the run goes on, in seconds
SYNC_INTERVAL = 10.0
# (connect, read) timeouts. How long we wait before trying a request again: RETRY_DELAYS (qaboard/http_client.py),
# FINAL_RETRY_DELAYS at the end: what isn't sent then is lost
TIMEOUT = FILE_TIMEOUT
# Why the server won't take any file of the run: we stop asking
FATAL_REASONS = RUN_FILES_REFUSALS
# How many files we ask the server about at once (backend/buckets.py MAX_PLANNED_FILES)
PLAN_CHUNK = 500
# How much of the end of what we sent of a growing file we remember, to know it is still the same file
TAIL_SIZE = 64
# Parts' URLs are asked for again this long before they expire, in seconds
PART_URL_MARGIN = 300.0

Stat = tuple[int, int]  # size, mtime_ns
T = TypeVar('T')


def is_outside_link(file: Path, folder: Path) -> bool:
  """A symbolic link to something outside `folder`, e.g. ~/.ssh: not sent, it isn't the run's"""
  if not os.path.islink(file):
    return False
  try:
    Path(file).resolve().relative_to(Path(folder).resolve())
  except (ValueError, OSError, RuntimeError):
    return True
  return False


def warn_outside_links(links: Sequence[str], limit: int = 5) -> None:
  shown = ', '.join(links[:limit]) + (f" and {len(links) - limit} more" if len(links) > limit else '')
  from .ui import warning
  warning(f"Not sending links to folders, or to files outside the run's folder: {shown}", hint="Copy them in the run's folder to see them in QA-Board.")


def refused_by_a_proxy(path: str, size: int, artifact: bool = False) -> str:
  """What to do about a 413 that isn't QA-Board's: nginx, an ingress or a CDN has its own limit. `artifact`: of a commit"""
  from .conventions import PROXY_LIMIT_DOCS
  from .doctor import human_size
  by_mistake = "leave it out of `artifacts` in qaboard.yaml" if artifact else "remove it or write it outside the run's folder"
  return (f"{path} is {human_size(size)}: something in front of QA-Board, a proxy or a CDN, refused it for its size (HTTP 413). "
          f"If it's there by mistake, {by_mistake}. Else ask QA-Board's administrators to raise the limit there: {PROXY_LIMIT_DOCS}")


def is_temporary(name: str) -> bool:
  """Files being written, e.g. by log_artifact(): .<name>.<pid>.tmp"""
  return name.startswith('.') and name.endswith('.tmp')


def _in_parallel(function: Callable[[T], bool], items: Sequence[T]) -> list[bool]:
  """
  `function` of each item, from WORKERS threads. One after the other at the interpreter's exit, e.g. for a run that
  ends in an atexit hook (qaboard/active_run.py): executors take no new work by then.
  """
  futures: list[Future] = []
  pool = ThreadPoolExecutor(max_workers=min(WORKERS, len(items)), thread_name_prefix='qaboard-upload')
  try:
    for item in items:
      try:
        futures.append(pool.submit(function, item))
      except RuntimeError:  # "cannot schedule new futures after interpreter shutdown"
        break
    wait(futures)
  finally:
    # interrupted (Ctrl+C), it doesn't wait: what wasn't started isn't sent
    pool.shutdown(wait=False, cancel_futures=True)
  return [future.result() for future in futures] + [function(item) for item in items[len(futures):]]


logger = logging.getLogger(__name__)


class FilePart:
  """
  `length` bytes of a file from `offset`, as a body for requests: read as they are sent, a few KB at a time, never
  the whole part in memory. Its known length is the request's Content-Length.
  """
  def __init__(self, file: Path, offset: int, length: int):
    self._file = open(file, 'rb')
    self._file.seek(offset)
    self._length = length
    self._left = length

  def __len__(self) -> int:
    return self._length

  def read(self, size: int | None = -1) -> bytes:
    wanted = self._left if size is None or size < 0 else min(size, self._left)
    data = self._file.read(wanted)
    self._left -= len(data)
    return data

  def close(self) -> None:
    self._file.close()


class PartsUpload:
  """A file sent in parts: what the plan said (backend/api/outputs.py plan_upload), the URLs signed so far, the ETags"""
  def __init__(self, path: str, plan: dict):
    self.path = path
    self.size, self.part_size, self.count = int(plan['size']), int(plan['part_size']), int(plan['parts_count'])
    # what the server needs to know it's the upload it planned for this file
    self.ids = {"path": path, "upload_id": plan['upload_id'], "size": self.size, "part_size": self.part_size, "token": plan['token']}
    self.urls: dict[int, tuple[dict, float]] = {}  # number: (its {"url", "headers"}, when it expires: time.monotonic())
    self.etags: dict[int, str] = {}
    self.lock = Lock()
    # the first error that stops the upload, and whether it is the storage's (else the server's)
    self.error: Exception | None = None
    self.from_storage = False
    self.learn(plan.get('parts') or [], float(plan.get('expires_in') or 3600))

  def learn(self, parts: list[dict], expires_in: float) -> None:
    for part in parts:
      if isinstance(part, dict) and isinstance(part.get('number'), int) and part.get('url'):
        self.urls[part['number']] = (part, time.monotonic() + expires_in - PART_URL_MARGIN)

  def url(self, number: int) -> dict | None:
    """A part's URL, while it doesn't expire"""
    known = self.urls.get(number)
    return known[0] if known is not None and time.monotonic() < known[1] else None

  def bounds(self, number: int) -> tuple[int, int]:
    """(offset, length) of a part in the file"""
    offset = (number - 1) * self.part_size
    return offset, min(self.part_size, self.size - offset)


class Uploader:
  """
  Sends the files of `directory` to the run `run_id` of `server`.
  - `live`: patterns of files also sent while the run goes on, like "plots/*.png" (`outputs.live` in qaboard.yaml)
  - after `sync()`: `refused` says why the server takes no file of this run, `failed` which files it doesn't have
    and why (`problems()` says both in a few lines), `sent_files` and `sent_bytes` what was sent.
  """
  def __init__(self, server: str, run_id: int | str, directory: Path, token: str | None = None, live: str | Sequence[str] | None = None):
    self.server = server
    self.run_id = run_id
    self.directory = Path(directory)
    self.live = (live,) if isinstance(live, str) else tuple(str(pattern) for pattern in live or ())
    self.refused: str | None = None
    self.failed: dict[str, str] = {}
    self.sent_files = 0
    self.sent_bytes = 0
    self._token = token
    # What the server has, as far as we know. Whole files: their size and date when we sent them
    self._sent: dict[str, Stat] = {}
    # Growing files: how much we sent, and the end of it
    self._offsets: dict[str, int] = {}
    self._tails: dict[str, bytes] = {}
    # Media that the lines we sent of media.jsonl list, but that couldn't be sent: tried again by the next sync
    self._unsent_media: set[str] = set()
    # Files the server won't take as they are, e.g. too large: not sent again until they change
    self._rejected: dict[str, tuple[Stat, str]] = {}
    self._sync_lock = Lock()   # one sync() at a time: the thread's, or the last one
    self._state_lock = Lock()  # files are sent from several threads
    self._thread: Thread | None = None
    self._stop = Event()
    # set by the last sync(): what fails then is lost, we try longer (FINAL_RETRY_DELAYS)
    self._final = False
    # a file still failed after the longest retries: the others don't wait as long
    self._unreachable = False
    # Whether the run's big files go straight to its project's bucket: None until the server said, then the size from
    # which they do. `sent_to_bucket`: how many bytes went there
    self._direct: bool | None = None
    self._direct_min = 0
    self.sent_to_bucket = 0
    # The largest file the server takes, for projects without a bucket. None: older servers don't say it with the plan
    self._max_file_size: int | None = None
    # links to files outside the folder, not sent (warned once each)
    self.outside_links: set[str] = set()
    self._new_links: list[str] = []

  def start(self, interval: float = SYNC_INTERVAL) -> 'Uploader':
    """Sends what changes while the run goes on, from a thread, every `interval` seconds, until `finish()`"""
    def loop() -> None:
      while not self._stop.wait(interval):
        self.sync()
    if self._thread is None:
      self._thread = Thread(target=loop, name='qaboard-upload', daemon=True)
      self._thread.start()
    return self

  def finish(self) -> bool:
    """Sends everything that the server doesn't have yet, when the run ends. Returns whether it has it all."""
    self.stop()
    try:
      done = self.sync(final=True)
    except BaseException:  # Ctrl+C: the threads that still send files stop
      self._unreachable = True
      raise
    logger.info("run %s: sent %d files (%d bytes) from %s%s", self.run_id, self.sent_files, self.sent_bytes, self.directory,
                '' if done else f", {len(self.failed)} not sent{f': {self.refused}' if self.refused else ''}")
    return done

  def stop(self) -> None:
    """Stops the thread of `start()`, without sending anything more. Idempotent"""
    self._stop.set()
    thread, self._thread = self._thread, None
    if thread is not None and thread is not current_thread():
      thread.join()

  def sync(self, final: bool = False) -> bool:
    """
    Sends what changed in the folder since the last call: while the run goes on, the files people look at then;
    with `final`, everything. Returns whether the server has all it should. Never raises.
    """
    with self._sync_lock:
      self._final = self._final or final
      try:
        # at the end, once more for the files that changed while we sent them
        for _ in range(2 if final else 1):
          if self.refused:
            return False
          try:
            if self._send_changes(final):
              return True
          except Exception as e: # sending files must not end runs
            self._fail('', repr(e))
        return False
      finally:
        with self._state_lock:
          links, self._new_links = self._new_links, []
        if links:
          warn_outside_links(sorted(links))

  def send_log(self) -> bool:
    """
    Sends what was added to log.txt only, e.g. after `finish()`, what was printed about the files that weren't sent:
    the server still takes it until it hears the run ended. Returns whether it has the whole log. Never raises.
    """
    with self._sync_lock:
      if self.refused:
        return False
      try:
        return self._append('log.txt')
      except Exception as e:
        return self._fail('log.txt', repr(e))

  def missing(self) -> int:
    """After a final `sync()` that returned False: how many files the server doesn't have, or not whole"""
    if not self.refused:
      return len(self.failed)
    # it takes none of them (e.g. a quota is full): those we didn't try are missing too
    growing = [(path, self._stat(self.directory / path)) for path in APPENDED_FILES]
    return sum(self._sent.get(path) != stat for path, stat in self._files(final=True)) \
         + sum(stat is not None and self._offsets.get(path, 0) < stat[0] for path, stat in growing)

  def problems(self, limit: int = 5) -> list[str]:
    """What to tell the user after a `sync()` that returned False: one line per problem"""
    if self.refused:
      return [f"the server doesn't take the run's files: {self.refused}"]
    failed = list(self.failed.items())
    # (the server's own words often start with the file)
    lines = [f"{path}: {message}" if path and not message.startswith(f"{path} ") else message for path, message in failed[:limit]]
    if len(failed) > limit:
      lines.append(f"... and {len(failed) - limit} more files")
    return lines

  # --- which files ---------------------------------------------------------------------------------------------------
  def _send_changes(self, final: bool) -> bool:
    with self._state_lock:
      self.failed = {}
    # what people follow first: the log and the series
    ok = all([self._append(path) for path in APPENDED_FILES if path != MEDIA_INDEX])
    # media.jsonl last, up to the lines read here: its lines sent list media the server has (they are written before
    # their line)
    index_end, media = (None, {}) if final else self._new_media()
    files = [(path, stat) for path, stat in {**dict(self._files(final)), **media}.items() if self._sent.get(path) != stat]
    if files and not self.refused:
      plans, held = self._plan(files)
      # their plan failed for a moment: not to the server instead (it would refuse them for good), the next sync asks again
      ok = all([self._fail(path, message) for path, message in held.items()]) and ok
      files = [(path, stat) for path, stat in files if path not in held]
      # files sent in parts: one after the other, the threads send each one's parts
      in_parts = [(path, stat) for path, stat in files if 'upload_id' in (plans.get(path) or {})]
      whole = [file for file in files if file not in in_parts]
      if whole:
        ok = all(_in_parallel(lambda file: self._put(*file, plan=plans.get(file[0])), whole)) and ok
      for path, stat in in_parts:
        ok = self._put_parts(path, stat, plans[path]) and ok
    self._unsent_media = {path for path, stat in media.items() if self._sent.get(path) != stat}
    ok = self._append(MEDIA_INDEX, up_to=index_end) and ok
    return ok and not self.refused

  def _files(self, final: bool) -> Iterator[tuple[str, Stat]]:
    """
    The whole files to send now, with their size and date: (path in the folder, with "/", stat). While the run goes
    on, without the media it logged: `_new_media`
    """
    if not final and not self.live:
      # the usual case, every few seconds: no need to list a folder that may have thousands of files
      for name in (*LIVE_FILES, SYSTEM_SERIES):
        stat = self._stat(self.directory / name)
        if stat is not None:
          yield name, stat
      return
    not_sent = {*APPENDED_FILES, UNSENT_FILE, left_out.FILE, *left_out.paths(self.directory)}
    for root, dirs, names in os.walk(self.directory):
      for name in dirs:
        # os.walk doesn't follow them: they may link to a whole dataset, or to a folder they are in
        if os.path.islink(Path(root) / name):
          self._skip_link(f"{(Path(root) / name).relative_to(self.directory).as_posix()}/")
      for name in names:
        file = Path(root) / name
        path = file.relative_to(self.directory).as_posix()
        # what `qa sync` sends later (qaboard/unsent.py) isn't one of the run's files. Those that grow: `_append`
        if path in not_sent or is_temporary(name):
          continue
        if not final and path not in (*LIVE_FILES, SYSTEM_SERIES) and not any(fnmatchcase(path, pattern) for pattern in self.live):
          continue
        stat = self._stat(file)
        if stat is not None:
          yield path, stat

  def _has_media(self) -> bool:
    """Media logged by a run started from code (qaboard/media.py), not a project's own media/ folder, nor a link out"""
    folder = self.directory / MEDIA_FOLDER
    return (self.directory / MEDIA_INDEX).is_file() and folder.is_dir() and not is_outside_link(folder, self.directory)

  def _new_media(self) -> tuple[int, dict[str, Stat]]:
    """
    While the run goes on: the media that the lines of media.jsonl the server doesn't have list, and those that
    couldn't be sent before. Not the whole media/, that can have 10^5 files. With where these lines end: what is
    after (a line being written, or logged since) goes with the next sync.
    """
    index = self.directory / MEDIA_INDEX
    stat = self._stat(index)
    if stat is None:
      return 0, {}
    paths = dict.fromkeys(sorted(self._unsent_media))
    try:
      with open(index, 'rb') as f:
        # from its start when the run started it again
        end = self._offsets.get(MEDIA_INDEX, 0) if self._is_what_we_sent(f, MEDIA_INDEX, stat[0]) else 0
        f.seek(end)
        for line in f:
          if not line.endswith(b'\n'):
            break
          end += len(line)
          paths.update(dict.fromkeys(self._media_of(line)))
    except FileNotFoundError:
      return 0, {}
    return end, (dict(self._media_stats(paths)) if self._has_media() else {})

  def _media_of(self, line: bytes) -> list[str]:
    """The files of an item of media.jsonl, as it names them (see _media_stats): its own, and those of a table's cells"""
    try:
      item = json.loads(line)
    except (ValueError, RecursionError):
      return []  # readers skip it too
    path = item.get('path') if isinstance(item, dict) else None
    if not isinstance(path, str):
      return []
    paths = [path]
    if path.endswith(TABLE_SUFFIX) and self._is_media(path):
      cells = path.removesuffix(TABLE_SUFFIX) + CELLS_SUFFIX
      try:
        paths += [f"{cells}/{name}" for name in sorted(os.listdir(self.directory / cells))]
      except (OSError, ValueError):
        pass  # no media in its cells
    return paths

  def _is_media(self, path: str) -> bool:
    """Whether a path of media.jsonl, which any program may have written, is in media/"""
    folder, *parts = path.split('/')
    return folder == MEDIA_FOLDER and bool(parts) and not any(part in ('', '.', '..') or '\0' in part for part in parts)

  def _media_stats(self, paths: Iterable[str]) -> Iterator[tuple[str, Stat]]:
    """The files among these media, with their size and date: never through a link out of the folder"""
    root = self.directory.resolve()
    inside: dict[Path, bool] = {}  # their folders: many media are in the same
    for path in paths:
      file = self.directory / path
      if not self._is_media(path) or is_temporary(file.name):
        continue
      try:
        if file.parent not in inside:
          inside[file.parent] = file.parent.resolve().is_relative_to(root)
        stat = self._stat(file) if inside[file.parent] else None
      except (OSError, ValueError, RuntimeError):  # e.g. a name that isn't valid here
        continue
      if stat is not None:
        yield path, stat

  def _skip_link(self, path: str) -> None:
    """A link that isn't sent: said once (sync)"""
    with self._state_lock:
      if path not in self.outside_links:
        self.outside_links.add(path)
        self._new_links.append(path)

  def _stat(self, file: Path) -> Stat | None:
    """The size and date of a file to send, None when there is none or it's a link out of the folder"""
    if is_outside_link(file, self.directory):
      self._skip_link(Path(file).relative_to(self.directory).as_posix())
      return None
    try:
      stat = os.stat(file)
    except OSError:
      return None
    return (stat.st_size, stat.st_mtime_ns) if stat_module.S_ISREG(stat.st_mode) else None

  # --- sending -------------------------------------------------------------------------------------------------------
  def _plan(self, files: Sequence[tuple[str, Stat]]) -> tuple[dict[str, dict], dict[str, str]]:
    """
    Where the server wants these whole files: {path: {"url", "headers"}} for those that go straight to the project's
    bucket; the others go to the server. Never raises: a file whose plan failed is in `_rejected`, or held back for
    this sync only when the server failed for a moment (the second dict: {path: why}), or sent to the server, which
    passes it on or refuses it.
    """
    plans: dict[str, dict] = {}
    if self._direct is False:
      self._refuse_too_large(files)
      return plans, {}
    candidates: list[tuple[str, Stat]] = []
    try:
      if self._direct is None:
        # once per run: most projects have no bucket, and we hash nothing to learn it
        self._learn(self._ask_plan([]))
        if not self._direct:  # ty: ignore[redundant-condition]: _learn() sets it
          self._refuse_too_large(files)
          return plans, {}
      # not the small files the run rewrites: the server keeps them, whatever their size
      candidates = [(path, stat) for path, stat in files if stat[0] >= self._direct_min and path not in LIVE_FILES]
      candidates = [(path, stat) for path, stat in candidates if not (path in self._rejected and self._rejected[path][0] == stat)]
      for start in range(0, len(candidates), PLAN_CHUNK):
        chunk = candidates[start:start + PLAN_CHUNK]
        described = []
        for path, stat in chunk:
          try:
            described.append({"path": path, "size": stat[0], "sha256": self._sha256(self.directory / path)})
          except OSError:
            continue  # the run removed it
        answer = self._ask_plan(described)
        self._learn(answer)
        stats = dict(chunk)
        for path, plan in (answer.get('files') or {}).items():
          # a URL, or an upload in parts
          if path in stats and isinstance(plan, dict) and (plan.get('url') or plan.get('upload_id')):
            plans[path] = {**plan, "sha256": next(d["sha256"] for d in described if d["path"] == path), "expires_in": answer.get('expires_in')}
        for path, why in (answer.get('refused') or {}).items():
          if path in stats:
            self._rejected[path] = (stats[path], str((why or {}).get('error') or 'refused by the server'))
      return plans, {}
    except ResultsError as e:
      if e.status in (404, 405) and not e.reason:
        # a server from before buckets: everything goes to it
        self._direct = False
      elif e.status in (401, 403) or e.reason in FATAL_REASONS:
        self.refused = str(e)
      else:
        logger.debug("run %s: no upload plan: %s", self.run_id, e)
        # the files the earlier chunks didn't plan (all big ones when the first question, whether there is a bucket, failed)
        if self._direct is None:
          candidates = [(path, stat) for path, stat in files if stat[0] >= self._direct_min and path not in LIVE_FILES]
        unplanned = [(path, stat) for path, stat in candidates
                     if path not in plans and not (path in self._rejected and self._rejected[path][0] == stat)]
        if e.is_transient:
          # e.g. the server couldn't assume the bucket's role for a moment: the next sync asks again
          return plans, {path: str(e) for path, _ in unplanned}
        if e.reason == Reason.BUCKET_REFUSED:
          # the server can't sign for the bucket, e.g. it was removed: sending it the files instead would fail the same way
          for path, stat in unplanned:
            self._rejected[path] = (stat, str(e))
      return plans, {}

  def _refuse_too_large(self, files: Sequence[tuple[str, Stat]]) -> None:
    """
    Without a bucket, asks the server about the files over its limit: why it won't take them, and what to do, before
    sending them. A proxy in front of it would refuse them first, without its words. Never raises: what we can't
    ask about is sent, and refused then.
    """
    limit = self._max_file_size
    too_large = {} if limit is None else {path: stat for path, stat in files if stat[0] > limit and not (path in self._rejected and self._rejected[path][0] == stat)}
    if not too_large:
      return
    try:
      refused = self._ask_plan([{"path": path, "size": stat[0]} for path, stat in list(too_large.items())[:PLAN_CHUNK]]).get('refused') or {}
    except ResultsError as e:
      logger.debug("run %s: could not ask about its largest files: %s", self.run_id, e)
      return
    for path, why in refused.items():
      if path in too_large:
        self._rejected[path] = (too_large[path], str((why or {}).get('error') or 'refused by the server'))

  def _ask_plan(self, files: list[dict]) -> dict:
    final = self._final
    # "parts": we send big files in parts (_put_parts)
    return request_json(self.server, f"output/{self.run_id}/upload-plan", method='POST', json={"files": files, "parts": True}, token=self._token,
                        retries=FINAL_RETRY_DELAYS if final else RETRY_DELAYS, give_up=lambda: bool(self.refused) or (final and self._unreachable),
                        outlast_maintenance=final)

  def _learn(self, answer: dict) -> None:
    self._direct = bool(answer.get('direct'))
    if self._direct and isinstance(answer.get('min_size'), int):
      self._direct_min = answer['min_size']
    if not self._direct and isinstance(answer.get('max_file_size'), int):
      self._max_file_size = answer['max_file_size']

  @staticmethod
  def _sha256(file: Path) -> str:
    digest = hashlib.sha256()
    with open(file, 'rb') as f:
      for chunk in iter(lambda: f.read(1024 * 1024), b''):
        digest.update(chunk)
    return digest.hexdigest()

  def _put(self, path: str, stat: Stat, plan: dict | None = None) -> bool:
    """
    Sends a whole file: to the server, or with a `plan` (see _plan) straight to the project's bucket.
    `stat`: what it was when we decided to send it; if it changes meanwhile, we send it again later.
    """
    if path in self._rejected and self._rejected[path][0] == stat:
      return self._fail(path, self._rejected[path][1])
    file = self.directory / path
    try:
      if plan is not None:
        final = self._final
        # the URL is for these bytes only: their size and SHA-256 are signed, the bucket refuses anything else
        put_to_storage(plan['url'], file_body(file, stat[0]), dict(plan.get('headers') or {}), timeout=TIMEOUT,
                       retries=FINAL_RETRY_DELAYS if final else RETRY_DELAYS, give_up=lambda: bool(self.refused) or (final and self._unreachable))
      else:
        self._request(path, file_body(file, stat[0]), headers={'X-Content-SHA256': self._sha256(file)})
    except FileNotFoundError:
      return True  # the run removed it: nothing to send
    except (OSError, ResultsError) as e:
      if plan is not None and isinstance(e, ResultsError):
        # not `_failed`: the bucket's 403s (an expired URL, a clock) say nothing about the run's other files, and the
        # next sync asks for a new URL
        if e.is_transient and self._final:
          self._unreachable = True
        return self._fail(path, str(e))
      return self._failed(path, stat, e)
    with self._state_lock:
      self._sent[path] = stat
      self.sent_files += 1
      self.sent_bytes += stat[0]
      if plan is not None:
        self.sent_to_bucket += stat[0]
    return True

  def _put_parts(self, path: str, stat: Stat, plan: dict) -> bool:
    """
    Sends a whole file in parts to the project's bucket, with the upload its plan started: the parts from WORKERS
    threads, then the server completes it. If a part can't be sent, or the server doesn't complete it, the upload is
    dropped and the file fails alone, like a file that wasn't sent: the next sync plans it again.
    """
    file = self.directory / path
    upload = PartsUpload(path, plan)
    final = self._final
    give_up = lambda: upload.error is not None or bool(self.refused) or (final and self._unreachable)  # noqa: E731
    retries = FINAL_RETRY_DELAYS if final else RETRY_DELAYS

    def send(number: int) -> bool:
      if give_up():
        return False
      offset, length = upload.bounds(number)
      # whether the error is the storage's (what it said is shown as is) or the server's (it may refuse the run)
      storage = False
      etag = ''
      try:
        for again in (False, True):
          signed = self._part_url(upload, number, retries, refresh=again)
          storage = True
          try:
            etag = put_to_storage(signed['url'], lambda: FilePart(file, offset, length), dict(signed.get('headers') or {}), timeout=TIMEOUT,
                                  retries=retries, give_up=give_up)
            break
          except ResultsError as e:
            # an expired URL (a slow machine, a clock): once more with a new one
            if e.status != 403 or again:
              raise
          storage = False
      except (OSError, ResultsError) as e:
        with upload.lock:
          if upload.error is None:
            upload.error, upload.from_storage = e, storage
        return False
      with upload.lock:
        upload.etags[number] = etag
      return True

    try:
      if all(_in_parallel(send, range(1, upload.count + 1))):
        request_json(self.server, f"output/{self.run_id}/upload-plan/complete", method='POST', token=self._token, retries=retries, outlast_maintenance=final,
                     json={**upload.ids, "parts": [{"number": number, "etag": upload.etags[number]} for number in range(1, upload.count + 1)]},
                     give_up=lambda: bool(self.refused) or (final and self._unreachable))
      elif upload.error is None:
        # another file found the server refuses the run's files, or can't be reached
        upload.error = ResultsError(self.refused or "not sent: the bucket couldn't be reached for other files")
    except ResultsError as e:
      upload.error, upload.from_storage = e, e.reason == Reason.BUCKET_REFUSED and e.status in (422, 502)
    if upload.error is not None:
      self._abort_parts(upload)
      if isinstance(upload.error, FileNotFoundError):
        return True  # the run removed it: nothing to send
      if upload.from_storage:
        if isinstance(upload.error, ResultsError) and upload.error.is_transient and final:
          self._unreachable = True
        return self._fail(path, str(upload.error))
      return self._failed(path, stat, upload.error)
    with self._state_lock:
      self._sent[path] = stat
      self.sent_files += 1
      self.sent_bytes += stat[0]
      self.sent_to_bucket += stat[0]
    return True

  def _part_url(self, upload: PartsUpload, number: int, retries: Sequence[float], refresh: bool = False) -> dict:
    """A part's URL: the plan's, else the server signs a page of them from this one (or again, when they expire)"""
    with upload.lock:
      signed = None if refresh else upload.url(number)
      if signed is None:
        answer = request_json(self.server, f"output/{self.run_id}/upload-plan/parts", method='POST', json={**upload.ids, "first": number},
                              token=self._token, retries=retries, give_up=lambda: upload.error is not None or bool(self.refused), outlast_maintenance=self._final)
        upload.learn(answer.get('parts') or [], float(answer.get('expires_in') or 3600))
        # just signed: good to use, whatever the margin
        signed = upload.urls[number][0] if number in upload.urls else None
      if signed is None:
        raise ResultsError(f"The server gave no URL for part {number} of {upload.path}.", transient=False)
      return signed

  def _abort_parts(self, upload: PartsUpload) -> None:
    """Drops what was sent of a file in parts. Never raises: the bucket's lifecycle rules, or deleting the run, drop it otherwise"""
    try:
      request(self.server, f"output/{self.run_id}/upload-plan/abort", method='POST', json=upload.ids, token=self._token, retries=RETRY_DELAYS).close()
    except ResultsError as e:
      logger.debug("run %s: the parts of %s weren't dropped: %s", self.run_id, upload.path, e)

  def _append(self, path: str, up_to: int | None = None) -> bool:
    """
    Sends what was added to a file that grows since we last sent it, or all of it when it isn't what the server has.
    `up_to`: at most its first bytes, e.g. what it had when other files were listed
    """
    file = self.directory / path
    stat = self._stat(file)
    if stat is None:
      return True
    if up_to is not None and up_to < stat[0]:
      if up_to <= self._offsets.get(path, 0):
        return True  # what was added goes with the next sync
      stat = (up_to, stat[1])
    if path in self._rejected and self._rejected[path][0] == stat:
      return self._fail(path, self._rejected[path][1])
    size, offset = stat[0], self._offsets.get(path, 0)
    try:
      with open(file, 'rb') as f:
        if not self._is_what_we_sent(f, path, size):
          # the run started the file again
          return self._put_growing(path, f, stat)
        f.seek(offset)
        while offset < size:
          chunk = f.read(min(APPEND_CHUNK, size - offset))
          if not chunk:
            break
          try:
            self._request(path, lambda: chunk, offset=offset, headers={'X-Content-SHA256': hashlib.sha256(chunk).hexdigest()}, saved=offset + len(chunk))
          except ResultsError as e:
            if e.status == 409 and e.reason == Reason.OFFSET_MISMATCH:
              # the server has something else, e.g. what a previous process of the run sent
              return self._put_growing(path, f, stat)
            raise
          offset += len(chunk)
          self._sent_growing(path, offset, chunk)
    except FileNotFoundError:
      return True
    except (OSError, ResultsError) as e:
      return self._failed(path, stat, e)
    return True

  def _is_what_we_sent(self, f, path: str, size: int) -> bool:
    """Whether the file still starts with what we sent of it: not smaller, and the end of what we sent is there"""
    offset, tail = self._offsets.get(path, 0), self._tails.get(path, b'')
    if size < offset:
      return False
    f.seek(offset - len(tail))
    return f.read(len(tail)) == tail

  def _put_growing(self, path: str, f, stat: Stat) -> bool:
    """Sends a growing file whole, as it was when we looked: what is added meanwhile goes next time"""
    f.seek(0)
    content = f.read(stat[0])
    try:
      self._request(path, lambda: content, headers={'X-Content-SHA256': hashlib.sha256(content).hexdigest()})
    except ResultsError as e:
      return self._failed(path, stat, e)
    self._tails.pop(path, None)
    self._sent_growing(path, len(content), content)
    return True

  def _sent_growing(self, path: str, offset: int, sent: bytes) -> None:
    with self._state_lock:
      self._offsets[path] = offset
      self._tails[path] = (self._tails.get(path, b'') + sent)[-TAIL_SIZE:]
      self.sent_bytes += len(sent)

  def _request(self, path: str, body, offset: int | None = None, headers: dict[str, str] | None = None, saved: int | None = None) -> None:
    """
    One file's request, tried again when the server or the network had a problem. `body()` gives the content, or a file
    to read, added at `offset` if given. `saved`: see put_file.
    """
    # PUTs are idempotent; appends too: when an answer is lost, trying again gets a 409 offset_mismatch, then the whole file
    final = self._final
    try:
      put_file(self.server, f"output/{self.run_id}/files", path, body, saved=saved, params=None if offset is None else {'offset': offset},
               token=self._token, headers=headers, timeout=TIMEOUT, retries=FINAL_RETRY_DELAYS if final else RETRY_DELAYS,
               give_up=lambda: bool(self.refused) or (final and self._unreachable), outlast_maintenance=final)
    except ResultsError as e:
      if final and e.is_transient:
        self._unreachable = True
      raise

  def _failed(self, path: str, stat: Stat, error: Exception) -> bool:
    """A file wasn't sent. Returns False"""
    status = getattr(error, 'status', None)
    reason = getattr(error, 'reason', None)
    if reason == Reason.LOCAL_CHANGES_NOT_ALLOWED:
      # the server keeps only a summary of the run's local changes (qaboard/local_changes.py): not a missing file
      with self._state_lock:
        self._sent[path] = stat
      return True
    if status in (401, 403) or reason in FATAL_REASONS:
      # no file of this run will be accepted
      self.refused = str(error)
    elif status is not None and 400 <= status < 500 and status not in (408, 409, 422, 429):
      # this file won't be accepted as it is, e.g. it is too large: not again until it changes
      message = str(error)
      if status == 413:
        said = getattr(error, 'body', {}).get('error')
        # without a reason, it isn't QA-Board that answers
        message = said if reason and isinstance(said, str) and said else refused_by_a_proxy(path, stat[0])
      self._rejected[path] = (stat, message)
      return self._fail(path, message)
    return self._fail(path, str(error))

  def _fail(self, path: str, message: str) -> bool:
    logger.debug("run %s: not sent %s: %s", self.run_id, path or '(files)', message)
    with self._state_lock:
      self.failed[path] = message
    return False
