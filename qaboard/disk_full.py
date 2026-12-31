"""
When `qa batch` or `qa optimize` runs out of disk space (ENOSPC, or EDQUOT: over quota) where nobody watches it (e.g.
a batch QA-Board started on LSF, `bash qa_batch.sh &>> log.txt`), QA-Board emails who started it.

On a full disk, the logs are what fail first: their writes, and with them the error that says why. So we watch the
writes themselves, from the start of the command: its stdout and stderr (`GuardedStream`, below the batch log's
TeeStream), the batch log (batch_logs.py), and the error that ends the command. At the first failure we say it to
QA-Board right away, from a thread, over HTTP (no disk needed), and before the job may be killed: POST /api/v1/batch
with `failed` on the command (backend/api/batch.py). The server sends one email: the one the batch was going to get
when its runs end, if it was asked, else a new one. The stream that failed is then dropped rather than raising again:
the batch goes on, and so do its runs if they have the space.

Not in a terminal (users see the error there), not in CI (the job fails where people look), not for `qa batch`
commands started by others (their runs count as the first one's), and not with QA_NOTIFY=none.
"""
import os
import sys
import uuid
import errno
import logging
import datetime
import threading
from contextlib import contextmanager

from click._compat import isatty

from .notify import is_nested, off_values

logger = logging.getLogger(__name__)

DISK_FULL_ERRNOS = {errno.ENOSPC: 'ENOSPC', errno.EDQUOT: 'EDQUOT'}
# How long the end of the command waits for the report to be sent
REPORT_TIMEOUT = 30.0
# what we send of the error and the path: never a whole log
MAX_TEXT = 500


def disk_full_error(error: BaseException | None) -> OSError | None:
  """The ENOSPC/EDQUOT OSError that caused `error`, if any: e.g. the SystemExit of a ui.fail() in an `except OSError`"""
  seen = set()
  while error is not None and id(error) not in seen:
    seen.add(id(error))
    if isinstance(error, OSError) and error.errno in DISK_FULL_ERRNOS:
      return error
    error = error.__cause__ or error.__context__
  return None


def stream_target(stream) -> str | None:
  """Where a stream writes, e.g. the log file stdout is redirected to"""
  try:
    return os.readlink(f"/proc/self/fd/{stream.fileno()}")
  except Exception:
    return getattr(stream, 'name', None) if isinstance(getattr(stream, 'name', None), str) else None


class GuardedStream:
  """
  Writes to a stream. When it fails for lack of space, tells the watcher and drops what comes next, instead of raising
  (which would end the batch wherever it prints next, e.g. in the error handler that was saying why).
  """
  def __init__(self, stream, watcher: 'Watcher', name: str):
    self.stream = stream
    self.watcher = watcher
    self.name = name
    self.broken = False

  def _guard(self, method, *args):
    if self.broken:
      return None
    try:
      return method(*args)
    except OSError as e:
      if e.errno not in DISK_FULL_ERRNOS:
        raise
      self.broken = True
      self.watcher.record(e, stream_target(self.stream) or self.name)
      return None

  def write(self, data):
    written = self._guard(self.stream.write, data)
    return len(data) if written is None else written

  def flush(self):
    self._guard(self.stream.flush)

  def isatty(self):
    return isatty(self.stream)

  def fileno(self):
    return self.stream.fileno()

  @property
  def closed(self):
    return getattr(self.stream, 'closed', False)

  @property
  def encoding(self):
    return getattr(self.stream, 'encoding', None)

  @property
  def errors(self):
    return getattr(self.stream, 'errors', None)


class Watcher:
  """
  Reports the first disk-full error of a `qa batch` / `qa optimize` command to QA-Board, once.
  `send(command_id, failure)` sends it (tests replace it). The command's id is known once `qa batch` read its
  options (`ready()`): an error before that is sent then, or when the command ends.
  """
  def __init__(self, send, enabled: bool = True):
    self.send = send
    self.enabled = enabled
    self.lock = threading.Lock()
    self.failure: dict | None = None
    self.command_id: str | None = None
    self.thread: threading.Thread | None = None

  def record(self, error: OSError, where: str | None) -> None:
    """A write failed for lack of space (the first one counts)"""
    with self.lock:
      if self.failure is not None or not self.enabled:
        return
      self.failure = {
        "reason": "disk_full",
        "errno": DISK_FULL_ERRNOS.get(error.errno or 0, str(error.errno)),
        "error": (error.strerror or str(error))[:MAX_TEXT],
        "path": str(where or getattr(error, 'filename', None) or '')[:MAX_TEXT] or None,
        "at": datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None).isoformat() + 'Z',
      }
      # logged, though the log may be where there's no space left
      logger.info("Out of disk space (%s): QA-Board will email who started the batch", self.failure)
    self._start()

  def ready(self, command_id: str) -> None:
    """The command's id, that QA-Board knows the batch by"""
    with self.lock:
      if self.command_id is None:
        self.command_id = command_id
    self._start()

  def _start(self) -> None:
    with self.lock:
      if self.failure is None or self.command_id is None or self.thread is not None:
        return
      command_id, failure = self.command_id, dict(self.failure)
      # a daemon: it never keeps the command from ending, finish() waits for it a little
      self.thread = threading.Thread(target=self._send, args=(command_id, failure), name='report-disk-full', daemon=True)
    self.thread.start()

  def _send(self, command_id, failure):
    try:
      self.send(command_id, failure)
    except Exception as e:  # never in the batch's way
      logger.info("Could not tell QA-Board the batch ran out of disk space: %s: %s", type(e).__name__, e)

  def finish(self, error: BaseException | None = None, fallback_command_id: str | None = None, timeout: float = REPORT_TIMEOUT) -> None:
    """When the command ends, with the error that ended it, if any: sends what wasn't yet, and waits for it a little"""
    disk_full = disk_full_error(error)
    if disk_full is not None:
      self.record(disk_full, getattr(disk_full, 'filename', None))
    if self.failure is not None and self.command_id is None and fallback_command_id:
      self.ready(fallback_command_id)
    thread = self.thread
    if thread is not None:
      thread.join(timeout)


def should_report(ctx, stdout=None, environ=os.environ) -> bool:
  """Whether nobody watches this command, and QA-Board would know its batch"""
  from .config import is_ci
  obj = ctx.obj or {}
  if is_ci or not obj.get('share') or obj.get('offline') or obj.get('dryrun'):
    return False
  if isatty(stdout if stdout is not None else sys.stdout):
    return False
  if is_nested(environ) or 'QA_OPTIM_DIR' in environ:
    return False
  return (environ.get('QA_NOTIFY') or 'email').strip().lower() not in off_values


def report_to_qaboard(ctx):
  """send() of a Watcher: POST /api/v1/batch, with the failure on the command (backend/api/batch.py)"""
  def send(command_id, failure):
    from .api import notify_qa_database
    obj = {k: v for k, v in ctx.obj.items() if k != 'command'}
    notify_qa_database(object_type='batch', command={command_id: {
      "failed": failure,
      # who started it gets the email: QA-Board knows their address
      "user": obj.get('user'),
      "notify": {"channel": "email"},
    }}, **obj)
  return send


# The watcher of the running `qa batch` / `qa optimize` (reset_process_state() in _testing.py resets it)
current: Watcher | None = None


def ready(command_id: str) -> None:
  """`qa batch` / `qa optimize` know their command's id"""
  if current is not None:
    current.ready(command_id)


def on_log_error(error: BaseException, where: str) -> None:
  """A write in the batch log failed (batch_logs.py's TeeStream)"""
  if current is not None and isinstance(error, OSError) and error.errno in DISK_FULL_ERRNOS:
    current.record(error, where)


@contextmanager
def watch(ctx):
  """Around `qa batch` / `qa optimize`: see the module's docstring"""
  global current
  if current is not None or not should_report(ctx):
    yield None
    return
  watcher = Watcher(report_to_qaboard(ctx))
  # QA-Board's id of the batches it starts: `qa batch` takes it out of the environment. Else one of our own, if the
  # command fails before `qa batch` chose its id
  command_id = os.environ.get('QA_BATCH_COMMAND_ID') or str(uuid.uuid4())
  previous = sys.stdout, sys.stderr
  sys.stdout, sys.stderr = GuardedStream(sys.stdout, watcher, 'stdout'), GuardedStream(sys.stderr, watcher, 'stderr')
  current = watcher
  error = None
  try:
    yield watcher
  except BaseException as e:
    error = e
    raise
  finally:
    current = None
    sys.stdout, sys.stderr = previous
    watcher.finish(error, fallback_command_id=command_id)
