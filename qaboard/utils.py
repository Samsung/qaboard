"""
Misc utilities 
"""
from functools import lru_cache
import os
import re
import sys
import json
import shutil
import traceback
import hashlib
import threading
from stat import S_ISREG
from pathlib import Path
from itertools import chain
from fnmatch import fnmatch
from contextlib import contextmanager
from collections.abc import Iterable, Sequence

import yaml
import click
from click._compat import isatty #, strip_ansi


def merge(src: dict, dest: dict) -> dict:
    """Deep merge dicts"""
    # https://stackoverflow.com/questions/20656135/python-deep-merge-dictionary-data
    if src:
      for key, value in src.items():
        if isinstance(value, dict):
          node = dest.get(key)
          if not isinstance(node, dict): # e.g. a dict replacing a string
            node = dest[key] = {}
          merge(value, node)
        else:
          # "super" is a reserved keyword
          if isinstance(value, list) and "super" in value:
            value = list(chain.from_iterable([[e] if e != "super" else dest.get(key, []) for e in value]))
          if isinstance(dest, dict):
            dest[key] = value
          else:
            dest = {key: value}
    return dest


def getenvs(variables: Iterable[str], default=None) -> str | None:
  """Return the value of the first environment variable that is defined and not empty - or the default."""
  for name in variables:
    # e.g. Github Actions sets GITHUB_HEAD_REF="" when not building pull requests
    if os.environ.get(name):
      return os.environ[name]
  return default

class PathType(click.ParamType):
  """Wrapper for pathlib's Path type, for use with the Click CLI package."""
  name = 'path'
  def convert(self, value, param, ctx):
    if value is None:
      return None
    return Path(value)

  def shell_complete(self, ctx, param, incomplete):
    # the shell completes paths
    from click.shell_completion import CompletionItem
    return [CompletionItem(incomplete, type='file')]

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


@contextmanager
def interrupted_by_sigterm():
  """
  In the block, SIGTERM raises KeyboardInterrupt like SIGINT does, so that `except KeyboardInterrupt` clauses run.
  Once SIGTERM or SIGINT interrupted the block, later SIGTERMs are ignored until it ends: they come in twos, and the
  second would interrupt the `except` clause that saves that the run failed, before it ignores signals itself
  (mark_aborted). LSF sends SIGINT then SIGTERM; in Kubernetes pods, `qa run` gets SIGTERM from the pod's script
  and from `timeout` (runners/kubernetes.py run_script). A second SIGINT (Ctrl+C) still interrupts.
  What was stopped, and when, is in stopped.reason(). Does nothing outside of the main thread, where Python can't handle signals.
  """
  import signal
  from . import stopped
  interrupted = False
  @stopped.interrupts
  def raise_interrupt(signo, _stackframe):
    nonlocal interrupted
    if interrupted:
      return
    interrupted = True
    stopped.note(signo)
    raise KeyboardInterrupt
  try:
    previous = signal.signal(signal.SIGTERM, raise_interrupt)
  except ValueError:
    previous = None
  previous_sigint = None
  if previous is not None:
    # SIGINT keeps its handler (usually Python's, which raises KeyboardInterrupt): we only note that it came
    current_sigint = signal.getsignal(signal.SIGINT)
    if callable(current_sigint):
      def note_interrupt(signo, stackframe):
        nonlocal interrupted
        interrupted = True
        return current_sigint(signo, stackframe)
      previous_sigint = signal.signal(signal.SIGINT, note_interrupt)
  try:
    yield
  finally:
    # not over a handler the block installed for later
    if previous is not None and signal.getsignal(signal.SIGTERM) is raise_interrupt:
      signal.signal(signal.SIGTERM, previous)
    if previous_sigint is not None:
      signal.signal(signal.SIGINT, previous_sigint)


@contextmanager
def ignored_signals():
  """Ignores SIGINT and SIGTERM in the block, e.g. while we save that we were interrupted: LSF sends both."""
  import signal
  try:
    previous = {s: signal.signal(s, signal.SIG_IGN) for s in (signal.SIGINT, signal.SIGTERM)}
  except ValueError: # not in the main thread
    previous = {}
  try:
    yield
  finally:
    for s, handler in previous.items():
      signal.signal(s, handler)


class FailingEntrypoint:
  def run(self, context):
    return {"is_failed": True}
  def postprocess(self, metrics, context):
    return {"is_failed": True}


def entrypoint_module(config):
  entrypoint = config.get('project', {}).get('entrypoint')
  if not entrypoint:
    from .ui import error
    error("No entrypoint in qaboard.yaml.", hint="Add it to qaboard.yaml:\nproject:\n  entrypoint: my_main.py")
    return FailingEntrypoint()
  else:
    entrypoint = Path(entrypoint)
  return entrypoint_module_path(entrypoint)

# process-wide: reset for tests by qaboard/_testing.py reset_process_state()
@lru_cache(maxsize=128)
def entrypoint_module_path(entrypoint):
  """Lazily returns the entrypoint module defined in a qaboard config"""
  import importlib.util
  try:
      name = f'qaboard-entrypoint'
      # https://docs.python.org/3/library/importlib.html#importing-a-source-file-directly
      spec = importlib.util.spec_from_file_location(name, entrypoint)
      assert spec and spec.loader
      module = importlib.util.module_from_spec(spec)
      sys.path.insert(0, os.path.abspath(str(entrypoint.parent)))
      spec.loader.exec_module(module)
  except Exception:
      exc_type, exc_value, exc_traceback = sys.exc_info()
      from .ui import echo, error
      echo(''.join(traceback.format_exception(exc_type, exc_value, exc_traceback)), fg='red')
      error(f"Could not import the entrypoint {entrypoint}: {exc_type.__name__ if exc_type else 'error'}: {exc_value}",
            hint=f"{entrypoint} must implement a `run(context)` function, and optionally `postprocess` / `metadata(context)` / `iter_inputs`. "
                 "The tutorial: https://samsung.github.io/qaboard/docs")
      return FailingEntrypoint()
  return module


def _metadata_takes_context(metadata_fn) -> bool:
  """
  metadata(context) gets the RunContext, like run(context).
  For backward compatibility we still support metadata(absolute_input_path, database, input_path).
  """
  import inspect
  try:
    parameters = inspect.signature(metadata_fn).parameters.values()
  except (TypeError, ValueError): # e.g. some builtins/C extensions: assume the old API
    return False
  if any(p.kind == p.VAR_POSITIONAL for p in parameters):
    return False
  positional = [p for p in parameters if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)]
  required = [p for p in positional if p.default is p.empty]
  return len(required) <= 1 and len(positional) < 3


# TODO: consider using @lru_cache since it's called twice within qa batch,
#       but config is not hashable... we'd need to pass a path to the entrypoint
def input_metadata(context, config, *legacy_args):
  """
  Calls the entrypoint's metadata() for the input of a RunContext.
  When listing a batch, the context doesn't have an output_dir or click_context yet.
  Old callers use input_metadata(absolute_input_path, database, input_path, config).
  """
  if legacy_args:
    from .run import RunContext
    absolute_input_path, database, config = Path(context), Path(config), legacy_args[-1] # legacy_args: (input_path, config)
    context = RunContext(type='default', input_path=absolute_input_path, database=database, platform='', configurations=[])
  entrypoint_module_ = entrypoint_module(config)
  if hasattr(entrypoint_module_, 'metadata'):
    try:
      if _metadata_takes_context(entrypoint_module_.metadata):
        metadata = entrypoint_module_.metadata(context)
      else:
        metadata = entrypoint_module_.metadata(context.input_path, context.database, context.rel_input_path)
      if metadata is None:
        metadata = {}
    except Exception:
      exc_type, exc_value, exc_traceback = sys.exc_info()
      from .ui import echo, error
      echo(''.join(traceback.format_exception(exc_type, exc_value, exc_traceback)), fg='red')
      error(f"The `metadata` function of your entrypoint raised {exc_type.__name__ if exc_type else 'an exception'}: {exc_value}")
      metadata = {}
  # We don't fall back to iter_inputs' metadata: it loops easily if users use iter_inputs_at_path.
  # Let's ask users to be explicit
  else:
    metadata = {}
  # update to metadata
  metadata["input_path"] = str(context.input_path)
  metadata["rel_input_path"] = str(context.rel_input_path)
  return metadata




def _copy(src, destination):
  shutil.copy(str(src), str(destination))
  # We already use umask 0, but just to be sure, with our broken shared storage, we set the permissions to be open
  os.chmod(destination, 0o777)

def copy(src, destination):
  # We are forced to add some retry logic to deal with our broken storage
  # sometimes it raises a permission error but everything is OK on the second try...
  if not destination.parent.exists():
    destination.parent.mkdir(parents=True, exist_ok=True)
  try:
    _copy(src, destination)
  except Exception:
    import time
    time.sleep(0.01) # seconds
    try:
      _copy(src, destination)
    except Exception: # wt...
      shutil.copyfile(str(src), str(destination))



default_plaintext = set(['.txt', '.cde', '.hex', '.iir', '.dvs'])
def is_plaintext(path, config=None):
  if not config:
    config = {}
  binary_patterns = config.get('bit_accuracy', {}).get('binary')
  if binary_patterns: # remove when everybody updates HW_ALG...
    # don't append to the config's list: this is called for each file
    binary_patterns = [*binary_patterns, '.exe', '.dll']
    binary_patterns = ['*' + b if b.startswith('.') else b for b in binary_patterns]

  plaintext_patterns = config.get('bit_accuracy', {}).get('plaintext')

  if not plaintext_patterns and not binary_patterns:
    return path.suffix in default_plaintext
  if plaintext_patterns and not binary_patterns:
    return any(fnmatch(path.name, p) for p in plaintext_patterns)
  if not plaintext_patterns and binary_patterns:
    return not any(fnmatch(path.name, p) for p in binary_patterns)
  from .ui import fail
  fail("qaboard.yaml can't define both bit_accuracy.binary and bit_accuracy.plaintext.", hint="Keep one of them")


def looks_binary(path) -> bool:
  """A NUL byte in the first 8000 bytes, like git: binary whatever the bit_accuracy patterns say"""
  with Path(path).open('rb') as f:
    return b'\0' in f.read(8000)


def eol_normalized_copy(path) -> Path:
  """A temp copy of a plaintext file with universal-newline EOLs (CRLF/CR -> LF):
  the transform file_info() applies to plaintext files before hashing. The caller deletes it.
  Works on bytes, so bytes that aren't valid UTF-8 are kept."""
  path = Path(path)
  data = path.read_bytes().replace(b'\r\n', b'\n').replace(b'\r', b'\n')

  from tempfile import mkstemp
  fd, normalized_file_name = mkstemp(suffix=path.suffix)
  temp_path = Path(normalized_file_name)
  completed = False
  try:
    with open(fd, 'wb') as normalized_file:
      normalized_file.write(data)
    completed = True
  finally:
    if not completed:
      temp_path.unlink(missing_ok=True)  # missing_ok: purely defensive (mkstemp() has already created the file)
  return temp_path


def file_info(path, normalize_eof=True, config=None, compute_hashes=True, has_footer=False):
  """Return metadata about a file."""
  path = Path(path)

  # plaintext EOLs are normalized before hashing on every platform; HW_ALG records raw until it opts in with QA_RECORD_EOL_NORMALIZED=1 (RDI-2127)
  is_hw_alg = (config or {}).get('project', {}).get('name', '').startswith('CDE-Users/HW_ALG')
  normalize_eol = os.environ.get('QA_RECORD_EOL_NORMALIZED') == '1' if is_hw_alg else True
  # without hashes there is nothing to compare: skip the copy (the server refreshes running outputs' manifests this way)
  if compute_hashes and normalize_eol and normalize_eof and is_plaintext(path, config=config) and not looks_binary(path):
    normalized_file = eol_normalized_copy(path)
    try:
      return file_info(normalized_file, normalize_eof=False, has_footer=has_footer)
    finally:
      normalized_file.unlink()

  return _file_info(path, compute_hashes=compute_hashes)


def md5_hex(path, length=None):
  md5 = hashlib.md5()
  block_size = 4**10
  bytes_read = 0

  # for some reason st_size return None sometimes
  file_size = os.stat(path).st_size or 0
  end_byte = length if isinstance(length, int) else file_size

  with path.open('rb') as f:
    while bytes_read < end_byte:
      pos_after_read = bytes_read + block_size
      if pos_after_read >= end_byte:            # if we exceed read limit we will read until end_byte and not further
          block_size = end_byte - bytes_read
          bytes_read = end_byte                 # setting bytes read to a value which will make the loop break in the next iter
      data = f.read(block_size)
      if not data: break
      md5.update(data)
      bytes_read += block_size
  return md5.hexdigest()


def _warn_image_metadata(path: Path, e: Exception):
  from .ui import warning
  warning(f"Could not read the image metadata of {path}, its manifest has only its md5: {type(e).__name__}: {e}")


# we want to allow new hex attributes, but some are critical 
checked_cde_attrs = ("width", "height", "format", "md5_data")

def _file_info(path : Path, compute_hashes=True):
    info: dict[str, int | str] = {
      "st_size": os.stat(path).st_size
    }
    if compute_hashes:
        info['md5'] = md5_hex(path)
        image_meta = None

        # At SIRC we compute hash that only depend
        # on pixel values, not metadata. It needs internal packages (cde, idb_client),
        # without them we only have the md5 of the whole file.
        if path.suffix == '.hex':
          try:
            from cde.image.read import hex_attributes
          except ImportError:
            pass
          else:
            try:
              hex_attr = hex_attributes(path)
            except Exception as e:
              _warn_image_metadata(path, e)
            else:
              hash_length = hex_attr.get('footer_start_pos')
              info['md5_data'] = md5_hex(path, hash_length)
              image_meta = hex_attr
        if path.suffix.lower() in [".png", ".bmp", ".jpg", ".jpeg"]:
          try: # can fail for corrupted/empty images
            from idb_client.v2.utils import Md5HashCalculator
            info['md5_data'] = Md5HashCalculator.from_image(str(path))
          except Exception:
            pass

        if path.suffix == '.raw':
          try:
            from cde.image.read import read_imgprops
          except ImportError:
            pass
          else:
            # the .imgprops next to a RAW is written by capture tools, some write invalid JSON,
            # e.g. Windows paths with unescaped backslashes: the file still gets its md5
            try:
              image_meta = read_imgprops(path)
            except Exception as e:
              _warn_image_metadata(path, e)

        if image_meta:
          for attr in checked_cde_attrs:
            if attr in image_meta:
              info[attr] = image_meta[attr]
          # patch to create consistency in the manifests
          if image_meta.get('imageType') and not info.get('format'):
            info['format'] = image_meta['imageType']
    return info


# The manifest while it's written, before it replaces the previous one: never listed
TEMPORARY_MANIFEST = '.manifest.outputs.json.'


def outputs_manifest(output_directory: Path, config=None, compute_hashes=True) -> dict:
  from . import left_out
  # the server won't have them
  not_sent = left_out.paths(output_directory)
  def should_be_in_manifest(path):
    # backward-compat with manifests created by run_tv.py,
    # which doesn't copy the TV folder in the output directory
    if config is not None and config.get("project", {}).get("name", "").startswith("CDE-Users/HW_ALG"):
      if path.name in ("run.json", "metrics.json", "manifest.outputs.json", "runme_csg.bat") or "Config" in path.parts:
        return False
    # avoid logs with timestamps and temporary NFS files
    # nor which attempt of the run is the latest (qaboard/attempts.py): it's not an output
    illegal_file = path.name in ('log.txt', 'latest_attempt.txt') or path.name.startswith(('.nfs00000', TEMPORARY_MANIFEST))
    # what qa saves about the run, e.g. its local changes (qaboard/local_changes.py): not outputs, not compared
    illegal_file = illegal_file or path.relative_to(output_directory).parts[0] == '.qaboard'
    illegal_file = illegal_file or path.relative_to(output_directory).as_posix() in not_sent
    # avoid source-controled files and logs in HW_ALG
    if config is not None and config.get("project", {}).get("name", "").startswith("CDE-Users/HW_ALG"):
      illegal_file = illegal_file or \
                      path.name in ("run.json", "metrics.json", "manifest.outputs.json", "manifest.inputs.json",  "runme_csg.bat", "cde.log") \
                      or "Config" in path.parts \
                      or path.parent.name == "outputs"
    return path.is_file() and not illegal_file

  return {
    path.relative_to(output_directory).as_posix(): file_info(path, config=config, compute_hashes=compute_hashes)
    for path in output_directory.rglob('*')
    if should_be_in_manifest(path)
  }

def _hashes_still_valid(output_directory: Path, manifest: dict, config=None) -> dict:
  """
  What the manifest saved earlier says about the files that have a hash there and didn't change since. Hashing them
  again could take minutes, and dropping their hashes would make the run impossible to compare.
  """
  manifest_path = output_directory / 'manifest.outputs.json'
  try:
    saved_at = manifest_path.stat().st_mtime_ns
    saved = json.loads(manifest_path.read_text())
  except (OSError, ValueError):
    return {}
  if not isinstance(saved, dict):
    return {}

  def is_unchanged(name: str, info: dict) -> bool:
    before = saved.get(name)
    if not isinstance(before, dict) or not (before.get('md5') or before.get('md5_data')):
      return False
    path = output_directory / name
    size, size_before = info['st_size'], before.get('st_size')
    # the size saved for plain text is with normalized line endings: see file_info()
    if size != size_before and not (isinstance(size_before, int) and size_before < size and is_plaintext(path, config=config)):
      return False
    try:
      return path.stat().st_mtime_ns <= saved_at
    except OSError:
      return False
  return {name: saved[name] for name, info in manifest.items() if is_unchanged(name, info)}


def save_outputs_manifest(output_directory: Path, config=None, compute_hashes=True) -> dict:
  """
  Save a manifest of all the files from the directory. It helps QA-Board list them quickly.
  Without `compute_hashes`, files keep the hash of the manifest saved earlier if they didn't change since.
  """
  manifest = outputs_manifest(output_directory, config, compute_hashes)
  if not compute_hashes:
    manifest.update(_hashes_still_valid(output_directory, manifest, config))
  if not output_directory.exists():
     output_directory.mkdir(parents=True, exist_ok=True)
  path = output_directory / 'manifest.outputs.json'
  text = json.dumps(manifest, sort_keys=True, indent=2)
  # whoever reads it meanwhile gets the previous manifest or this one, never half of it
  temporary = output_directory / f'{TEMPORARY_MANIFEST}{os.getpid()}-{threading.get_ident()}'
  try:
    temporary.write_text(text)
    if path.exists():
      shutil.copymode(path, temporary)
    os.replace(temporary, path)
  except PermissionError: # we can write the file, but not add others to its folder, or not replace someone else's
    path.write_text(text)
  finally:
    temporary.unlink(missing_ok=True)
  return manifest


def total_storage(manifest):
  return sum([f['st_size'] for f in manifest.values()])


def load_tuning_search(tuning_search: str, tuning_search_file: Path) -> tuple[dict | None, str]:
  if tuning_search and tuning_search_file:
    from .ui import fail
    fail("Give only one of --tuning-search or --tuning-search-file.")
  if tuning_search_file:
    if not tuning_search_file.exists():
      from .ui import fail
      fail(f"--tuning-search-file {tuning_search_file}: no such file.")
    with tuning_search_file.open('r') as f:
      tuning_search = f.read()
    suffix = tuning_search_file.suffix
    if suffix == '.yaml' or suffix == '.yml':
      tuning_search_dict = yaml.load(tuning_search, Loader=yaml.SafeLoader)
      filetype = 'yaml'
    elif suffix == '.json':
      tuning_search_dict = _tuning_search_json(tuning_search, f"--tuning-search-file {tuning_search_file}")
      filetype = 'json'
    else:
      from .ui import fail
      fail(f"--tuning-search-file {tuning_search_file}: use a .json, .yaml or .yml file, not {suffix or 'a file without extension'}.")
  else:
    tuning_search_dict = _tuning_search_json(tuning_search, f"--tuning-search '{tuning_search}'") if tuning_search else None
    filetype = 'json' # we default to json
  return tuning_search_dict, filetype


def _tuning_search_json(text: str, what: str):
  try:
    return json.loads(text)
  except ValueError as e:
    from .ui import fail
    fail(f"{what} is not valid JSON: {e}", hint='e.g. --tuning-search \'{"parameter_search": {"threshold": [0.1, 0.5]}}\'')



