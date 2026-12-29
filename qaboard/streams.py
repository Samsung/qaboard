"""A run's output: written to its log while people see it, and its folder emptied before it starts"""
import os
import re
import sys
import shutil
import traceback
from stat import S_ISREG
from pathlib import Path
from contextlib import contextmanager
from collections.abc import Sequence

import click
from click._compat import isatty


# ANSI colors and styles, as in fd_tee.COLORS
TEXT_COLORS = re.compile(r'\x1b\[[0-9;:]*m')


class RedirectStream:
  """
  Swaps sys.stdout or sys.stderr to also write to a file: where we can't tee the file descriptors (qaboard/fd_tee.py).
  `plain`: without colors where the stream isn't a terminal (terminal.PLAIN_OUTPUT). The file keeps them.
  """
  def __init__(self, stream_name, file, color, plain=False):
    self.stream_name = stream_name
    self.stream = getattr(sys, stream_name)
    self.file = file.open('a')
    self.stream_color = color or isatty(self.stream)
    self.plain = plain and not isatty(self.stream)
    self.file_color = color
    setattr(sys, stream_name, self)
  def write(self, data):
    if self.plain:
      self.stream.write(TEXT_COLORS.sub('', data))
      self.file.write(data)
    elif self.file_color and self.stream_color:
      self.stream.write(data)
      self.file.write(data)
    else:
      data_stripped = data # strip_ansi(data)
      self.stream.write(data if self.stream_color else data_stripped)
      self.file.write(data if self.file_color else data_stripped)
    self.stream.flush()
    self.file.flush()
  def restore(self):
    """Stops the redirection: restores the stream we replaced, and closes the file."""
    if getattr(sys, self.stream_name) is self:
      setattr(sys, self.stream_name, self.stream)
    try:
      self.file.close()
    except Exception:
      pass # we avoid printing here
  def __del__(self):
    self.restore()
  def flush(self):
    self.file.flush()
    self.stream.flush()


def own_log_files() -> set[tuple[int, int]]:
  """(device, inode) of the files our STDOUT/STDERR are redirected to, e.g. a runner's log"""
  own = set()
  for fd in (1, 2):
    try:
      fd_stat = os.fstat(fd)
    except OSError: # closed
      continue
    if S_ISREG(fd_stat.st_mode):
      own.add((fd_stat.st_dev, fd_stat.st_ino))
  return own


def clean_output_dir(output_dir: Path, keep: Sequence[str] = ()):
  """
  Removes everything in output_dir, except the files our STDOUT/STDERR are redirected to.
  Runners often redirect a run's output to its output directory, *before* `qa run` starts
  (e.g. log.lsf.txt with LSF job arrays, log.dask.txt with dask). If we deleted those files,
  the rest of the output would be written to a deleted inode and lost, including errors.
  `keep`: names of files directly in output_dir that stay, e.g. latest_attempt.txt (qaboard/attempts.py).
  """
  own_logs = own_log_files()

  def clean(directory: Path, top=False) -> bool:
    """Returns True if the directory is now empty."""
    is_empty = True
    for path in directory.iterdir():
      if top and path.name in keep:
        is_empty = False
        continue
      try:
        if path.is_dir() and not path.is_symlink():
          if clean(path):
            path.rmdir()
          else:
            is_empty = False
        else:
          path_stat = path.lstat()
          if (path_stat.st_dev, path_stat.st_ino) in own_logs:
            is_empty = False
          else:
            path.unlink()
      except OSError: # like shutil.rmtree(ignore_errors=True)
        is_empty = False
    return is_empty

  if not own_logs and not keep:
    shutil.rmtree(output_dir, ignore_errors=True)
  else:
    try:
      clean(output_dir, top=True)
    except OSError:
      pass


@contextmanager
def redirect_std_streams(file, color=None):
  """
  In the block, what is written to stdout and stderr is also saved in `file`, e.g. a run's log.txt.
  On POSIX, we tee the file descriptors (qaboard/fd_tee.py): the log also gets what subprocesses
  and native code write. Elsewhere, or when sys.stdout isn't the process's stdout, only what Python prints.
  """
  from .terminal import PLAIN_OUTPUT
  # for this process only, not for the `qa` that the run may start
  plain = bool(os.environ.pop(PLAIN_OUTPUT, None))
  if os.environ.get('QA_NO_STREAM_REDIRECT'):
    yield sys.stdout, sys.stderr
    return
  from . import fd_tee
  if fd_tee.supported():
    tee = fd_tee.FdTee(file, plain=plain)
    try:
      tee.start()
    except OSError:
      pass # e.g. too many open files: we save at least what Python prints
    else:
      try:
        yield sys.stdout, sys.stderr
      finally:
        tee.stop()
      return
  stdout = RedirectStream('stdout', file, color, plain=plain)
  stderr = RedirectStream('stderr', file, color, plain=plain)
  try:
    yield stdout, stderr
  finally:
    # in the reverse order, in case they wrap each other
    stderr.restore()
    stdout.restore()


class TeeStream:
  """Writes to a stream, and to a file. `on_error(error, path)`: when writing in the file fails"""
  def __init__(self, stream, file, on_error=None):
    self.stream = stream
    self.file = file
    self.on_error = on_error
  def write(self, data):
    written = self.stream.write(data)
    try:
      self.file.write(data)
      self.file.flush()
    except (OSError, ValueError) as e: # e.g. full storage: users still see the output
      if self.on_error is not None:
        self.on_error(e, getattr(self.file, 'name', None))
    return written
  def flush(self):
    self.stream.flush()
  # click and colorama (on Windows) use them to choose colors and encodings.
  # Without `buffer`, click can't bypass us and write to the console directly.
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
  # What the stream has besides a file's methods. Jupyter's: ipykernel calls sys.stdout.set_parent() at each cell, to
  # show what is printed under it: else the output of later cells goes to the cell that wrapped the stream, unseen
  DELEGATED = ('set_parent',)
  def __getattr__(self, name):
    stream = self.__dict__.get('stream')
    if name in TeeStream.DELEGATED and stream is not None:
      return getattr(stream, name)
    raise AttributeError(name)


@contextmanager
def tee_std_streams(file, on_error=None):
  """
  Also writes what we print (stdout, stderr) to an open file, e.g. to save the logs of `qa batch`.
  Unlike redirect_std_streams, we restore the previous streams after the block,
  and save the error that may end it (Python prints it after the block).
  Subprocesses still only write to the terminal, e.g. local runs (they save their own logs).
  """
  previous = sys.stdout, sys.stderr
  sys.stdout, sys.stderr = TeeStream(sys.stdout, file, on_error), TeeStream(sys.stderr, file, on_error)
  try:
    yield
  except BaseException as e:
    try:
      if isinstance(e, (KeyboardInterrupt, click.exceptions.Abort)):
        file.write('\nAborted!\n')
      elif isinstance(e, click.ClickException):
        file.write(f'Error: {e.format_message()}\n')
      elif not isinstance(e, (SystemExit, click.exceptions.Exit)):
        file.write(traceback.format_exc())
      file.flush()
    except (OSError, ValueError):
      pass
    raise
  finally:
    sys.stdout, sys.stderr = previous
